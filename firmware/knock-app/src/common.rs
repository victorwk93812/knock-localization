//! What `knock_live` and `knock_collect` share: the per-sensor state of the
//! accelerometer readout with its fault bookkeeping, and the line output.
//!
//! The settings come from the binary's own `config` module
//! (`QUIET_ROUNDS`, `SETTLE`, `PROBE_INTERVAL`, `PROBE_BACKOFF`,
//! `REINIT_RETRY`).

use core::fmt;

use embassy_time::{Duration, Instant};
use embedded_io_async::Write;
use knock_bench::imu::{Fault, Silence};
use knock_bench::report::CsvWriter;
use knock_drivers::health::OutageTracker;
use knock_drivers::knock::{Baseline, SampleRing};

use crate::config::{PROBE_BACKOFF, PROBE_INTERVAL, QUIET_ROUNDS, REINIT_RETRY, SETTLE};

/// Ring buffer length per sensor (320 ms at 400 Hz), as in t07.
pub const RING: usize = 128;

/// What is kept per sensor.
pub struct Sensor {
    /// The newest samples.
    pub ring: SampleRing<RING>,
    /// Gravity estimate for the trigger.
    pub baseline: Baseline,
    /// Out of the readout (not answering, or not usable) since when.
    pub outage: OutageTracker,
    /// When frames last arrived, for "answers but delivers nothing".
    pub silence: Silence,
    /// Earliest time of the next probe while the sensor is out.
    pub next_probe: Instant,
    /// Frames stamped before this time are dropped (start-up after a
    /// re-initialisation).
    pub settle_until: Instant,
    /// Readout rounds in a row that failed.
    pub fail_rounds: u8,
    /// Readout rounds in a row that returned an empty FIFO.
    pub quiet_rounds: u8,
}

impl Sensor {
    pub const fn new() -> Self {
        Self {
            ring: SampleRing::new(),
            baseline: Baseline::new(),
            outage: OutageTracker::new(),
            silence: Silence::new(),
            next_probe: Instant::MIN,
            settle_until: Instant::MIN,
            fail_rounds: 0,
            quiet_rounds: 0,
        }
    }

    /// True if the last readout worked and the sensor is delivering frames:
    /// a knock waits for this sensor's window.
    pub const fn delivering(&self) -> bool {
        self.fail_rounds == 0 && self.quiet_rounds < QUIET_ROUNDS
    }

    /// The sensor was re-initialised at `back`: its old samples do not
    /// connect to the new ones, the chip starts up again, and the baseline
    /// is primed by the first frame after the settling time.
    pub fn restart(&mut self, back: Instant) {
        self.ring = SampleRing::new();
        self.baseline = Baseline::new();
        self.settle_until = back + SETTLE;
        self.fail_rounds = 0;
        self.quiet_rounds = 0;
    }

    /// The sensor leaves the readout at `now`; the next probe is due after
    /// `wait`. Returns true if this starts a new outage.
    pub fn take_out(&mut self, now: Instant, wait: Duration) -> bool {
        self.silence.end(now.as_micros());
        self.next_probe = now + wait;
        self.outage.fail(now.as_micros())
    }
}

/// How long to wait before probing a sensor again after `fault`.
pub fn retry_after(fault: Fault) -> Duration {
    if fault.is_timeout() {
        PROBE_BACKOFF
    } else if fault.answered() {
        REINIT_RETRY
    } else {
        PROBE_INTERVAL
    }
}

/// The line output to the host. A line that cannot be sent is counted and
/// the program goes on: the next knock may get through.
pub struct Link<W> {
    pub csv: CsvWriter<W>,
    /// Lines that could not be sent.
    pub failed: u32,
}

impl<W: Write> Link<W> {
    pub const fn new(out: W) -> Self {
        Self {
            csv: CsvWriter::new(out),
            failed: 0,
        }
    }

    /// Send one line (the terminator is added).
    pub async fn line(&mut self, line: fmt::Arguments<'_>) {
        if self.csv.row(line).await.is_err() {
            self.failed = self.failed.saturating_add(1);
        }
    }
}
