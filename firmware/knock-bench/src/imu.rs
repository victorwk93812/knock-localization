//! The nine-sensor BMI160 array: bring-up and round-robin FIFO readout.
//!
//! Sensor numbering (as in the proposal): I0..I7 are the BMI160s at 0x68
//! behind TCA9548A channels 0..7; I8 is the BMI160 at 0x69 directly on the
//! I2C1 trunk; the multiplexer is at 0x70.
//!
//! ```ignore
//! let mut array = imu::bring_up(&mut port).await;   // logs one line per sensor
//! let mut i2c = TimeoutI2c::new(port.bus());
//! array.flush_all(&mut i2c).await;
//! let round = array
//!     .drain_round(&mut i2c, |k, result| match result {
//!         Ok(drain) => for sample in drain.frames { /* ... */ },
//!         Err(fault) => { /* count it */ }
//!     })
//!     .await;
//! if round.aborted.is_some() {
//!     drop(i2c);
//!     port.recover().await; // then build a new bus
//! }
//! ```
//!
//! # Multiplexer policy
//!
//! *The channel of the sensor read last stays selected.* Each visit to I0..I7
//! starts with one write of `1 << k` to the multiplexer, which switches from
//! the previous channel to the new one in a single transfer (the TCA9548A
//! applies the new mask at the STOP condition). The multiplexer is never
//! written to "all off" during normal readout, because that would double the
//! number of mux transfers (16 instead of 8 per round) for no benefit:
//!
//! - I8 answers at 0x69 and the channel sensors at 0x68, so **I8 is read with
//!   whatever channel happens to be selected** (channel 7 in a normal round);
//!   there is no address conflict.
//! - Leaving the channel selected is also what bus recovery needs: the nine
//!   SCL pulses of `I2c1Port::recover` only reach the trunk and the *selected*
//!   channel, and a transfer that hung was by construction on the trunk or on
//!   the channel selected for it.
//!
//! [`ImuArray::park`] switches every channel off; the tests call it when they
//! are done.
//!
//! # Without a multiplexer
//!
//! If nothing answers at 0x70, [`bring_up`] looks for sensors directly on the
//! trunk: 0x68 becomes I0 and 0x69 is I8 as usual; I1..I7 are reported
//! missing. This is the two-sensor set-up for the mounting comparison (T8).
//!
//! # What "ready" means
//!
//! [`ImuArray::init_sensor`] marks a sensor ready only if all of this holds:
//! CHIP_ID is 0xD1; the accelerometer reports normal mode; ACC_CONF, ACC_RANGE
//! and FIFO_CONFIG_1 read back as written; ERR_REG is clean; and 25 ms after
//! the FIFO flush FIFO_LENGTH shows at least one frame. A sensor that answers
//! but fails one of these gets a [`Fault`] for which [`Fault::answered`] is
//! true, and one `INFO: I<k> (...): DIAG: ...` line with its registers (see
//! `knock_drivers::bmi160::Diagnostics`). The other sensors are not affected.
//!
//! A sensor can still stop delivering frames *after* it was found ready (for
//! example if it resets on a supply dip: it then answers every transfer with
//! FIFO_LENGTH = 0). Tests that count frames must therefore check the count
//! at the end; [`ImuArray::log_diagnostics`] prints the same `DIAG` line for a
//! sensor that fell silent. `t13_recovery` and `t05_odr_sat` go further and
//! call [`ImuArray::init_sensor`] again for such a sensor during the run;
//! [`Silence`] is the bookkeeping they share for that (when frames last
//! arrived, the open silent episode, the back-off between attempts and the
//! counters for the report).
//!
//! # Errors and recovery
//!
//! Every bus access goes through [`TimeoutI2c`]. A NACK or bus error only
//! affects the sensor being read. A **timeout** means the bus state is
//! unknown: [`ImuArray::drain_round`] stops the round at once and reports it
//! in [`Round::aborted`]; the caller must drop the bus, run
//! `I2c1Port::recover` and build a new bus before continuing.
//!
//! On I2C1 a stuck bus is noticed by the HAL, after
//! [`crate::board::I2C1_TIMEOUT`] per transfer; [`TimeoutI2c`] reports that
//! as [`BusError::Timeout`], so [`classify`] gives [`ErrorClass::Timeout`]
//! and [`Fault::is_timeout`] is true. Every function here stops at the first
//! transfer that fails, so one call costs at most one time limit. (Two in
//! one case: the HAL can take the whole limit to report a NACK whose STOP
//! never appears on the bus; the next transfer then times out.)

use embassy_stm32::gpio::{Level, Output, Speed};
use embassy_stm32::wdg::IndependentWatchdog;
use embassy_stm32::{Peri, peripherals};
use embassy_time::{Delay, Duration, Instant};
use embedded_hal_async::i2c::I2c;
use knock_drivers::bmi160::{self, Bmi160};
use knock_drivers::fifo;
use knock_drivers::health::{self, ErrorClass};
use knock_drivers::tca9548a::{self, Tca9548a};

use crate::board::{I2C1_HZ, I2C1_TIMEOUT, I2c1Port};
use crate::bus::{self, BusError, TimeoutI2c};

/// Number of BMI160 sensors in the array.
pub const SENSORS: usize = 9;

/// Index of the sensor on the trunk (I8, address 0x69).
pub const TRUNK_SENSOR: usize = 8;

/// The multiplexer.
pub const MUX: Tca9548a = Tca9548a::new(tca9548a::DEFAULT_ADDRESS);

/// Size of the FIFO read buffer: 170 whole frames, all a 1024-byte FIFO holds.
pub const DRAIN_BUF_LEN: usize = 170 * fifo::FRAME_LEN;

/// Nominal duration of the longest transfer on I2C1: a full FIFO burst
/// ([`DRAIN_BUF_LEN`] bytes plus address, register and address again). 23.0 ms
/// at 400 kHz, 92.1 ms at 100 kHz; the real bus is somewhat slower, see
/// [`bus::transfer_time`].
pub const LONGEST_TRANSFER: Duration = bus::transfer_time(DRAIN_BUF_LEN as u32 + 3, I2C1_HZ);

// A FIFO burst must never be cut off by the time limit: keep the limit at
// least twice the nominal burst. `t13_recovery`'s watchdog arithmetic uses
// the other side of this: a transfer that works takes at most half the limit.
const _: () = assert!(I2C1_TIMEOUT.as_micros() >= 2 * LONGEST_TRANSFER.as_micros());

/// The readout period all acquisition tests use.
pub const ROUND_PERIOD: Duration = Duration::from_millis(20);

/// Accepted deviation of a sensor's measured frame rate from 400 Hz, in
/// percent (t04 and t05).
///
/// Wider than the BMI160 datasheet's ±1 % (table 2, "output data rate
/// accuracy") on purpose: the rate is measured against the MCU's HSI16 clock,
/// which adds about ±1 %, and the modules on the bench measured −2.9 %,
/// −1.9 % and +1.2 %, following the module and not the wiring. The design
/// does not depend on the exact rate (batches are stamped with MCU time and
/// the host uses each sensor's measured rate), so the limit only has to flag
/// a broken module.
pub const RATE_TOLERANCE_PERCENT: f32 = 4.0;

/// A sensor that has delivered no frames for longer than this is silent (50
/// readout rounds; a working sensor delivers 8 frames per round). `t13` and
/// `t05` re-initialise it during the run; if it is still silent at the end
/// of the run it fails the test.
pub const SILENT_LIMIT: Duration = Duration::from_secs(1);

/// A silent sensor is re-initialised at most once per this period, so one
/// that will not come back costs the others about 42 ms of loop time per
/// second and no more.
pub const REINIT_BACKOFF: Duration = Duration::from_secs(1);

/// Bookkeeping for one sensor that may fall silent: when it last delivered
/// frames, the silent episode that is open, when the next re-initialisation
/// is due, and the counters for the report.
///
/// It holds no bus logic. The test's loop decides which sensors are
/// candidates and does the transfers; the order of calls is:
///
/// ```text
/// frames(at)                      every readout that returned frames
/// resumed()                       after each round: did data come back by itself?
/// due(now, started)               is a re-initialisation due?
///   schedule(now, started)        yes: arm the back-off; true = new episode
///   attempt(now)                  count the attempt that is about to start
///   reinitialised(back)           `init_sensor` worked
/// end(now)                        the episode ends for another reason
/// silent_for(end, started)        at the end of the run: still silent?
/// ```
///
/// All `*_us` arguments are MCU time in microseconds; `started_us` is the
/// start of the run and stands in for "last frames" for a sensor that has not
/// delivered any yet.
#[derive(Debug, Clone, Copy)]
pub struct Silence {
    /// When frames were last received (or the FIFO was last seen to fill by
    /// a re-initialisation).
    last_frames_us: Option<u64>,
    /// `Some` while a silent episode is open: when the silence began (the
    /// value `last_frames_us` had when the episode was opened, or the start
    /// of the run).
    since_us: Option<u64>,
    /// Earliest time of the next re-initialisation while the sensor is silent.
    next_reinit: Instant,
    /// Re-initialisation attempts in the episode that is open (or, when none
    /// is open, in the last one).
    episode_attempts: u32,
    /// Silent episodes over the whole run.
    episodes: u32,
    /// Re-initialisations attempted over the whole run.
    attempts: u32,
    /// Those that put the sensor back in service.
    reinits: u32,
    /// Longest finished silent episode.
    longest_us: u64,
}

impl Silence {
    /// A sensor with no history.
    pub const fn new() -> Self {
        Self {
            last_frames_us: None,
            since_us: None,
            next_reinit: Instant::MIN,
            episode_attempts: 0,
            episodes: 0,
            attempts: 0,
            reinits: 0,
            longest_us: 0,
        }
    }

    /// The sensor delivered frames at `at_us`. An answer with an empty FIFO
    /// is not data: do not call this for it.
    pub const fn frames(&mut self, at_us: u64) {
        self.last_frames_us = Some(at_us);
    }

    /// True while a silent episode is open.
    pub const fn is_open(&self) -> bool {
        self.since_us.is_some()
    }

    /// If an episode is open and frames have arrived since it began (without
    /// a re-initialisation), close it and return how long the sensor was
    /// silent, in microseconds.
    pub fn resumed(&mut self) -> Option<u64> {
        match (self.since_us, self.last_frames_us) {
            (Some(since_us), Some(last_us)) if last_us > since_us => self.end(last_us),
            _ => None,
        }
    }

    /// Close the open episode at `now_us`, if there is one, and return how
    /// long the sensor was silent, in microseconds.
    pub fn end(&mut self, now_us: u64) -> Option<u64> {
        let since = self.since_us.take()?;
        let silent_us = now_us.saturating_sub(since);
        self.longest_us = self.longest_us.max(silent_us);
        Some(silent_us)
    }

    /// True if the sensor has delivered no frames for longer than
    /// [`SILENT_LIMIT`] and the back-off since the last attempt is over.
    pub fn due(&self, now: Instant, started_us: u64) -> bool {
        let quiet_us = now
            .as_micros()
            .saturating_sub(self.last_frames_us.unwrap_or(started_us));
        quiet_us > SILENT_LIMIT.as_micros() && now >= self.next_reinit
    }

    /// Arm the back-off ([`REINIT_BACKOFF`] from `now`) and open an episode
    /// if none is open. Returns true if this opened a new episode: the
    /// moment to log the sensor's registers, once per episode.
    pub fn schedule(&mut self, now: Instant, started_us: u64) -> bool {
        self.next_reinit = now + REINIT_BACKOFF;
        if self.since_us.is_some() {
            return false;
        }
        self.since_us = Some(self.last_frames_us.unwrap_or(started_us));
        self.episodes += 1;
        self.episode_attempts = 0;
        true
    }

    /// Do not try again before `at` (for a longer wait than
    /// [`REINIT_BACKOFF`], for example after an attempt that hung the bus).
    pub const fn retry_at(&mut self, at: Instant) {
        self.next_reinit = at;
    }

    /// Count a re-initialisation attempt that starts at `now_us`. Returns
    /// how long the sensor has been silent so far, in microseconds, and the
    /// number of this attempt within the episode (from 1).
    pub fn attempt(&mut self, now_us: u64) -> (u64, u32) {
        self.episode_attempts += 1;
        self.attempts += 1;
        let since_us = self.since_us.unwrap_or(now_us);
        (now_us.saturating_sub(since_us), self.episode_attempts)
    }

    /// The re-initialisation worked and the sensor is back in service at
    /// `back_us` (`init_sensor` has just seen its FIFO fill). Closes the
    /// episode and returns how long the sensor was silent, in microseconds.
    pub fn reinitialised(&mut self, back_us: u64) -> u64 {
        let silent_us = self.end(back_us).unwrap_or(0);
        self.last_frames_us = Some(back_us);
        self.reinits += 1;
        silent_us
    }

    /// How long the sensor has been delivering no frames at `end_us`, if
    /// that is longer than [`SILENT_LIMIT`].
    pub fn silent_for(&self, end_us: u64, started_us: u64) -> Option<u64> {
        let since = end_us.saturating_sub(self.last_frames_us.unwrap_or(started_us));
        (since > SILENT_LIMIT.as_micros()).then_some(since)
    }

    /// Re-initialisation attempts in the episode that is open (or in the
    /// last one, when none is open).
    pub const fn episode_attempts(&self) -> u32 {
        self.episode_attempts
    }

    /// Silent episodes over the whole run.
    pub const fn episodes(&self) -> u32 {
        self.episodes
    }

    /// Re-initialisations attempted over the whole run.
    pub const fn attempts(&self) -> u32 {
        self.attempts
    }

    /// Re-initialisations that put the sensor back in service.
    pub const fn reinits(&self) -> u32 {
        self.reinits
    }

    /// Longest finished silent episode in microseconds.
    pub const fn longest_us(&self) -> u64 {
        self.longest_us
    }
}

impl Default for Silence {
    fn default() -> Self {
        Self::new()
    }
}

/// A duration in microseconds, printed as seconds with two decimals (`1.02`).
pub struct Secs(pub u64);

impl core::fmt::Display for Secs {
    fn fmt(&self, f: &mut core::fmt::Formatter<'_>) -> core::fmt::Result {
        let centis = self.0 / 10_000;
        write!(f, "{}.{:02}", centis / 100, centis % 100)
    }
}

/// Driver handle for sensor `k` (0x69 for I8, 0x68 for the others).
pub const fn sensor(k: usize) -> Bmi160 {
    if k == TRUNK_SENSOR {
        Bmi160::new(bmi160::ADDR_SDO_HIGH)
    } else {
        Bmi160::new(bmi160::ADDR_SDO_LOW)
    }
}

/// Classify a [`TimeoutI2c`] error for the per-sensor counters.
pub fn classify<E: embedded_hal::i2c::Error>(e: &BusError<E>) -> ErrorClass {
    match e {
        BusError::Timeout => ErrorClass::Timeout,
        BusError::I2c(e) => health::classify_kind(e.kind()),
    }
}

/// Why an operation on one sensor failed.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Fault {
    /// Selecting the sensor's multiplexer channel failed.
    Mux(ErrorClass),
    /// A transfer to the sensor itself failed.
    Bus(ErrorClass),
    /// CHIP_ID was not 0xD1; the payload is the value read.
    WrongChipId(u8),
    /// The accelerometer did not enter normal mode; the payload is PMU_STATUS.
    NotNormalMode(u8),
    /// ERR_REG reported an error after configuration; the payload is ERR_REG.
    Device(u8),
    /// A configuration register did not read back as written.
    ConfigMismatch(bmi160::ConfigMismatch),
    /// The FIFO held less than one frame 25 ms after the flush: the sensor is
    /// configured but delivers no frames. The payload is FIFO_LENGTH in bytes.
    FifoNotFilling(u16),
    /// The sensor sits behind the multiplexer and there is no multiplexer.
    NoMux,
}

impl Fault {
    /// The counter this fault belongs in.
    pub const fn class(&self) -> ErrorClass {
        match self {
            Fault::Mux(c) | Fault::Bus(c) => *c,
            Fault::WrongChipId(_) => ErrorClass::WrongChipId,
            Fault::NoMux => ErrorClass::Nack,
            Fault::NotNormalMode(_)
            | Fault::Device(_)
            | Fault::ConfigMismatch(_)
            | Fault::FifoNotFilling(_) => ErrorClass::Other,
        }
    }

    /// True if the sensor answered as a BMI160 (CHIP_ID 0xD1, no bus error)
    /// and then failed a check: it is present but not usable, as opposed to
    /// absent, unreachable or a different chip. These are the faults for
    /// which a diagnostic line is logged.
    pub const fn answered(&self) -> bool {
        matches!(
            self,
            Fault::NotNormalMode(_)
                | Fault::Device(_)
                | Fault::ConfigMismatch(_)
                | Fault::FifoNotFilling(_)
        )
    }

    /// True if a transfer timed out: the bus needs recovery before it is used
    /// again.
    pub const fn is_timeout(&self) -> bool {
        matches!(self.class(), ErrorClass::Timeout)
    }

    fn from_bmi160<E: embedded_hal::i2c::Error>(e: bmi160::Error<BusError<E>>) -> Self {
        match e {
            bmi160::Error::Bus(e) => Fault::Bus(classify(&e)),
            bmi160::Error::WrongChipId(id) => Fault::WrongChipId(id),
            bmi160::Error::NotNormalMode(pmu) => Fault::NotNormalMode(pmu.0),
            bmi160::Error::Device(err) => Fault::Device(err.0),
            bmi160::Error::ConfigMismatch(m) => Fault::ConfigMismatch(m),
            bmi160::Error::FifoNotFilling(level) => Fault::FifoNotFilling(level),
        }
    }
}

/// One sensor's FIFO contents from one readout.
#[derive(Debug, Clone)]
pub struct Drain<'a> {
    /// The frames read, oldest first.
    pub frames: fifo::Frames<'a>,
    /// FIFO_LENGTH in bytes as read before the burst.
    pub level_bytes: u16,
    /// MCU time right after FIFO_LENGTH was read. The newest frame of the
    /// burst was sampled at most one output period (2.5 ms) before this.
    pub at: Instant,
}

/// One read of a sensor's FIFO into a buffer of the caller, see
/// [`ImuArray::read_fifo_raw`].
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct RawRead {
    /// FIFO_LENGTH in bytes as read before the burst.
    pub level_bytes: u16,
    /// MCU time right after FIFO_LENGTH was read.
    pub at: Instant,
    /// Bytes read into the buffer: `level_bytes`, or the buffer's length if
    /// that is less.
    pub len: usize,
}

/// Timing and outcome of one [`ImuArray::drain_round`].
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Round {
    /// When the round started.
    pub started: Instant,
    /// How long the round took (the "loop time").
    pub took: Duration,
    /// Number of sensors whose readout failed.
    pub faults: u8,
    /// `Some(k)` if the round was abandoned at sensor `k` because of a
    /// timeout. Recover the bus before the next round.
    pub aborted: Option<u8>,
}

/// State of the sensor array.
pub struct ImuArray {
    mux_present: bool,
    ready: [bool; SENSORS],
    fault: [Option<Fault>; SENSORS],
    buf: [u8; DRAIN_BUF_LEN],
}

impl ImuArray {
    /// An array with a multiplexer and no sensor marked ready.
    pub const fn new() -> Self {
        Self {
            mux_present: true,
            ready: [false; SENSORS],
            fault: [None; SENSORS],
            buf: [0; DRAIN_BUF_LEN],
        }
    }

    /// False if [`bring_up`] found no multiplexer (trunk-only mode).
    pub const fn mux_present(&self) -> bool {
        self.mux_present
    }

    /// True if sensor `k` is configured and included in the readout.
    pub const fn is_ready(&self, k: usize) -> bool {
        self.ready[k]
    }

    /// Include sensor `k` in, or exclude it from, [`ImuArray::drain_round`].
    pub const fn set_ready(&mut self, k: usize, ready: bool) {
        self.ready[k] = ready;
    }

    /// Number of sensors that are ready.
    pub fn ready_count(&self) -> usize {
        self.ready.iter().filter(|r| **r).count()
    }

    /// Why sensor `k` failed its last [`ImuArray::init_sensor`], if it did.
    pub const fn fault(&self, k: usize) -> Option<Fault> {
        self.fault[k]
    }

    /// Make sensor `k` addressable: select its multiplexer channel.
    ///
    /// No bus traffic for I8, or for I0 in trunk-only mode.
    pub async fn select<I, E>(&self, i2c: &mut I, k: usize) -> Result<(), Fault>
    where
        I: I2c<Error = BusError<E>>,
        E: embedded_hal::i2c::Error,
    {
        if k == TRUNK_SENSOR {
            return Ok(());
        }
        if !self.mux_present {
            return if k == 0 { Ok(()) } else { Err(Fault::NoMux) };
        }
        MUX.select(i2c, 1 << k)
            .await
            .map_err(|e| Fault::Mux(classify(&e)))
    }

    /// Select sensor `k` and check that it answers with CHIP_ID 0xD1.
    pub async fn probe<I, E>(&self, i2c: &mut I, k: usize) -> Result<(), Fault>
    where
        I: I2c<Error = BusError<E>>,
        E: embedded_hal::i2c::Error,
    {
        self.select(i2c, k).await?;
        sensor(k)
            .check_chip_id(i2c)
            .await
            .map_err(Fault::from_bmi160)
    }

    /// Probe and configure sensor `k` (soft reset, accelerometer normal mode,
    /// 400 Hz, ±16 g, headerless FIFO, configuration read back), then check
    /// that its FIFO fills (25 ms wait, at least one frame); about 42 ms in
    /// all. Marks it ready on success and not ready on failure.
    ///
    /// If the sensor answered but failed a check ([`Fault::answered`]), one
    /// diagnostic line is logged, see [`ImuArray::log_diagnostics`].
    pub async fn init_sensor<I, E>(&mut self, i2c: &mut I, k: usize) -> Result<(), Fault>
    where
        I: I2c<Error = BusError<E>>,
        E: embedded_hal::i2c::Error,
    {
        let result = async {
            self.probe(i2c, k).await?;
            let imu = sensor(k);
            imu.init_accel_fifo(i2c, &mut Delay)
                .await
                .map_err(Fault::from_bmi160)?;
            imu.check_fifo_fills(i2c, &mut Delay)
                .await
                .map(drop)
                .map_err(Fault::from_bmi160)
        }
        .await;
        self.ready[k] = result.is_ok();
        self.fault[k] = result.err();
        if let Err(fault) = &result
            && fault.answered()
        {
            // Best effort: the fault is what the caller gets either way.
            let _ = self.log_diagnostics(i2c, k).await;
        }
        result
    }

    /// Read sensor `k`'s status and configuration registers and log them as
    /// one line:
    ///
    /// ```text
    /// INFO: I2 (mux ch2, 0x68): DIAG: PMU_STATUS=0x10 (acc normal) ... => <conclusion>
    /// ```
    ///
    /// The line is `knock_drivers::bmi160::Diagnostics` printed with
    /// `Display`. Works for any sensor, ready or not; six read transfers
    /// (about 1 ms at 400 kHz). It reads ERR_REG (which clears its flags) and
    /// the data registers (which resets `drdy_acc`); the FIFO is not touched.
    /// If the read itself fails, that is logged instead and returned.
    pub async fn log_diagnostics<I, E>(&self, i2c: &mut I, k: usize) -> Result<(), Fault>
    where
        I: I2c<Error = BusError<E>>,
        E: embedded_hal::i2c::Error,
    {
        let result = match self.select(i2c, k).await {
            Ok(()) => sensor(k)
                .read_diagnostics(i2c)
                .await
                .map_err(|e| Fault::Bus(classify(&e))),
            Err(fault) => Err(fault),
        };
        match result {
            Ok(diagnostics) => {
                crate::note!("I{} ({}): DIAG: {}", k, place(self, k), diagnostics);
                Ok(())
            }
            Err(fault) => {
                crate::note!(
                    "I{} ({}): DIAG: registers could not be read: {:?}",
                    k,
                    place(self, k),
                    fault
                );
                Err(fault)
            }
        }
    }

    /// Read everything in sensor `k`'s FIFO (whole frames only).
    pub async fn drain<I, E>(&mut self, i2c: &mut I, k: usize) -> Result<Drain<'_>, Fault>
    where
        I: I2c<Error = BusError<E>>,
        E: embedded_hal::i2c::Error,
    {
        self.select(i2c, k).await?;
        let imu = sensor(k);
        let bus = |e: BusError<E>| Fault::Bus(classify(&e));
        let level_bytes = imu.fifo_len(i2c).await.map_err(bus)?;
        let at = Instant::now();
        let n = usize::from(level_bytes).min(DRAIN_BUF_LEN) / fifo::FRAME_LEN * fifo::FRAME_LEN;
        imu.read_fifo(i2c, &mut self.buf[..n]).await.map_err(bus)?;
        Ok(Drain {
            frames: fifo::frames(&self.buf[..n]),
            level_bytes,
            at,
        })
    }

    /// Read at most `max_frames` frames from sensor `k`'s FIFO, oldest
    /// first, and leave the rest in the FIFO for the next read.
    ///
    /// Like [`ImuArray::drain`], but the burst is bounded, so the time the
    /// transfer blocks is bounded too (`knock_collect` reads the piezo
    /// stream between sensors). [`Drain::level_bytes`] is the level before
    /// the read: `level_bytes / 6 − frames.len()` frames were left behind,
    /// and the newest frame *read* is that many output periods older than
    /// [`Drain::at`].
    pub async fn drain_up_to<I, E>(
        &mut self,
        i2c: &mut I,
        k: usize,
        max_frames: usize,
    ) -> Result<Drain<'_>, Fault>
    where
        I: I2c<Error = BusError<E>>,
        E: embedded_hal::i2c::Error,
    {
        self.select(i2c, k).await?;
        let imu = sensor(k);
        let bus = |e: BusError<E>| Fault::Bus(classify(&e));
        let level_bytes = imu.fifo_len(i2c).await.map_err(bus)?;
        let at = Instant::now();
        let frames = (usize::from(level_bytes) / fifo::FRAME_LEN)
            .min(max_frames)
            .min(DRAIN_BUF_LEN / fifo::FRAME_LEN);
        let n = frames * fifo::FRAME_LEN;
        imu.read_fifo(i2c, &mut self.buf[..n]).await.map_err(bus)?;
        Ok(Drain {
            frames: fifo::frames(&self.buf[..n]),
            level_bytes,
            at,
        })
    }

    /// Switch sensor `k` from the headerless FIFO frames that
    /// [`ImuArray::init_sensor`] sets up to header mode, and empty its FIFO
    /// (`knock_drivers::bmi160::Bmi160::set_fifo_header_mode`). Returns the
    /// MCU time right after the flush: the FIFO fills from then on.
    ///
    /// For `knock_collect` only. [`ImuArray::drain`],
    /// [`ImuArray::drain_up_to`] and [`ImuArray::drain_round`] parse
    /// headerless frames and must not be used on a sensor in header mode;
    /// read it with [`ImuArray::read_fifo_raw`]. [`ImuArray::init_sensor`]
    /// puts a sensor back into headerless mode.
    pub async fn set_header_mode<I, E>(&self, i2c: &mut I, k: usize) -> Result<Instant, Fault>
    where
        I: I2c<Error = BusError<E>>,
        E: embedded_hal::i2c::Error,
    {
        self.select(i2c, k).await?;
        sensor(k)
            .set_fifo_header_mode(i2c)
            .await
            .map_err(Fault::from_bmi160)?;
        Ok(Instant::now())
    }

    /// Read FIFO_LENGTH of sensor `k`: the level in bytes and the MCU time
    /// right after it was read. The FIFO is not touched.
    pub async fn fifo_level<I, E>(&self, i2c: &mut I, k: usize) -> Result<(u16, Instant), Fault>
    where
        I: I2c<Error = BusError<E>>,
        E: embedded_hal::i2c::Error,
    {
        self.select(i2c, k).await?;
        let level_bytes = sensor(k)
            .fifo_len(i2c)
            .await
            .map_err(|e| Fault::Bus(classify(&e)))?;
        Ok((level_bytes, Instant::now()))
    }

    /// Read what sensor `k`'s FIFO holds into `buf`, as bytes: FIFO_LENGTH,
    /// then one burst of that many bytes (at most `buf.len()`). Nothing is
    /// parsed and nothing is rounded to frames, so it serves either frame
    /// format; in header mode a full FIFO is 1024 bytes, more than the
    /// array's own buffer ([`DRAIN_BUF_LEN`]) holds.
    pub async fn read_fifo_raw<I, E>(
        &self,
        i2c: &mut I,
        k: usize,
        buf: &mut [u8],
    ) -> Result<RawRead, Fault>
    where
        I: I2c<Error = BusError<E>>,
        E: embedded_hal::i2c::Error,
    {
        let (level_bytes, at) = self.fifo_level(i2c, k).await?;
        let len = usize::from(level_bytes).min(buf.len());
        sensor(k)
            .read_fifo(i2c, &mut buf[..len])
            .await
            .map_err(|e| Fault::Bus(classify(&e)))?;
        Ok(RawRead {
            level_bytes,
            at,
            len,
        })
    }

    /// Discard the FIFO contents of sensor `k` (one mux write for I0..I7 and
    /// one command write).
    pub async fn flush<I, E>(&self, i2c: &mut I, k: usize) -> Result<(), Fault>
    where
        I: I2c<Error = BusError<E>>,
        E: embedded_hal::i2c::Error,
    {
        self.select(i2c, k).await?;
        sensor(k)
            .flush_fifo(i2c)
            .await
            .map_err(|e| Fault::Bus(classify(&e)))
    }

    /// Drain the FIFO of every ready sensor in the order I0..I8 and hand each
    /// result to `sink(k, result)`.
    ///
    /// A sensor that fails is reported to `sink` and the round goes on with
    /// the next one, except after a timeout: then the round stops and
    /// [`Round::aborted`] names the sensor.
    pub async fn drain_round<I, E, F>(&mut self, i2c: &mut I, mut sink: F) -> Round
    where
        I: I2c<Error = BusError<E>>,
        E: embedded_hal::i2c::Error,
        F: FnMut(usize, Result<Drain<'_>, Fault>),
    {
        let started = Instant::now();
        let mut faults = 0u8;
        let mut aborted = None;
        for k in 0..SENSORS {
            if !self.ready[k] {
                continue;
            }
            let result = self.drain(i2c, k).await;
            let timed_out = matches!(&result, Err(fault) if fault.is_timeout());
            if result.is_err() {
                faults += 1;
            }
            sink(k, result);
            if timed_out {
                aborted = Some(k as u8);
                break;
            }
        }
        Round {
            started,
            took: started.elapsed(),
            faults,
            aborted,
        }
    }

    /// Discard the FIFO contents of every ready sensor, so a measurement
    /// starts with empty FIFOs. Returns the first fault, if any (the remaining
    /// sensors are still flushed unless it was a timeout).
    pub async fn flush_all<I, E>(&mut self, i2c: &mut I) -> Result<(), (usize, Fault)>
    where
        I: I2c<Error = BusError<E>>,
        E: embedded_hal::i2c::Error,
    {
        let mut first = None;
        for k in 0..SENSORS {
            if !self.ready[k] {
                continue;
            }
            let result = match self.select(i2c, k).await {
                Ok(()) => sensor(k)
                    .flush_fifo(i2c)
                    .await
                    .map_err(|e| Fault::Bus(classify(&e))),
                Err(fault) => Err(fault),
            };
            if let Err(fault) = result {
                first.get_or_insert((k, fault));
                if fault.is_timeout() {
                    break;
                }
            }
        }
        first.map_or(Ok(()), Err)
    }

    /// Switch every multiplexer channel off (best effort; errors are ignored).
    pub async fn park<I: I2c>(&self, i2c: &mut I) {
        if self.mux_present {
            let _ = MUX.disable_all(i2c).await;
        }
    }
}

impl Default for ImuArray {
    fn default() -> Self {
        Self::new()
    }
}

/// Human-readable position of sensor `k`, e.g. `"mux ch3, 0x68"`.
pub fn place(array: &ImuArray, k: usize) -> &'static str {
    const BEHIND_MUX: [&str; 8] = [
        "mux ch0, 0x68",
        "mux ch1, 0x68",
        "mux ch2, 0x68",
        "mux ch3, 0x68",
        "mux ch4, 0x68",
        "mux ch5, 0x68",
        "mux ch6, 0x68",
        "mux ch7, 0x68",
    ];
    match k {
        TRUNK_SENSOR => "trunk, 0x69",
        0 if !array.mux_present() => "trunk, 0x68, no mux",
        _ => BEHIND_MUX[k],
    }
}

/// Find and configure every sensor, logging one line per sensor.
///
/// Returns the array with the sensors that answered, accepted the
/// configuration and fill their FIFO marked ready; [`ImuArray::fault`] tells
/// why the others are not. A sensor that does not answer is logged as
/// `MISSING`; one that answers but fails a check as `NOT READY`, followed by
/// its `DIAG` line. Never fails: a stuck bus is recovered and the sensor
/// reported missing. The caller decides whether sensors that are not ready
/// fail its test.
pub async fn bring_up(port: &mut I2c1Port) -> ImuArray {
    let mut array = ImuArray::new();

    // The multiplexer first: without it only the trunk can be reached.
    let mux = {
        let mut i2c = TimeoutI2c::new(port.bus());
        crate::scan::probe(&mut i2c, MUX.address()).await
    };
    match mux {
        Ok(true) => crate::note!("mux answers at {:#04x}", MUX.address()),
        Ok(false) => {
            array.mux_present = false;
            crate::note!(
                "no mux at {:#04x}: trunk-only mode, looking for I0 at 0x68 and I8 at 0x69 directly on I2C1",
                MUX.address()
            );
        }
        Err(e) => {
            array.mux_present = false;
            let state = port.recover().await;
            crate::note!(
                "mux probe failed ({:?}), bus recovery: {:?}; continuing in trunk-only mode",
                e,
                state
            );
        }
    }

    for k in 0..SENSORS {
        let result = {
            let mut i2c = TimeoutI2c::new(port.bus());
            array.init_sensor(&mut i2c, k).await
        };
        match result {
            Ok(()) => crate::note!("I{} ({}): ready", k, place(&array, k)),
            Err(Fault::NoMux) => crate::note!("I{}: MISSING (behind the absent mux)", k),
            // The DIAG line was logged by `init_sensor` just before this one.
            Err(fault) if fault.answered() => crate::note!(
                "I{} ({}): NOT READY: {:?} (answers, but is not usable; see its DIAG line)",
                k,
                place(&array, k),
                fault
            ),
            Err(fault) => {
                crate::note!("I{} ({}): MISSING: {:?}", k, place(&array, k), fault);
                if fault.is_timeout() {
                    let state = port.recover().await;
                    crate::note!("bus recovery: {:?}", state);
                }
            }
        }
    }
    crate::note!("{} of {} sensors ready", array.ready_count(), SENSORS);
    array
}

/// Logic-analyzer probe output on **Arduino D2 = PD14** (push-pull, initially
/// low). The acquisition tests toggle it once per readout round.
///
/// Takes the spare pin handed out as `Board::probe`.
pub fn probe_pin(pin: Peri<'static, peripherals::PD14>) -> Output<'static> {
    Output::new(pin, Level::Low, Speed::Low)
}

/// Create and start the independent watchdog. It cannot be stopped again:
/// call `pet()` at least once per `timeout` for as long as the firmware runs,
/// including while idling after the test.
///
/// Takes the watchdog handed out as `Board::iwdg`.
pub fn start_watchdog(
    iwdg: Peri<'static, peripherals::IWDG>,
    timeout: Duration,
) -> IndependentWatchdog<'static, peripherals::IWDG> {
    let timeout_us = u32::try_from(timeout.as_micros()).unwrap_or(u32::MAX);
    let mut watchdog = IndependentWatchdog::new(iwdg, timeout_us);
    watchdog.unleash();
    watchdog
}

/// RCC_CSR on the STM32L4: RCC base 0x4002_1000 + 0x94 (checked against
/// `stm32-metapac` 21.0.0, `rcc_l4.rs`).
const RCC_CSR: *mut u32 = 0x4002_1094 as *mut u32;
/// RCC_CSR bit 29, IWDGRSTF: the last reset came from the independent watchdog.
const RCC_CSR_IWDGRSTF: u32 = 1 << 29;
/// RCC_CSR bit 23, RMVF: write 1 to clear the reset flags.
const RCC_CSR_RMVF: u32 = 1 << 23;

/// True if this boot was caused by the independent watchdog. Clears the reset
/// flags, so it answers `true` only once per reset; call it once at start-up.
///
/// embassy-stm32 does not expose the PAC without its `unstable-pac` feature,
/// hence the direct register access.
pub fn take_watchdog_reset_flag() -> bool {
    // SAFETY: RCC_CSR is a valid, always-clocked register on this MCU. The
    // read-modify-write only sets RMVF; it runs once at start-up from the
    // single main task, before anything else touches RCC_CSR (embassy only
    // writes it during `init`, which has finished).
    unsafe {
        let csr = RCC_CSR.read_volatile();
        RCC_CSR.write_volatile(csr | RCC_CSR_RMVF);
        csr & RCC_CSR_IWDGRSTF != 0
    }
}
