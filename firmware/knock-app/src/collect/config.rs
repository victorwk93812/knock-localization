//! Settings of `knock_collect`, in one place.
//!
//! Every value names the bench test, the document or the reasoning that
//! sets it. The thresholds and window lengths are printed in the settings
//! line (`# knock_collect …`), so every recording says what produced it.

use embassy_time::Duration;

/// `knock_live`'s settings: the accelerometer window and the values of the
/// fault handling are taken from there unchanged.
#[path = "../config.rs"]
#[allow(dead_code)]
mod live;

// ---------------------------------------------------------------------------
// Shared with knock_live (see `../config.rs` for the source of each value)
// ---------------------------------------------------------------------------

/// The settings line and the status lines are sent again this often while
/// armed and idle (5 s, as the brief for the line format asks).
pub use live::BANNER_EVERY;
/// Fault handling, the values of t05 and **t13**: `FAIL_ROUNDS`,
/// `PROBE_INTERVAL`, `PROBE_BACKOFF`, `REINIT_RETRY`, `SETTLE`,
/// `WATCHDOG_TIMEOUT`, `RECOVERIES_LOGGED`.
pub use live::{
    FAIL_ROUNDS, PROBE_BACKOFF, PROBE_INTERVAL, RECOVERIES_LOGGED, REINIT_RETRY, SETTLE,
    WATCHDOG_TIMEOUT,
};
/// Accelerometer window and re-arm time: `PRE` / `POST` (4 / 16 samples,
/// proposal §4.2, as t07), `REFRACTORY` (300 ms, **T11**). `TRIGGER_MG`
/// (300 mg, **t06**) is only printed in the settings line: this program
/// does not trigger on the accelerometers. `QUIET_ROUNDS` is used by the
/// code shared with `knock_live`.
pub use live::{POST, PRE, QUIET_ROUNDS, REFRACTORY, TRIGGER_MG};

// ---------------------------------------------------------------------------
// Piezo trigger and window (the values of t09 and t10)
// ---------------------------------------------------------------------------

/// Piezo trigger threshold: deviation from the channel's baseline in ADC
/// counts, for `knock_drivers::piezo::TRIGGER_RUN` (3) samples in a row.
///
/// As **t09** and **t10** (60 counts = 48 mV; the three samples from the
/// t09 log of 10 December 2026). It does not reject 50/60 Hz interference
/// from a charger: collect on battery.
pub const PIEZO_TRIGGER_COUNTS: u16 = 60;

/// Piezo frames kept before the trigger frame (1 ms at 100 kS/s). As
/// **t10**; proposal §4.2.
pub const PIEZO_PRE: usize = 100;

/// Piezo frames kept from the trigger frame on (10 ms). As **t10**;
/// proposal §4.2.
pub const PIEZO_POST: usize = 1000;

/// Buffers (10.24 ms each) in a row without a trigger before the firmware
/// arms: about 50 ms. As `knock_bench::piezo::Piezo::settle`, which t09 and
/// t10 use.
pub const SETTLE_QUIET_CHUNKS: u8 = 5;

/// Wait after start-up before the piezo inputs are looked at, for the
/// front end and the ADC to settle. As **t10**.
pub const FRONT_END_SETTLE: Duration = Duration::from_millis(200);

// ---------------------------------------------------------------------------
// The piezo stream (reasoned in `main.rs`, "Timing budget"; none of these
// is measured: the first run on the board checks them)
// ---------------------------------------------------------------------------

/// The periodic lines are put off while the piezo stream is further behind
/// than it always is by more than this. "Always" is `ALIGN_LEAD` plus the
/// time one read takes; "behind" is the age of the newest sample of the
/// buffer just read.
///
/// Not from a test: a fifth of a buffer half.
pub const LATE_SLACK: Duration = Duration::from_millis(2);

/// How long before the ADC buffer's next half-way interrupt the piezo
/// stream is restarted, so that a read which is woken by that interrupt
/// finds its buffer just complete.
///
/// Not from a test: large against the scheduling delay of the restart (the
/// processor is idle then), small against the 10.24 ms it protects.
pub const ALIGN_LEAD: Duration = Duration::from_micros(500);

/// A restart of the piezo stream that lands more than this beyond where
/// it was aimed is done again (at most `ALIGN_RETRIES` times in a row).
/// One that slips past the interrupt lands a whole buffer half (10.24 ms)
/// late, so anything between 1 ms and 9 ms would do.
pub const ALIGN_TOLERANCE: Duration = Duration::from_millis(2);

/// See `ALIGN_TOLERANCE`. After this many attempts the stream is used as
/// it is; `align_us` in the status line shows it.
pub const ALIGN_RETRIES: u8 = 3;

/// The settings and status lines are sent even while the piezo stream is
/// behind once they are this long overdue: a run in which the budget does
/// not hold must still report its numbers.
pub const BANNER_OVERDUE: Duration = Duration::from_secs(2);

// ---------------------------------------------------------------------------
// The accelerometer readout after a knock (reasoned in `main.rs`, "The
// accelerometer window"; not measured either)
// ---------------------------------------------------------------------------

/// After a trigger, the first FIFO is read once this much time has passed:
/// the 16 post-trigger samples of a sensor that runs 4 % slow (41.6 ms),
/// 2.5 ms because the sensors are not synchronised, 2.5 ms because the
/// newest frame is up to one sample older than its time stamp, and 3.4 ms
/// to spare. The sensors after the first are read later still.
pub const IMU_POST_WAIT: Duration = Duration::from_millis(50);

/// A sensor whose window is not complete after its readout is read again
/// this long after the check (two samples).
pub const COLLECT_RETRY: Duration = Duration::from_millis(5);

/// Such extra reads are given up this long after the last sensor's
/// readout. `IMU_POST_WAIT` should make them unnecessary; `top_ups` in the
/// status line counts them.
pub const TOP_UP_LIMIT: Duration = Duration::from_millis(20);

/// A sensor is set up again after this many unusable FIFO readouts in a row
/// (`broken` in the status line), at the earliest `REINIT_RETRY` after it
/// was last set up.
///
/// Not from a test: after the first, because a set-up costs about 42 ms and
/// the settling time between two knocks, and an unusable readout costs a
/// knock's window of that sensor.
pub const REPAIR_AFTER: u32 = 1;

/// Log lines per knock that show the bytes a FIFO readout could not be read
/// from: both reads of two sensors.
pub const JUNK_LINES: u8 = 4;

/// Bytes shown in such a line: two frames and a bit.
pub const JUNK_BYTES: usize = 16;

/// **Test builds only**, `None` in a normal build. Built with
/// `KNOCK_COLLECT_PROVOKE=<k>` (0 to 8) in the environment, the firmware
/// leaves the FIFO of sensor I`<k>` headerless at start-up and reads it as if
/// it were in header mode: the sensor answers and delivers bytes that are no
/// frames, until it is set up again. This tries the detection and the
/// repair on the board, once per reset; it is not the fault of 23 December
/// 2026, whose cause is not known.
pub const PROVOKE: Option<usize> = match option_env!("KNOCK_COLLECT_PROVOKE") {
    Some(text) => {
        let text = text.as_bytes();
        assert!(
            text.len() == 1 && text[0] >= b'0' && text[0] <= b'8',
            "KNOCK_COLLECT_PROVOKE must be a sensor number, 0 to 8"
        );
        Some((text[0] - b'0') as usize)
    }
    None => None,
};

/// Samples kept per sensor from a readout: what a FIFO holds in header
/// mode (143) and what arrives while it is read and topped up.
pub const HISTORY: usize = 192;

/// A sensor's sample period is measured over this time: its FIFO, read to
/// its end (or emptied) at one moment, is asked for its level this much
/// later. 120 frames, so one frame more or less is 0.8 %; and less than
/// the 351 ms after which the FIFO of a module that runs 4 % fast is full
/// (the level is then no count, and the measurement is dropped).
pub const RATE_SPAN: Duration = Duration::from_millis(300);

/// After a sensor's FIFO was emptied by the firmware (when the sensor is
/// set up), the firmware does not arm for this long: the FIFO must hold
/// the pre-trigger samples of the next knock (4 samples = 10 ms, 12.5 ms
/// with the alignment of ±1 sample; doubled).
pub const HISTORY_MIN: Duration = Duration::from_millis(25);

/// If the piezo inputs have not been quiet for this long, the periodic
/// lines say so (`# waiting …`). As the time limit of
/// `knock_bench::piezo::Piezo::settle`.
pub const NOT_QUIET_NOTE: Duration = Duration::from_secs(3);
