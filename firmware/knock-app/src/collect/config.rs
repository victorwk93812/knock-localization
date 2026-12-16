//! Settings of `knock_collect`, in one place.
//!
//! Every value names the bench test, the document or the reasoning that
//! sets it. The thresholds and window lengths are printed in the settings
//! line (`# knock_collect …`), so every recording says what produced it.

use embassy_time::Duration;

/// `knock_live`'s settings: the accelerometer trigger, the accelerometer
/// window and the fault handling are taken from there unchanged, so both
/// programs trigger, window and recover alike.
#[path = "../config.rs"]
#[allow(dead_code)]
mod live;

// ---------------------------------------------------------------------------
// Shared with knock_live (see `../config.rs` for the source of each value)
// ---------------------------------------------------------------------------

/// The settings line and the status lines are sent again this often while
/// armed and idle (5 s, as the brief for the line format asks).
pub use live::BANNER_EVERY;
/// Accelerometer trigger, window and collection timeout: `TRIGGER_MG`
/// (300 mg, **t06**), `PRE` / `POST` (4 / 16 samples, proposal §4.2, as
/// t07), `COLLECT_TIMEOUT` (200 ms, as t07), `REFRACTORY` (300 ms,
/// **T11**), `QUIET_ROUNDS`.
pub use live::{COLLECT_TIMEOUT, POST, PRE, QUIET_ROUNDS, REFRACTORY, TRIGGER_MG};
/// Fault handling, the values of t05 and **t13**: `FAIL_ROUNDS`,
/// `PROBE_INTERVAL`, `PROBE_BACKOFF`, `REINIT_RETRY`, `SETTLE`,
/// `WATCHDOG_TIMEOUT`, `RECOVERIES_LOGGED`.
pub use live::{
    FAIL_ROUNDS, PROBE_BACKOFF, PROBE_INTERVAL, RECOVERIES_LOGGED, REINIT_RETRY, SETTLE,
    WATCHDOG_TIMEOUT,
};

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
// Both acquisitions at once (reasoned in `main.rs`, "Timing budget";
// none of these is measured: the first run on the board checks them)
// ---------------------------------------------------------------------------

/// Most frames one sensor visit reads while armed (48 frames = 288 bytes =
/// 120 ms of data). What a FIFO holds beyond that stays for the next visit.
///
/// Bounds the time one visit blocks the processor: 298 bytes on the bus are
/// 6.7 ms at 400 kHz, about 8.2 ms with the 23 % by which t04's rounds were
/// slower than nominal. A sensor is visited every 92 ms and delivers 37
/// frames in that time (39 for a module that runs 4 % fast), so a visit
/// normally empties the FIFO.
pub const IDLE_READ_MAX_FRAMES: usize = 48;

/// A sensor visit is put off while the piezo stream is further behind than
/// it always is by more than this. "Always" is `ALIGN_LEAD` plus the time
/// one read takes; "behind" is the age of the newest sample of the buffer
/// just read. The piezo stream comes first; the FIFOs hold 425 ms.
///
/// Not from a test: a fifth of a buffer half.
pub const VISIT_SLACK: Duration = Duration::from_millis(2);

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

/// After an accelerometer sample over the threshold, the piezo stream is
/// read on until this long after that sample before the knock is taken as
/// "accelerometer only": the piezo trigger of the same knock may be in a
/// buffer that has not been looked through yet.
///
/// Not from a test: the piezo onset comes before the accelerometer's
/// sample (which is delayed by its filter), so any time above the 2 ms a
/// buffer can be behind would do; 5 ms.
pub const IMU_GRACE: Duration = Duration::from_millis(5);

/// After a trigger, the FIFOs are read once this much time has passed:
/// the 16 post-trigger samples of a sensor that runs 4 % slow (41.6 ms),
/// 2.5 ms because the sensors are not synchronised, 2.5 ms because the
/// newest frame is up to one sample older than its time stamp, and 3.4 ms
/// to spare.
pub const IMU_POST_WAIT: Duration = Duration::from_millis(50);

/// While a window is incomplete after that, the FIFOs are read again this
/// often, until `COLLECT_TIMEOUT` after the trigger.
pub const COLLECT_RETRY: Duration = Duration::from_millis(5);

/// After the FIFOs were emptied (before re-arming), the firmware does not
/// arm for this long: the FIFOs must hold the pre-trigger samples of the
/// next knock (4 samples = 10 ms, 12.5 ms with the alignment of ±1 sample;
/// doubled).
pub const HISTORY_MIN: Duration = Duration::from_millis(25);

/// If the piezo inputs have not been quiet for this long, the periodic
/// lines say so (`# waiting …`). As the time limit of
/// `knock_bench::piezo::Piezo::settle`.
pub const NOT_QUIET_NOTE: Duration = Duration::from_secs(3);
