//! I2C timeout wrapper.
//!
//! [`TimeoutI2c`] wraps an async I2C bus so that a stuck bus (SDA held low, a
//! slave stretching the clock forever, a missing pull-up) produces
//! [`BusError::Timeout`] instead of hanging the test. Two things can notice
//! that a transfer is stuck, and both end as [`BusError::Timeout`]:
//!
//! - **The wrapper's own timer** ([`embassy_time::with_timeout`]). It can only
//!   fire while the transfer is waiting (`.await`), so it bounds the DMA
//!   transfers of I2C2.
//! - **The bus driver's own timeout** (`i2c::Config::timeout`, set in
//!   [`crate::board`]), reported by the driver as an error
//!   ([`DriverTimeout`]). This is the one that ends a *blocking* transfer:
//!   every transfer on I2C1 ([`crate::board::BlockingI2c1`]) and the HAL's
//!   busy-waits at the start of a DMA transfer. The HAL describes this error
//!   to `embedded-hal` as `ErrorKind::Other`, so it has to be recognised
//!   here, where the concrete error type is known; further up it would look
//!   like any other bus error.
//!
//! So on I2C1 the time limit is [`crate::board::I2C1_TIMEOUT`], and
//! [`TimeoutI2c::set_timeout`] does not shorten it: a blocking transfer cannot
//! be interrupted, and embassy-stm32 0.6.0 offers no way to change the
//! driver's timeout of an existing bus.
//!
//! After a timeout the transfer was abandoned half-way: assume the bus is in an
//! unknown state and run [`crate::board::I2c1Port::recover`] before using it
//! again.

use embassy_time::{Duration, with_timeout};
use embedded_hal::i2c::{ErrorKind, ErrorType, Operation};
use embedded_hal_async::i2c::I2c;

/// Default timeout of the wrapper's own timer, per transfer.
///
/// Only a transfer that waits can be ended by it (see the module
/// documentation): it bounds I2C2, whose transfers are a few bytes long. On
/// I2C1 the limit is [`crate::board::I2C1_TIMEOUT`].
pub const DEFAULT_TIMEOUT: Duration = Duration::from_millis(200);

/// Nominal duration of one transfer of `bytes` bytes at `scl_hz`: nine SCL
/// periods per byte (eight bits and the acknowledge), rounded up to a
/// microsecond. Count the address bytes too: a register read of `n` bytes is
/// `n + 3` (address, register, address again).
///
/// The real bus is slower than nominal, because the STM32 adds its
/// synchronisation delays and the edges' rise time to every SCL period. On
/// the bench a 400 kHz round measured about 3.0 us per bit instead of 2.5
/// (`docs/bench/results/2026-12-03_t04_full.log`).
pub const fn transfer_time(bytes: u32, scl_hz: u32) -> Duration {
    Duration::from_micros((bytes as u64 * 9 * 1_000_000).div_ceil(scl_hz as u64))
}

/// An error of the wrapped bus that may be the bus driver's own timeout.
///
/// [`TimeoutI2c`] turns such an error into [`BusError::Timeout`], so the
/// callers have one thing to check whichever of the two timeouts noticed the
/// stuck bus.
pub trait DriverTimeout {
    /// True if the driver gave up because the transfer did not finish in
    /// time.
    fn is_timeout(&self) -> bool;
}

impl DriverTimeout for embassy_stm32::i2c::Error {
    fn is_timeout(&self) -> bool {
        matches!(self, Self::Timeout)
    }
}

/// Error of a [`TimeoutI2c`] transfer.
#[derive(Debug, Clone, Copy, PartialEq, Eq, defmt::Format)]
pub enum BusError<E> {
    /// The underlying bus reported an error (NACK, bus error, ...) that is
    /// not a timeout.
    I2c(E),
    /// The transfer did not finish in time and was abandoned: the wrapper's
    /// timer fired, or the bus driver reported its own timeout.
    Timeout,
}

impl<E: embedded_hal::i2c::Error> embedded_hal::i2c::Error for BusError<E> {
    fn kind(&self) -> ErrorKind {
        match self {
            BusError::I2c(e) => e.kind(),
            BusError::Timeout => ErrorKind::Other,
        }
    }
}

/// An I2C bus whose transfers fail with [`BusError::Timeout`] instead of
/// hanging.
pub struct TimeoutI2c<I> {
    inner: I,
    timeout: Duration,
}

impl<I> TimeoutI2c<I> {
    /// Wrap `inner`, bounding every transfer by [`DEFAULT_TIMEOUT`].
    pub const fn new(inner: I) -> Self {
        Self::with_timeout(inner, DEFAULT_TIMEOUT)
    }

    /// Wrap `inner`, bounding every transfer that waits by `timeout`.
    pub const fn with_timeout(inner: I, timeout: Duration) -> Self {
        Self { inner, timeout }
    }

    /// The timeout of the wrapper's own timer, per transfer.
    pub const fn timeout(&self) -> Duration {
        self.timeout
    }

    /// Change the timeout of the wrapper's own timer.
    ///
    /// This shortens (or lengthens) the limit of a bus whose transfers wait,
    /// such as I2C2. It has **no effect on I2C1**, whose blocking transfers
    /// are bounded by [`crate::board::I2C1_TIMEOUT`] alone.
    pub fn set_timeout(&mut self, timeout: Duration) {
        self.timeout = timeout;
    }

    /// Unwrap the inner bus.
    pub fn into_inner(self) -> I {
        self.inner
    }
}

impl<I: I2c> ErrorType for TimeoutI2c<I> {
    type Error = BusError<I::Error>;
}

/// Flatten "timed out" and "bus error" into one result. This is the one place
/// where a transfer becomes a [`BusError::Timeout`].
fn flatten<E: DriverTimeout>(
    r: Result<Result<(), E>, embassy_time::TimeoutError>,
) -> Result<(), BusError<E>> {
    match r {
        Ok(Ok(())) => Ok(()),
        Ok(Err(e)) if e.is_timeout() => Err(BusError::Timeout),
        Ok(Err(e)) => Err(BusError::I2c(e)),
        Err(embassy_time::TimeoutError) => Err(BusError::Timeout),
    }
}

// Each method forwards to the same method of the inner bus (rather than
// routing everything through `transaction`) so the HAL's specialised DMA paths
// are used.
impl<I: I2c> I2c for TimeoutI2c<I>
where
    I::Error: DriverTimeout,
{
    async fn read(&mut self, address: u8, read: &mut [u8]) -> Result<(), Self::Error> {
        flatten(with_timeout(self.timeout, self.inner.read(address, read)).await)
    }

    async fn write(&mut self, address: u8, write: &[u8]) -> Result<(), Self::Error> {
        flatten(with_timeout(self.timeout, self.inner.write(address, write)).await)
    }

    async fn write_read(
        &mut self,
        address: u8,
        write: &[u8],
        read: &mut [u8],
    ) -> Result<(), Self::Error> {
        flatten(with_timeout(self.timeout, self.inner.write_read(address, write, read)).await)
    }

    async fn transaction(
        &mut self,
        address: u8,
        operations: &mut [Operation<'_>],
    ) -> Result<(), Self::Error> {
        flatten(with_timeout(self.timeout, self.inner.transaction(address, operations)).await)
    }
}
