//! `knock_collect`: collection mode (proposal §4.4, §7.1).
//!
//! For every knock: the raw accelerometer window of all nine sensors and the
//! raw piezo window of all four discs, from the same knock, as text lines on
//! the virtual COM port. Nothing is computed from them here.
//!
//! Wiring: the full array on the plate (TCA9548A + I0…I7, I8 on the trunk)
//! and the piezo front end on A0…A3. **Run on battery:** the piezo trigger
//! does not reject 50/60 Hz interference from a charger. LED2 on = armed.
//!
//! Ran on the plate on 21 December 2026 in short check sessions
//! (`docs/bench/STATUS.md`, "Notes on knock_collect"). "Timing budget" and
//! "The accelerometer window" are arithmetic and datasheet, with what was
//! seen where it is known; the `# status` lines report the numbers.
//!
//! # Output on the virtual COM port (921600 8N1)
//!
//! ```text
//! # knock_collect 0.3.0 thr_counts=60 thr_mg=300.0 imu_pre=4 imu_post=16 imu_hz=400 piezo_pre=100 piezo_post=1000 piezo_hz=100000
//! # status sensors=111111111 state=armed knocks=3 i2c_errors=0 bus_recoveries=0 reinits=0 pauses=0 tx_failed=0
//! # status acq adc_lost=0 adc_overruns=0 imu_short=0 top_ups=0 rate_rejected=0 period_us=2500,2573,2548,2500,2470,2500,2500,2531,2500
//! # status fifo broken=0 resyncs=0 skips=27 overreads=0 frames=143,143,143,143,143,143,143,143,143 tail=12,12,13,12,12,12,12,13,12 unusable=000000000
//! # status timing late_us=1612/3950 unread_us=10480/13100 proc_us=1110/1330 readout_us=268400/271900 align_us=1498 copy_us=1004
//! # ready
//! K:1,P2,81234
//! I:0,-4,-10830,12,-31,1002        20 rows per sensor, sensors in order
//! P:-100,1908,1907,1894,1893       1100 rows
//! E:1,180,1100,ok
//! # ready
//! ```
//!
//! The lines and the flags of `E` are defined and tested in
//! `knock_drivers::collect`; `docs/app/collect.md` describes them for the
//! host side.
//!
//! # The sensor bus is silent while the firmware waits for a knock
//!
//! The first run on the assembled plate (18 December 2026) showed that
//! traffic on I2C1 disturbs the piezo samples: for the few milliseconds of
//! a FIFO read a quiet channel carried a pattern of some tens of counts,
//! with single samples of 90 to 190, and the trigger fired on it every few
//! seconds with nobody at the plate. With the ADC alone (t09, t10) the same
//! plate was clean. The cause on the hardware side is not known.
//!
//! So this program makes **no transfer on I2C1** from the moment the piezo
//! stream is restarted (the baseline is taken from then on) until the
//! piezo window of the next knock is complete. In the code: the bus is
//! used by `Collector::knock` and `Collector::rearm` and by nothing else,
//! and `# ready` is sent after `rearm` has returned and the inputs have
//! been quiet since.
//!
//! - The ADC free-runs into a DMA buffer of 20.48 ms, read in halves
//!   (10.24 ms, `Piezo::read_chunk`). While armed, each half is searched
//!   for the trigger (`Trigger::scan`) and copied into the window recorder,
//!   which so always holds the last 11 ms. Nothing else runs.
//! - The accelerometers keep sampling into their FIFOs, which are full
//!   after 357 ms and from then on overwrite their oldest frames: at any
//!   moment a FIFO holds that sensor's last 357 ms.
//! - On a piezo trigger the piezo window is completed (10 ms after the
//!   trigger). From then on the ADC is not needed. 50 ms after the trigger
//!   the FIFOs are read, one sensor after the other, each sensor's window
//!   (−4…+15 samples around the trigger time) is cut out of what its FIFO
//!   held, and the lines are sent (about 0.4 s).
//! - Then the bus work that is due is done (`Collector::service`), the
//!   piezo stream is restarted, and when the inputs have been quiet for
//!   50 ms and 300 ms have passed since the trigger: `# ready`.
//!
//! What this gives up: a knock that the piezo trigger misses is not seen
//! at all. The earlier version sent it as `K:<n>,I<k>,…` with the flag
//! `no_piezo`, from an accelerometer over 300 mg; that needs the
//! accelerometers read while armed, which is what disturbs the piezos. It
//! is removed, not kept behind a switch: a switch would bring back the
//! false triggers together with the knocks it is for. `no_piezo` remains
//! for a knock whose piezo window lost samples.
//!
//! Between a knock's `K` and `E` lines nothing else is sent, and `# ready`
//! follows every knock once the firmware is armed again.
//!
//! # The accelerometer window
//!
//! ## Reading a FIFO that has overflowed
//!
//! The datasheet (BST-BMI160-DS000-09, §2.5.2.1): "In the case of overflows
//! the FIFO will overwrite the oldest data. A skip frame will be prepended
//! at the next FIFO readout if the available FIFO space falls below the
//! maximum size frame." Skip frames exist in header mode only (§2.5.1.5).
//! It does not say that the data left after an overwrite begin on a frame
//! boundary, nor what a read returns that is under way when the next frame
//! arrives and needs room. In the headerless mode the rest of the firmware
//! uses, a slip of a byte would turn every sample into nonsense with
//! nothing to show it.
//!
//! So `Collector::service` switches each sensor's FIFO to **header mode**
//! after `ImuArray::init_sensor` has set it up: every frame then begins
//! with the byte `0x84`, and `knock_drivers::fifo_header::scan` checks each
//! one. It takes the newest run of frames with nothing between them, counts
//! a skip frame, and finds the frames again after bytes that are no frame.
//! A frame costs 7 bytes instead of 6: 143 frames (357 ms) instead of 170.
//!
//! Each sensor is read twice in a row:
//!
//! 1. FIFO_LENGTH, then a burst of that many bytes (1024 when full, 23 ms
//!    on the bus). During it about 11 new frames arrive; the first of them
//!    meets a full FIFO. Whatever the chip does then happens at the old end
//!    of the data, which is not needed.
//! 2. At once FIFO_LENGTH again, then those bytes (about 12 frames). The
//!    FIFO has room now, so this is an ordinary read of a FIFO that is not
//!    full, as every bench test does it: the newest frame was sampled at
//!    most one period before FIFO_LENGTH was read. That moment stamps the
//!    newest frame, and the frames of both reads are counted back from it.
//!
//! The second read must be frames from its first byte to its last (a skip
//! frame in front of them is accepted: a frame that arrived just as the
//! first read began met a full FIFO, and the chip reports that with the
//! next read; it is logged). If it is not, or the first read ends in bytes
//! that are no frame, the sensor has no rows for that knock (`imu_short`
//! and `fifo_overflow`, `broken` and `unusable` in the status line), and it
//! is set up again before the firmware arms (see "Faults").
//!
//! ## Placing the window
//!
//! As before, the newest frame is taken to have the time of its stamp (it
//! is up to 2.5 ms older) and the window's sample 0 is the frame nearest to
//! the trigger time. What is new is the distance: the stamp is taken when
//! the sensor is read, 80 ms after the trigger for I0 and 330 ms for I8, so
//! the trigger sample lies 32 to 131 frames back (it was 20 to 44). Over
//! that distance the module's own rate matters: the modules on the bench
//! ran from 2.9 % slow to 1.2 % fast, and 2.9 % of 131 frames is 3.8
//! frames.
//!
//! So each sensor's period is measured (`knock_drivers::collect::
//! RateEstimate`): a FIFO that was read to its end at one moment is asked
//! for its level 300 ms later, which counts the frames of those 300 ms to
//! one frame. That is done once before the firmware first arms (after the
//! switch to header mode, which empties the FIFO) and again after every
//! knock while the piezo rows go out, and the measurements are summed.
//! The windows are placed, and the `t_us` of the `I` rows computed, with
//! that period; `period_us` in the status line shows it.
//!
//! | | Earlier (FIFOs read every 92 ms) | Now |
//! |---|---|---|
//! | Stamp of the newest frame | 0 to 2.5 ms late | the same |
//! | Frames from the stamp back to the trigger | 20 to 44 | 32 (I0) to 131 (I8) |
//! | Error from a module 2.9 % off, nominal period | 0.6 to 1.3 samples | 0.9 to 3.8 samples |
//! | The same with the measured period | (not measured) | 0.1 to 0.5 samples after one measurement (0.35 % RMS), under 0.2 after five |
//!
//! Until a sensor's first measurement the nominal 2.5 ms is used; that can
//! only be the case if the measurement before arming was rejected.
//!
//! # Timing budget
//!
//! Per 10.24 ms (one buffer half), while armed and quiet:
//!
//! | Step | Cost | From |
//! |---|---|---|
//! | Read: the HAL copies 4096 samples out of the DMA buffer | about 1.2 ms | measured at start-up on 18 December 2026: `copy_us` = 1199 |
//! | `Trigger::scan`: trigger and baseline in one pass | about 1.0 ms | 1024 frames × 56 machine instructions (counted in the release build), taken as 80 cycles |
//! | Copy into the recorder | under 0.1 ms | one 8 kB copy |
//! | **Total** | **about 2.3 ms of 10.24 ms** | |
//!
//! `proc_us` (the second and third row) should be about 1100. The 3953 of
//! the first run came from the bursts themselves: a frame with a sample
//! beyond the threshold takes the slow path of `Trigger::scan`, and during
//! a burst most frames did. The one-sample spikes of the inputs (about 1500
//! per second over the four channels) cost two slow frames each, under 1 %.
//!
//! What decides whether piezo samples are lost is how old the oldest
//! *unread* sample gets: the DMA buffer holds 20.48 ms. When a read
//! returns, the newest sample of its half is `late_us` old (normally
//! `ALIGN_LEAD` + the copy, about 1.7 ms; the first run had 2.3 ms). The
//! only other thing the loop does is send the five periodic lines every
//! 5 s (about 6 ms, and the task sleeps while the UART sends).
//!
//! After a knock (times after the trigger, at 400 kHz, the bus taken as
//! 1.25 times nominal as t04 measured 1.23):
//!
//! | Step | Time |
//! |---|---|
//! | Piezo window complete | 10 to 21 ms |
//! | Wait for the post-trigger samples | until 50 ms |
//! | Nine sensors × (1024 + 84 bytes + addressing) | 9 × 32 ms: until about 340 ms |
//! | `K`, 180 `I` rows, 1100 `P` rows, `E` (about 36 kB at 921600 baud) | until about 0.73 s |
//! | Stream restart (up to 31 ms), 6 quiet buffers | `# ready` at about 0.83 s |
//!
//! The earlier version was ready after about 0.6 s. The readout must finish
//! before the FIFO of the last sensor has overwritten the samples from
//! before the trigger: I8 is read 310 ms after the trigger and needs the
//! samples from 12.5 ms before it, 337 ms of frames for a module that runs
//! 4 % fast, of the 357 ms a FIFO holds. A compile-time check keeps that.
//!
//! What was assumed, each visible in the status lines (seen on 21 December
//! 2026: `readout_us` 271 400, `proc_us` 1120, `tail` 10 to 12):
//!
//! - that header mode works on these modules as the datasheet says, that a
//!   full FIFO reads as a skip frame and 143 frames, and that the frames
//!   are whole: `frames`, `skips`, `resyncs`, `broken`, `overreads`;
//! - that the second read brings the frames of the first read's duration
//!   and connects to it: `tail` (about 12), and the knock's onset in the
//!   `I` rows at sample 1 or 2 on every sensor;
//! - the duration of the readout: `readout_us` (about 290 000);
//! - the period measurement: `period_us` against the rates t05 measured,
//!   `rate_rejected` = 0;
//! - the processing time now that the bursts are gone: `proc_us`;
//! - that the stream restart lands where it is aimed (`align_us` about
//!   500 + `copy_us`): the HAL wakes the reader only at the DMA half and
//!   full interrupts, so a stream restarted just *after* one would always
//!   be read 10 ms late (the firmware restarts again if it sees that).
//!
//! # Faults
//!
//! With no traffic while armed, a sensor that fails is found at the next
//! readout, and the work that follows is done in `Collector::service`,
//! after that knock has been sent and before the firmware arms again:
//!
//! - A transfer that times out: the bus is recovered and that sensor leaves
//!   the readout. A readout that fails otherwise is retried at the next
//!   knock; after `FAIL_ROUNDS` failures in a row it leaves the readout.
//!   The knock is sent without that sensor's rows.
//! - A sensor outside the readout is probed before each arming (at most
//!   every 500 ms) and re-initialised when it answers. There is no probe
//!   while armed: a sensor that is plugged back in returns with the next
//!   knock or pause.
//! - A sensor that answers but whose FIFO was empty at a readout is
//!   re-initialised; its registers are logged first (`DIAG` line).
//! - A sensor that answers but whose FIFO data could not be used is
//!   re-initialised in the same way (`knock_drivers::repair`), after the
//!   first such readout (`REPAIR_AFTER`) and at most every `REINIT_RETRY`.
//!   The log shows the first bytes that are no frame, for either read.
//!   Seen on 23 December 2026 on I5: every readout unusable for 16 h, with
//!   the sensor answering all the time and nothing repairing it; it was
//!   good again after a restart. The cause and the bytes are not known, and
//!   whether this repair would have cleared that state is not known either;
//!   it cleared a provoked one (`PROVOKE`) on the board. It does what a restart
//!   does to the sensor, short of the supply: soft reset (all registers
//!   back to their defaults), configuration, FIFO flush, and another flush
//!   with the switch to header mode.
//! - Piezo samples lost (the reader fell behind): counted, flagged on the
//!   next `E` line, `# paused adc_lost`, and the stream is restarted.
//! - The ADC stops delivering: `# error …`, and the watchdog resets the
//!   board.
//! - The independent watchdog (2 s) is fed after every buffer half, before
//!   each sensor is read or set up, and while a knock is sent.

#![no_std]
#![no_main]

// `knock_live`'s per-sensor state is not used here (`Imu` takes its place).
#[path = "../common.rs"]
#[allow(dead_code)]
mod common;
mod config;

use core::fmt;

use embassy_executor::Spawner;
use embassy_stm32::gpio::Output;
use embassy_stm32::peripherals;
use embassy_stm32::wdg::IndependentWatchdog;
use embassy_time::{Duration, Instant, Timer};
use embedded_io_async::Write;
use knock_bench::board::{self, BlockingI2c1, Board};
use knock_bench::bus::{self, TimeoutI2c};
use knock_bench::imu::{self, Fault, ImuArray, SENSORS, Secs};
use knock_bench::note;
use knock_bench::piezo::{self, Piezo, PiezoError};
use knock_bench::report::CSV_LINE_CAP;
use knock_drivers::collect::{
    self, Acquisition, Banner, End, Fifos, Flags, ImuRow, Knock, PiezoRow, RateEstimate, Ready,
    Source, State, Status, StreamClock, Timing,
};
use knock_drivers::fifo_header::{self, Scan};
use knock_drivers::health::OutageTracker;
use knock_drivers::knock::{self, SampleRing, WindowError};
use knock_drivers::piezo::{self as sig, CHANNELS, IdleStats, Recorder, Trigger};
use knock_drivers::repair::RepairTracker;
use knock_drivers::{Accel, bmi160, zone};

use crate::common::{Link, retry_after};
use crate::config::{
    ALIGN_LEAD, ALIGN_RETRIES, ALIGN_TOLERANCE, BANNER_EVERY, BANNER_OVERDUE, COLLECT_RETRY,
    FAIL_ROUNDS, FRONT_END_SETTLE, HISTORY, HISTORY_MIN, IMU_POST_WAIT, JUNK_BYTES, JUNK_LINES,
    LATE_SLACK, NOT_QUIET_NOTE, PIEZO_POST, PIEZO_PRE, PIEZO_TRIGGER_COUNTS, POST, PRE,
    PROBE_BACKOFF, PROBE_INTERVAL, PROVOKE, RATE_SPAN, RECOVERIES_LOGGED, REFRACTORY, REINIT_RETRY,
    REPAIR_AFTER, SETTLE, SETTLE_QUIET_CHUNKS, TOP_UP_LIMIT, TRIGGER_MG, WATCHDOG_TIMEOUT,
};

/// Version printed in the settings line.
const VERSION: &str = env!("CARGO_PKG_VERSION");
/// Accelerometer window length in samples.
const IMU_WINDOW: usize = PRE + POST;
/// Piezo window length in frames.
const PIEZO_WINDOW: usize = PIEZO_PRE + PIEZO_POST;
/// Duration of one read of the piezo stream (half the DMA buffer).
const CHUNK: Duration =
    Duration::from_micros(piezo::CHUNK_FRAMES as u64 * piezo::SAMPLE_PERIOD_US as u64);
/// The watchdog is fed after this many piezo rows (about 19 ms on the line).
const PIEZO_ROWS_PER_PET: usize = 64;

/// The settings line.
const BANNER: Banner<'static> = Banner {
    version: VERSION,
    thr_counts: PIEZO_TRIGGER_COUNTS,
    thr_mg: TRIGGER_MG,
    imu_pre: PRE,
    imu_post: POST,
    piezo_pre: PIEZO_PRE,
    piezo_post: PIEZO_POST,
};

// The settings are usable, and every protocol line fits one line of the
// writer with its terminator.
const _: () = assert!(BANNER.is_valid());
const _: () = assert!(collect::SENSORS == SENSORS);
const _: () = assert!(collect::IMU_HZ as u64 * knock::SAMPLE_PERIOD_US == 1_000_000);
const _: () = assert!(collect::PIEZO_HZ == piezo::SAMPLE_RATE_HZ);
const _: () = assert!(collect::BANNER_LINE_MAX < CSV_LINE_CAP);
const _: () = assert!(collect::STATUS_LINE_MAX < CSV_LINE_CAP);
const _: () = assert!(collect::KNOCK_LINE_MAX < CSV_LINE_CAP);
const _: () = assert!(collect::IMU_ROW_LINE_MAX < CSV_LINE_CAP);
const _: () = assert!(collect::PIEZO_ROW_LINE_MAX < CSV_LINE_CAP);
const _: () = assert!(collect::END_LINE_MAX < CSV_LINE_CAP);
// The recorder's history covers the pre-trigger part and the trigger's lag
// before the firmware arms (it is fed from the stream restart on).
const _: () = assert!(
    SETTLE_QUIET_CHUNKS as usize * piezo::CHUNK_FRAMES >= PIEZO_PRE + sig::TRIGGER_RUN as usize
);
// The post-trigger wait covers the window.
const _: () = assert!(IMU_POST_WAIT.as_micros() > POST as u64 * knock::SAMPLE_PERIOD_US);

/// A sensor may run this much faster or slower than 400 Hz, in percent
/// (as t04 and t05 accept).
const RATE_TOLERANCE_PERCENT: u64 = 4;
/// Frames that arrive while a full FIFO is read, with some to spare: the
/// length assumed for the second read of a sensor.
const TAIL_FRAMES: u32 = 16;
/// Nominal bus time of one sensor's readout after a knock: the mux write
/// (2 bytes), FIFO_LENGTH (5) and the burst of a full FIFO (3 + 1024), then
/// FIFO_LENGTH and the burst of what arrived meanwhile. 26 ms at 400 kHz.
const SENSOR_READ_NOMINAL: Duration = bus::transfer_time(
    2 + 5 + 3 + bmi160::FIFO_CAPACITY as u32 + 5 + 3 + TAIL_FRAMES * fifo_header::FRAME_LEN as u32,
    board::I2C1_HZ,
);
/// The same on the real bus: a quarter more (t04's rounds took 23 % longer
/// than nominal).
const SENSOR_READ: Duration = Duration::from_micros(SENSOR_READ_NOMINAL.as_micros() * 5 / 4);
/// From the oldest sample of a window to the trigger: the pre-trigger
/// samples, and two more for the stamp (up to one sample late) and the
/// rounding to the nearest sample.
const WINDOW_LEAD: Duration = Duration::from_micros((PRE as u64 + 2) * knock::SAMPLE_PERIOD_US);
// When the last sensor is read, its FIFO still holds the samples from
// before the trigger: the time from the oldest sample of the window to that
// read, in frames of a sensor that runs fast, is less than a FIFO holds.
// (At 100 kHz the bus is too slow for this program, as for `knock_live`;
// it still builds.)
const _: () = assert!(
    board::I2C1_HZ < 400_000
        || (WINDOW_LEAD.as_micros()
            + IMU_POST_WAIT.as_micros()
            + (SENSORS as u64 - 1) * SENSOR_READ.as_micros())
            * (100 + RATE_TOLERANCE_PERCENT)
            / 100
            <= fifo_header::CAPACITY_FRAMES as u64 * knock::SAMPLE_PERIOD_US
);
// A sensor's history takes a full FIFO and what arrives while it is read
// and topped up.
const _: () = assert!(
    board::I2C1_HZ < 400_000
        || fifo_header::CAPACITY_FRAMES as u64
            + (SENSOR_READ.as_micros() + TOP_UP_LIMIT.as_micros() + 2 * COLLECT_RETRY.as_micros())
                * (100 + RATE_TOLERANCE_PERCENT)
                / 100
                / knock::SAMPLE_PERIOD_US
            < HISTORY as u64
);
// A period measurement ends before the FIFO of a fast sensor is full, with
// the time between two looks at the clock while the piezo rows go out.
const _: () = assert!(
    (RATE_SPAN.as_micros() + LINES_BUDGET.as_micros()) * (100 + RATE_TOLERANCE_PERCENT) / 100
        < fifo_header::FULL_LEVEL_BYTES as u64 / fifo_header::FRAME_LEN as u64
            * knock::SAMPLE_PERIOD_US
);
// A read never asks for more than the buffer of one FIFO.
const _: () = assert!(bmi160::FIFO_CAPACITY <= u16::MAX as usize);

/// Time allowed between two `watchdog.pet()` calls for the lines on the
/// virtual COM port: at most `PIEZO_ROWS_PER_PET` piezo rows, the 20
/// accelerometer rows of one sensor, or the periodic lines; under 1900
/// bytes, 20 ms at 921600 baud.
const LINES_BUDGET: Duration = Duration::from_millis(20);

/// Upper bound of the time between two `watchdog.pet()` calls. With T =
/// `board::I2C1_TIMEOUT` (a transfer that works takes at most T/2, see
/// `knock_bench::imu::LONGEST_TRANSFER`):
///
/// ```text
///   300 ms     the wait of a period measurement (`RATE_SPAN`); or 50 ms,
///              the re-initialisation of one sensor
/// + T          the transfers to one sensor that works (two bursts)
/// + 2 x T      the last transfer hangs
/// + 20 ms      lines
/// = 3 T + 320 ms = 620 ms at 400 kHz, 1070 ms at 100 kHz
/// ```
const WORST_GAP: Duration = Duration::from_micros(
    RATE_SPAN.as_micros() + 3 * board::I2C1_TIMEOUT.as_micros() + LINES_BUDGET.as_micros(),
);
// The IWDG runs from the LSI oscillator, which may be several percent fast.
const _: () = assert!(WORST_GAP.as_micros() * 100 <= WATCHDOG_TIMEOUT.as_micros() * 85);
// The wait for the post-trigger samples is not longer than that of a
// period measurement.
const _: () = assert!(IMU_POST_WAIT.as_micros() <= RATE_SPAN.as_micros());

/// The sensor bus as this program uses it.
type Bus<'d> = TimeoutI2c<BlockingI2c1<'d>>;

/// What the piezo stream is being read for.
#[derive(Clone, Copy, PartialEq, Eq)]
enum Phase {
    /// Waiting for the inputs to stay quiet. `quiet` counts the buffers in
    /// a row without a trigger; `primed` is false until the first buffer
    /// has set the baseline.
    Settling { quiet: u8, primed: bool },
    /// Armed: looking for the trigger.
    Waiting,
    /// The trigger fired; the recorder is taking the rest of the window.
    Capturing,
}

/// What one buffer of the piezo stream brought.
#[derive(Clone, Copy, PartialEq, Eq)]
enum Event {
    /// Nothing to act on.
    Idle,
    /// The trigger fired in this buffer.
    Triggered {
        /// The channel that fired.
        channel: u8,
        /// MCU time of the trigger frame in µs.
        t_us: u64,
        /// The window is already complete.
        complete: bool,
    },
    /// The window of an earlier trigger is complete.
    Complete,
}

/// One buffer of the piezo stream, read and looked through.
struct Step {
    /// When the read finished.
    read_at: Instant,
    /// Age of the buffer's newest sample at that moment, in µs.
    late_us: u64,
    /// Time spent looking through the buffer, in µs.
    proc_us: u64,
    event: Event,
}

/// The piezo side: the ADC stream, the trigger and the window recorder.
struct Stream {
    piezo: Piezo,
    trigger: Trigger,
    recorder: Recorder<'static>,
    clock: StreamClock,
    phase: Phase,
    /// Time one read takes when its data is already there (the HAL copies
    /// it out of the DMA buffer), measured by [`Stream::calibrate`].
    copy: Duration,
}

impl Stream {
    fn new(piezo: Piezo, recorder: Recorder<'static>) -> Self {
        Self {
            piezo,
            trigger: Trigger::new(PIEZO_TRIGGER_COUNTS),
            recorder,
            clock: StreamClock::start(0, piezo::CHUNK_FRAMES as u32, piezo::SAMPLE_PERIOD_US),
            phase: Phase::Settling {
                quiet: 0,
                primed: false,
            },
            copy: Duration::from_millis(1),
        }
    }

    /// Measure how long one read takes when its data is already there:
    /// discard, wait until a whole half has arrived, read. Call once at
    /// start-up; takes 11 ms.
    async fn calibrate(&mut self) -> Result<(), PiezoError> {
        self.piezo.resync();
        Timer::after(CHUNK + ALIGN_LEAD).await;
        let started = Instant::now();
        self.piezo.read_chunk().await?;
        // More than half a buffer half would be a fault somewhere else.
        self.copy = started.elapsed().min(CHUNK / 2);
        Ok(())
    }

    /// The age of the newest sample of a buffer when its read returns, if
    /// nothing delays the reader: where [`Stream::restart`] aims.
    fn aimed_late(&self) -> Duration {
        ALIGN_LEAD + self.copy
    }

    /// Start the stream anew: discard what the ADC buffer holds, forget the
    /// trigger's runs and the recorder's contents, and settle again.
    ///
    /// The HAL wakes the reader only when the DMA passes the middle or the
    /// end of its buffer. A stream that begins right after such a moment
    /// would have every read finish a whole half (10.24 ms) after its last
    /// sample. So the stream is started `ALIGN_LEAD` *before* one: read one
    /// half to find such a moment (the read returns one copy time after
    /// it), wait for the next but `ALIGN_LEAD`, and discard again. Takes up
    /// to 31 ms.
    async fn restart(&mut self) -> Result<(), PiezoError> {
        loop {
            self.piezo.resync();
            match self.piezo.read_chunk().await {
                Ok(_) => break,
                // Cannot happen right after a discard; try again if it does.
                Err(PiezoError::Overrun) => {}
                Err(e) => return Err(e),
            }
        }
        Timer::at(Instant::now() + CHUNK - self.copy - ALIGN_LEAD).await;
        self.piezo.resync();
        self.clock = StreamClock::start(
            Instant::now().as_micros(),
            piezo::CHUNK_FRAMES as u32,
            piezo::SAMPLE_PERIOD_US,
        );
        self.trigger.reset();
        self.recorder.arm(self.trigger.baseline());
        self.phase = Phase::Settling {
            quiet: 0,
            primed: false,
        };
        Ok(())
    }

    /// True once the inputs have been quiet long enough to arm.
    fn settled(&self) -> bool {
        matches!(self.phase, Phase::Settling { quiet, .. } if quiet >= SETTLE_QUIET_CHUNKS)
    }

    /// Start looking for the trigger. Call when [`Stream::settled`].
    fn arm(&mut self) {
        self.phase = Phase::Waiting;
    }

    /// The window of the knock just captured.
    fn window(&self) -> Option<sig::Window<'_>> {
        self.recorder.window()
    }

    /// Read the next buffer half and look through it.
    async fn next(&mut self) -> Result<Step, PiezoError> {
        let chunk = self.piezo.read_chunk().await?;
        let read_at = Instant::now();
        let late_us = self.clock.chunk_read(read_at.as_micros());
        let event = match self.phase {
            // As `Piezo::settle`: a buffer in which the trigger fires sets
            // the baseline anew and the count starts again; a quiet one
            // moves the baseline (`scan` does both).
            Phase::Settling { quiet, primed } => {
                if !primed || self.trigger.scan(chunk).is_some() {
                    let mut stats = IdleStats::new();
                    stats.push_interleaved(chunk);
                    self.trigger.set_baseline(stats.means());
                    self.phase = Phase::Settling {
                        quiet: 0,
                        primed: true,
                    };
                } else {
                    self.phase = Phase::Settling {
                        quiet: quiet.saturating_add(1),
                        primed,
                    };
                }
                self.recorder.extend_waiting(chunk);
                Event::Idle
            }
            Phase::Waiting => match self.trigger.scan(chunk) {
                None => {
                    self.recorder.extend_waiting(chunk);
                    Event::Idle
                }
                Some((at, first)) => {
                    self.recorder.extend_waiting(&chunk[..at * CHANNELS]);
                    // From the firing frame on, frame by frame as t10 does:
                    // the recorder takes the trigger once it has its
                    // history (it has, see the assertion on
                    // `SETTLE_QUIET_CHUNKS`), then the rest of the window.
                    let mut hit = None;
                    for (index, frame) in sig::frames(chunk).enumerate().skip(at) {
                        let fired = if self.recorder.triggered() {
                            None
                        } else if index == at {
                            Some(first)
                        } else {
                            self.trigger.push(frame)
                        };
                        let done = self.recorder.push_lagged(frame, fired.map(|f| f.lag));
                        if hit.is_none()
                            && self.recorder.triggered()
                            && let Some(fired) = fired
                        {
                            hit = Some((index, fired));
                        }
                        if done {
                            break;
                        }
                    }
                    match hit {
                        Some((index, fired)) => {
                            self.phase = Phase::Capturing;
                            let frame = index as i64 - fired.lag as i64;
                            Event::Triggered {
                                channel: fired.channel as u8,
                                t_us: self
                                    .clock
                                    .frame_time_us(frame)
                                    .unwrap_or(read_at.as_micros()),
                                complete: self.recorder.is_done(),
                            }
                        }
                        None => Event::Idle,
                    }
                }
            },
            Phase::Capturing => {
                if self.recorder.extend_waiting(chunk) {
                    Event::Complete
                } else {
                    Event::Idle
                }
            }
        };
        Ok(Step {
            read_at,
            late_us,
            proc_us: read_at.elapsed().as_micros(),
            event,
        })
    }
}

/// What is kept per accelerometer.
struct Imu {
    /// The frames of the last readout, oldest first; the newest has the
    /// time of the ring's stamp.
    ring: SampleRing<HISTORY>,
    /// Out of the readout (not answering, or not usable) since when.
    outage: OutageTracker,
    /// Earliest time of the next probe (while the sensor is out) or of the
    /// next re-initialisation (while it delivers nothing).
    next_probe: Instant,
    /// Readouts in a row that failed.
    fail_rounds: u8,
    /// The sensor's FIFO is in header mode: it can be read out.
    header: bool,
    /// The last readout found the FIFO empty: the sensor answers and
    /// delivers nothing.
    silent: bool,
    /// The readouts whose data could not be used, and when the sensor is to
    /// be set up again for them.
    repair: RepairTracker,
    /// The sample period, measured.
    rate: RateEstimate,
    /// A period measurement is under way: the FIFO was emptied, or read to
    /// its end, at this time and has not been read since.
    gauge: Option<Instant>,
}

impl Imu {
    const fn new() -> Self {
        Self {
            ring: SampleRing::new(),
            outage: OutageTracker::new(),
            next_probe: Instant::MIN,
            fail_rounds: 0,
            header: false,
            silent: false,
            repair: RepairTracker::new(REPAIR_AFTER, REINIT_RETRY.as_micros()),
            rate: RateEstimate::new(),
            gauge: None,
        }
    }

    /// The sensor leaves the readout at `now`; the next probe is due after
    /// `wait`. Returns true if this starts a new outage.
    fn take_out(&mut self, now: Instant, wait: Duration) -> bool {
        self.next_probe = now + wait;
        self.header = false;
        self.silent = false;
        self.gauge = None;
        self.outage.fail(now.as_micros())
    }
}

/// Add what one readout found to the counters of the status line.
fn tally(fifos: &mut Fifos, scan: &Scan<'_>) {
    fifos.resyncs = fifos.resyncs.saturating_add(u32::from(scan.resyncs));
    fifos.skips = fifos.skips.saturating_add(u32::from(scan.skip_frames > 0));
    fifos.overreads = fifos
        .overreads
        .saturating_add(u32::from(scan.end == fifo_header::End::Overread));
}

/// Everything but the piezo stream and the bus.
struct Collector<W: Write> {
    array: ImuArray,
    imus: [Imu; SENSORS],
    /// One FIFO readout, as bytes.
    fifo: [u8; bmi160::FIFO_CAPACITY],
    link: Link<W>,
    watchdog: IndependentWatchdog<'static, peripherals::IWDG>,
    led: Output<'static>,
    /// Armed: a knock now is recorded.
    armed: bool,
    /// Since when (armed), or since when not (not armed).
    since: Instant,
    /// Knocks sent.
    knocks: u32,
    i2c_errors: u32,
    bus_recoveries: u32,
    reinits: u32,
    pauses: u32,
    acq: Acquisition,
    fifos: Fifos,
    timing: Timing,
    /// For the next `E` line: piezo samples were lost while armed.
    adc_lost: bool,
    /// For the next `E` line: a readout could not be placed in time.
    fifo_broken: bool,
    /// Lines about unreadable bytes logged for this knock (`JUNK_LINES`).
    junk_lines: u8,
    /// No arming before this: the refractory time after a trigger.
    hold_off: Instant,
    /// No arming before this: the FIFOs must hold a pre-trigger history.
    history_from: Instant,
    next_banner: Instant,
    reported_link_failures: u32,
}

impl<W: Write> Collector<W> {
    /// Leave the armed state.
    fn disarm(&mut self) {
        if self.armed {
            self.armed = false;
            self.since = Instant::now();
        }
        self.led.set_low();
    }

    /// Leave the armed state for something other than a knock, and say so.
    async fn pause(&mut self, reason: &str) {
        if !self.armed {
            return;
        }
        self.disarm();
        self.pauses = self.pauses.saturating_add(1);
        self.link.line(format_args!("# paused {reason}")).await;
        note!("paused: {}", reason);
    }

    /// Send one row; 1 if it was sent, 0 if not.
    async fn row(&mut self, line: fmt::Arguments<'_>) -> u32 {
        let before = self.link.failed;
        self.link.line(line).await;
        u32::from(self.link.failed == before)
    }

    /// The ADC has stopped delivering: say so and let the watchdog reset
    /// the board.
    async fn adc_dead(&mut self, error: PiezoError) -> ! {
        self.disarm();
        defmt::error!(
            "piezo acquisition stopped ({}); waiting for the watchdog reset",
            error
        );
        self.link
            .line(format_args!(
                "# error piezo acquisition stopped ({error:?}); the watchdog resets the board"
            ))
            .await;
        loop {
            Timer::after(Duration::from_secs(1)).await;
        }
    }

    /// True if sensor `k` is read out after a knock.
    fn readable(&self, k: usize) -> bool {
        self.array.is_ready(k) && self.imus[k].header
    }

    /// A transfer to sensor `k` failed. A timeout takes the sensor out at
    /// once (the bus hung on it); other errors do after `FAIL_ROUNDS` in a
    /// row. Returns true if the bus must be recovered.
    fn sensor_fault(&mut self, k: usize, fault: Fault) -> bool {
        let now = Instant::now();
        let imu = &mut self.imus[k];
        imu.fail_rounds = imu.fail_rounds.saturating_add(1);
        imu.ring = SampleRing::new();
        imu.gauge = None;
        self.i2c_errors = self.i2c_errors.saturating_add(1);
        if fault.is_timeout() || imu.fail_rounds >= FAIL_ROUNDS {
            self.array.set_ready(k, false);
            if imu.take_out(now, PROBE_INTERVAL) {
                defmt::warn!(
                    "I{=usize} ({=str}) stopped answering ({}); the others keep running",
                    k,
                    imu::place(&self.array, k),
                    defmt::Debug2Format(&fault)
                );
            }
        }
        fault.is_timeout()
    }

    /// Set sensor `k` up again (about 42 ms). Returns true if the bus must
    /// be recovered.
    async fn reinit(&mut self, i2c: &mut Bus<'_>, k: usize) -> bool {
        self.watchdog.pet();
        match self.array.init_sensor(i2c, k).await {
            Ok(()) => {
                let back = Instant::now();
                let imu = &mut self.imus[k];
                let out_us = imu.outage.recover(back.as_micros());
                imu.ring = SampleRing::new();
                imu.fail_rounds = 0;
                imu.silent = false;
                // `init_sensor` leaves the FIFO headerless.
                imu.header = false;
                imu.gauge = None;
                // If it comes back and delivers nothing, not at once again.
                imu.next_probe = back + REINIT_RETRY;
                imu.repair.set_up(back.as_micros());
                self.reinits = self.reinits.saturating_add(1);
                // The chip starts up again: no knock from those samples.
                self.history_from = self.history_from.max(back + SETTLE + HISTORY_MIN);
                match out_us {
                    Some(out_us) => note!(
                        "I{} ({}) answers again and is back in service after {} s",
                        k,
                        imu::place(&self.array, k),
                        Secs(out_us)
                    ),
                    None => note!("I{}: back in service", k),
                }
                false
            }
            Err(fault) => {
                let now = Instant::now();
                self.array.set_ready(k, false);
                self.imus[k].take_out(now, retry_after(fault));
                defmt::warn!(
                    "I{=usize}: not re-initialised ({}); out of the readout, next attempt in {=u64} ms",
                    k,
                    defmt::Debug2Format(&fault),
                    retry_after(fault).as_millis()
                );
                fault.is_timeout()
            }
        }
    }

    /// The bus work that is due, all of it, done while the firmware is not
    /// armed and before the piezo stream is restarted: probe the sensors
    /// that are out, set up again those that came back, delivered nothing at
    /// the last readout or delivered data that could not be used, and put
    /// every sensor's FIFO into header mode. Returns true if the bus must be recovered.
    async fn service(&mut self, i2c: &mut Bus<'_>) -> bool {
        for k in 0..SENSORS {
            let now = Instant::now();
            let waited = now >= self.imus[k].next_probe;
            if self.imus[k].outage.is_down() {
                if !waited {
                    continue;
                }
                // A sensor that is out: does it answer again?
                self.watchdog.pet();
                self.imus[k].next_probe = now + PROBE_INTERVAL;
                match self.array.probe(i2c, k).await {
                    Ok(()) => {
                        if self.reinit(i2c, k).await {
                            return true;
                        }
                    }
                    // Still unplugged: stay quiet.
                    Err(fault) => {
                        if fault.is_timeout() {
                            self.imus[k].next_probe = now + PROBE_BACKOFF;
                            return true;
                        }
                    }
                }
            } else if self.array.is_ready(k) && self.imus[k].repair.due(now.as_micros()) {
                // A sensor that answers and whose data are not frames. The
                // registers first, for the diagnosis; then it is set up as
                // at the start.
                self.watchdog.pet();
                note!(
                    "I{} ({}): FIFO data not usable ({} readouts in a row), re-initialising; in the DIAG line FIFO_CONFIG_1 should be 0x50 (header mode)",
                    k,
                    imu::place(&self.array, k),
                    self.imus[k].repair.in_a_row()
                );
                let hung = match self.array.log_diagnostics(i2c, k).await {
                    Ok(()) => self.reinit(i2c, k).await,
                    Err(fault) => self.sensor_fault(k, fault),
                };
                if hung {
                    return true;
                }
            } else if waited && self.array.is_ready(k) && self.imus[k].silent {
                // A sensor that answers and delivers nothing: it has
                // usually reset itself after a supply dip. What the chip
                // says before it is reset:
                self.watchdog.pet();
                self.imus[k].silent = false;
                note!(
                    "I{} ({}): no frames at the last readout, re-initialising",
                    k,
                    imu::place(&self.array, k)
                );
                let hung = match self.array.log_diagnostics(i2c, k).await {
                    Ok(()) => self.reinit(i2c, k).await,
                    Err(fault) => self.sensor_fault(k, fault),
                };
                if hung {
                    return true;
                }
            }
        }
        // After the re-initialisations, so that the FIFOs are emptied
        // within a few milliseconds of each other (the period measurement
        // of `rearm` waits for the last of them).
        for k in 0..SENSORS {
            if !self.array.is_ready(k) || self.imus[k].header {
                continue;
            }
            if PROVOKE == Some(k) && self.reinits == 0 {
                // Test build: the FIFO stays headerless, as `init_sensor`
                // left it, and is read as if it were not.
                defmt::warn!("TEST BUILD: I{=usize} is left with a headerless FIFO", k);
                self.imus[k].header = true;
                continue;
            }
            self.watchdog.pet();
            match self.array.set_header_mode(i2c, k).await {
                Ok(emptied) => {
                    let imu = &mut self.imus[k];
                    imu.header = true;
                    imu.ring = SampleRing::new();
                    imu.gauge = Some(emptied);
                    self.history_from = self.history_from.max(emptied + HISTORY_MIN);
                }
                Err(fault) => {
                    note!("I{}: header mode not set: {:?}", k, fault);
                    if self.sensor_fault(k, fault) {
                        return true;
                    }
                }
            }
        }
        false
    }

    /// Finish the period measurements that are due: read the FIFO level of
    /// each sensor whose FIFO was read to its end `RATE_SPAN` ago. Returns
    /// true if the bus must be recovered.
    async fn rate_probes(&mut self, i2c: &mut Bus<'_>) -> bool {
        for k in 0..SENSORS {
            let Some(mark) = self.imus[k].gauge else {
                continue;
            };
            if Instant::now() < mark + RATE_SPAN {
                continue;
            }
            self.imus[k].gauge = None;
            if !self.readable(k) {
                continue;
            }
            match self.array.fifo_level(i2c, k).await {
                Ok((level_bytes, at)) => {
                    let frames = u32::from(level_bytes) / fifo_header::FRAME_LEN as u32;
                    let span_us = at.duration_since(mark).as_micros();
                    // A FIFO that is full has stopped counting.
                    let counted = level_bytes < fifo_header::FULL_LEVEL_BYTES;
                    if !(counted && self.imus[k].rate.add(frames, span_us)) {
                        self.acq.rate_rejected = self.acq.rate_rejected.saturating_add(1);
                        defmt::warn!(
                            "I{=usize}: period measurement not used: {=u32} frames in {=u64} us",
                            k,
                            frames,
                            span_us
                        );
                    }
                }
                Err(fault) => {
                    if self.sensor_fault(k, fault) {
                        return true;
                    }
                }
            }
        }
        false
    }

    /// Get ready to arm: do the bus work that is due, then restart the
    /// piezo stream. From the restart on the bus is silent until the next
    /// knock has been captured. Returns true if the bus must be recovered.
    async fn rearm(&mut self, stream: &mut Stream, i2c: &mut Bus<'_>) -> bool {
        self.disarm();
        self.watchdog.pet();
        if self.service(i2c).await {
            return true;
        }
        // A sensor whose period has not been measured yet gets the time
        // for it (once after start-up and after a sensor was set up; a
        // knock's own measurements are long finished here).
        let wait_until = (0..SENSORS)
            .filter(|&k| !self.imus[k].rate.is_measured())
            .filter_map(|k| self.imus[k].gauge)
            .map(|mark| mark + RATE_SPAN)
            .max();
        if let Some(due) = wait_until {
            self.watchdog.pet();
            Timer::at(due).await;
        }
        if self.rate_probes(i2c).await {
            return true;
        }
        for imu in &mut self.imus {
            imu.gauge = None;
        }
        self.watchdog.pet();
        match stream.restart().await {
            Ok(()) => false,
            Err(e) => self.adc_dead(e).await,
        }
    }

    /// One read of sensor `k`'s FIFO into its history. `first` is the read
    /// that meets the FIFO as the knock left it (overflowed); every later
    /// one must be frames that go on where the one before ended.
    /// Returns the frames added, `None` if the data could not be used, or
    /// the fault.
    async fn read_fifo(
        &mut self,
        i2c: &mut Bus<'_>,
        k: usize,
        first: bool,
    ) -> Result<Option<u16>, Fault> {
        let read = self.array.read_fifo_raw(i2c, k, &mut self.fifo).await?;
        let scan = fifo_header::scan(&self.fifo[..read.len]);
        tally(&mut self.fifos, &scan);
        let imu = &mut self.imus[k];
        let usable = if first {
            scan.continues()
        } else {
            scan.follows_on()
        };
        if !first && scan.skip_frames > 0 {
            // The FIFO overflowed once more as the read before began (see
            // `Scan::follows_on`). Not a fault; the first run should show
            // how often it happens.
            note!(
                "I{}: skip frame ({} frames) in a read after the first",
                k,
                scan.skipped
            );
        }
        if (scan.unreadable.is_some() || !usable) && self.junk_lines < JUNK_LINES {
            // For the diagnosis, also when the frames were found again. A
            // few short lines per knock at most; the piezo window is
            // complete by now, and the FIFO has room while they are logged.
            self.junk_lines += 1;
            let at = scan.unreadable.unwrap_or(0);
            defmt::warn!(
                "I{=usize}: {=str} read, {=usize} bytes: not as expected from byte {=usize} on: {=[u8]:#04x}",
                k,
                if first { "first" } else { "second (or later)" },
                read.len,
                at,
                &self.fifo[at..read.len.min(at + JUNK_BYTES)]
            );
        }
        if !usable {
            // What was read cannot be placed in time, and neither can what
            // follows it.
            self.fifos.broken = self.fifos.broken.saturating_add(1);
            self.fifo_broken = true;
            imu.ring = SampleRing::new();
            imu.gauge = None;
            defmt::warn!(
                "I{=usize}: FIFO readout not usable ({} after {=usize} frames, {=u16} resyncs)",
                k,
                scan.end,
                scan.len(),
                scan.resyncs
            );
            return Ok(None);
        }
        if first {
            imu.ring = SampleRing::new();
        }
        for sample in scan.frames() {
            imu.ring.push(sample);
        }
        if !scan.is_empty() {
            // The newest frame is at most one period older than this.
            imu.ring.stamp(read.at.as_micros());
            // Read to its end, on a frame boundary: the frames in the FIFO
            // from now on are those that arrive from now on.
            imu.gauge = (!first && scan.end == fifo_header::End::Whole).then_some(read.at);
        }
        Ok(Some(scan.len() as u16))
    }

    /// Read sensor `k` out after a knock: the FIFO as it is (full, and
    /// overflowing while it is read), then at once what arrived meanwhile.
    /// The second read is an ordinary one, and its time stamp is the one
    /// that places the frames. Returns true if the bus must be recovered.
    async fn read_sensor(&mut self, i2c: &mut Bus<'_>, k: usize) -> bool {
        let mut usable = true;
        for first in [true, false] {
            match self.read_fifo(i2c, k, first).await {
                Ok(frames) => {
                    usable &= frames.is_some();
                    let count = if first {
                        &mut self.fifos.frames[k]
                    } else {
                        &mut self.fifos.tail[k]
                    };
                    *count = frames.unwrap_or(0);
                }
                Err(fault) => return self.sensor_fault(k, fault),
            }
        }
        let imu = &mut self.imus[k];
        imu.fail_rounds = 0;
        // Answers, and no frame in either read: no data.
        imu.silent = usable && self.fifos.frames[k] == 0 && self.fifos.tail[k] == 0;
        // An empty FIFO says nothing about the data (`silent` handles it).
        if !imu.silent
            && let Some(unusable) = imu.repair.readout(usable)
        {
            note!(
                "I{}: FIFO data usable again after {} unusable readouts",
                k,
                unusable
            );
        }
        false
    }

    /// The settings line and the four status lines.
    async fn periodic(&mut self, stream: &Stream, now: Instant) {
        self.next_banner = now + BANNER_EVERY;
        self.link.line(format_args!("{}", BANNER)).await;
        let status = Status {
            in_readout: core::array::from_fn(|k| self.readable(k)),
            state: if self.armed {
                State::Armed
            } else {
                State::Settling
            },
            knocks: self.knocks,
            i2c_errors: self.i2c_errors,
            bus_recoveries: self.bus_recoveries,
            reinits: self.reinits,
            pauses: self.pauses,
            tx_failed: self.link.failed,
        };
        self.link.line(format_args!("{}", status)).await;
        self.acq.period_ns = core::array::from_fn(|k| self.imus[k].rate.period_ns());
        self.link.line(format_args!("{}", self.acq)).await;
        self.fifos.unusable = core::array::from_fn(|k| self.imus[k].repair.is_unusable());
        self.link.line(format_args!("{}", self.fifos)).await;
        self.link.line(format_args!("{}", self.timing)).await;
        self.timing.restart();
        if !self.armed && !stream.settled() && now.duration_since(self.since) > NOT_QUIET_NOTE {
            self.link
                .line(format_args!(
                    "# waiting: the piezo inputs are not quiet (trigger {} counts for {} samples); on a charger? collect on battery",
                    PIEZO_TRIGGER_COUNTS,
                    sig::TRIGGER_RUN
                ))
                .await;
            defmt::warn!("not armed: the piezo inputs are not quiet");
        }
        if self.link.failed != self.reported_link_failures {
            self.reported_link_failures = self.link.failed;
            defmt::error!(
                "{=u32} lines could not be sent on the virtual COM port so far",
                self.link.failed
            );
        }
    }

    /// Read out the accelerometers for the knock triggered at `t_us` on
    /// piezo channel `channel` and send the knock. `window` is its piezo
    /// window, if there is one. Returns true if the bus must be recovered.
    async fn knock(
        &mut self,
        i2c: &mut Bus<'_>,
        window: Option<sig::Window<'_>>,
        channel: u8,
        t_us: u64,
    ) -> bool {
        self.disarm();
        let trigger = Instant::from_micros(t_us);
        self.hold_off = trigger + REFRACTORY;

        // 1. Wait for the post-trigger samples, then read every FIFO.
        self.watchdog.pet();
        Timer::at(trigger + IMU_POST_WAIT).await;
        let started = Instant::now();
        self.fifos.frames = [0; SENSORS];
        self.fifos.tail = [0; SENSORS];
        self.junk_lines = 0;
        let mut hung = false;
        for k in 0..SENSORS {
            self.watchdog.pet();
            if self.readable(k) && self.read_sensor(i2c, k).await {
                hung = true;
                break;
            }
        }
        // A window whose last samples had not arrived yet (a sensor that
        // runs slower than `IMU_POST_WAIT` allows for): read that sensor
        // again, a few times.
        let mut samples = [Accel::new(0, 0, 0); IMU_WINDOW];
        let give_up = Instant::now() + TOP_UP_LIMIT;
        while !hung {
            let waiting: [bool; SENSORS] = core::array::from_fn(|k| {
                let imu = &self.imus[k];
                self.readable(k)
                    && imu.fail_rounds == 0
                    && collect::imu_window(&imu.ring, t_us, PRE, imu.rate.period_ns(), &mut samples)
                        == Err(WindowError::NotYet)
            });
            if !waiting.contains(&true) || Instant::now() >= give_up {
                break;
            }
            Timer::after(COLLECT_RETRY).await;
            self.watchdog.pet();
            for k in (0..SENSORS).filter(|&k| waiting[k]) {
                self.acq.top_ups = self.acq.top_ups.saturating_add(1);
                match self.read_fifo(i2c, k, false).await {
                    Ok(Some(_)) => {}
                    Ok(None) => {
                        // `None`: an unusable readout ends no episode.
                        let _ = self.imus[k].repair.readout(false);
                    }
                    Err(fault) => {
                        if self.sensor_fault(k, fault) {
                            hung = true;
                            break;
                        }
                    }
                }
            }
        }
        let readout_us = started.elapsed().as_micros();
        self.timing.readout.record(readout_us);

        // 2. The lines.
        self.knocks = self.knocks.saturating_add(1);
        let n = self.knocks;
        let src = Source::Piezo(channel);
        let failed_before = self.link.failed;
        let mut flags = Flags::OK;
        flags.insert_if(core::mem::take(&mut self.adc_lost), Flags::ADC_LOST);
        self.link
            .line(format_args!(
                "{}",
                Knock {
                    n,
                    src,
                    t_ms: t_us / 1000
                }
            ))
            .await;

        let mut imu_rows = 0u32;
        for k in 0..SENSORS {
            if !self.readable(k) {
                flags.insert(Flags::IMU_MISSING);
                continue;
            }
            let imu = &self.imus[k];
            match collect::imu_window(&imu.ring, t_us, PRE, imu.rate.period_ns(), &mut samples) {
                Ok(cut) => {
                    flags.insert_if(zone::saturated(&samples), Flags::IMU_CLIP);
                    for (i, sample) in samples.iter().enumerate() {
                        let row = ImuRow::new(k as u8, &cut, i, *sample);
                        imu_rows += self.row(format_args!("{}", row)).await;
                    }
                }
                Err(e) => {
                    flags.insert(Flags::IMU_SHORT);
                    self.acq.imu_short = self.acq.imu_short.saturating_add(1);
                    defmt::warn!("knock {=u32}: I{=usize}: window not available: {}", n, k, e);
                }
            }
            self.watchdog.pet();
        }

        let mut piezo_rows = 0u32;
        match window {
            Some(window) => {
                for (i, frame) in window.frames().enumerate() {
                    let row = PiezoRow::new(i, window.pre(), frame);
                    flags.insert_if(row.at_rail(), Flags::PIEZO_CLIP);
                    piezo_rows += self.row(format_args!("{}", row)).await;
                    if i % PIEZO_ROWS_PER_PET == PIEZO_ROWS_PER_PET - 1 {
                        self.watchdog.pet();
                        // The period measurements fall due while these rows
                        // go out (one short transfer per sensor).
                        if !hung {
                            hung = self.rate_probes(i2c).await;
                        }
                    }
                }
            }
            None => flags.insert(Flags::NO_PIEZO),
        }

        // A readout that could not be placed, since the previous knock.
        flags.insert_if(core::mem::take(&mut self.fifo_broken), Flags::FIFO_OVERFLOW);
        flags.insert_if(self.link.failed != failed_before, Flags::TX_ERROR);
        let end = End {
            n,
            imu_rows,
            piezo_rows,
            flags,
        };
        self.link.line(format_args!("{}", end)).await;
        self.watchdog.pet();
        note!(
            "knock {}: triggered by {} at {} ms; accelerometers read in {} ms; {}",
            n,
            src,
            t_us / 1000,
            readout_us / 1000,
            end
        );
        hung
    }

    /// Run on one bus until a transfer times out.
    async fn run(&mut self, stream: &mut Stream, i2c: &mut Bus<'_>) {
        if self.rearm(stream, i2c).await {
            return;
        }
        // The knock whose piezo window is still being recorded: the
        // channel that fired and the MCU time of the trigger in µs.
        let mut pending: Option<(u8, u64)> = None;
        // The previous read of the stream, while it is continuous.
        let mut last_read: Option<Instant> = None;
        // Stream restarts in a row that landed in the wrong place.
        let mut misaligned = 0u8;
        // From here to the end of the loop body the bus is used in two
        // places only, both while the firmware is not armed: `knock` (after
        // the piezo window is complete) and `rearm` (before the stream is
        // restarted).
        loop {
            let step = match stream.next().await {
                Ok(step) => step,
                Err(PiezoError::Overrun) => {
                    self.acq.adc_overruns = self.acq.adc_overruns.saturating_add(1);
                    if self.armed || pending.is_some() {
                        self.acq.adc_lost = self.acq.adc_lost.saturating_add(1);
                        self.adc_lost = true;
                        defmt::warn!("piezo samples lost while armed (the reader fell behind)");
                    }
                    // A knock under way goes out without its piezo window
                    // (which is broken); the accelerometers are not affected.
                    let hung = match pending.take() {
                        Some((channel, t_us)) => self.knock(i2c, None, channel, t_us).await,
                        None => {
                            self.pause("adc_lost").await;
                            false
                        }
                    };
                    if hung || self.rearm(stream, i2c).await {
                        return;
                    }
                    last_read = None;
                    continue;
                }
                Err(e) => self.adc_dead(e).await,
            };
            self.watchdog.pet();
            let now = step.read_at;
            self.timing.late.record(step.late_us);
            self.timing.proc.record(step.proc_us);
            match last_read {
                Some(previous) => self
                    .timing
                    .unread
                    .record(now.duration_since(previous).as_micros()),
                // The first read after a restart shows where it landed.
                None => {
                    self.timing.align_us = u32::try_from(step.late_us).unwrap_or(u32::MAX);
                    let limit = stream.aimed_late() + ALIGN_TOLERANCE;
                    if step.late_us > limit.as_micros() && misaligned < ALIGN_RETRIES {
                        misaligned += 1;
                        defmt::warn!(
                            "piezo stream restart landed {=u64} us late; again",
                            step.late_us
                        );
                        if self.rearm(stream, i2c).await {
                            return;
                        }
                        continue;
                    }
                    misaligned = 0;
                }
            }
            last_read = Some(now);

            // 1. The knock.
            let complete = match step.event {
                Event::Triggered {
                    channel,
                    t_us,
                    complete,
                } => {
                    self.disarm();
                    pending = Some((channel, t_us));
                    complete
                }
                Event::Complete => true,
                Event::Idle => false,
            };
            if let Some((channel, t_us)) = pending {
                // Nothing else while the piezo window is being recorded.
                if !complete {
                    continue;
                }
                pending = None;
                let hung = self.knock(i2c, stream.window(), channel, t_us).await;
                if hung || self.rearm(stream, i2c).await {
                    return;
                }
                last_read = None;
                continue;
            }

            // 2. Arm once the inputs are quiet, the FIFOs hold a history
            //    and the refractory time is over.
            if !self.armed && stream.settled() && now >= self.history_from && now >= self.hold_off {
                stream.arm();
                self.armed = true;
                self.since = now;
                self.led.set_high();
                self.link.line(format_args!("{}", Ready)).await;
            }

            // 3. The periodic lines, unless the piezo stream is behind;
            //    they are sent all the same once they are long overdue.
            let behind = step.late_us > (stream.aimed_late() + LATE_SLACK).as_micros();
            if now >= self.next_banner && (!behind || now >= self.next_banner + BANNER_OVERDUE) {
                self.periodic(stream, now).await;
            }
        }
    }
}

#[embassy_executor::main]
async fn main(_spawner: Spawner) {
    let Board {
        i2c1: mut port,
        vcp,
        led2,
        iwdg,
        piezo: resources,
        ..
    } = Board::init();
    let watchdog_reset = imu::take_watchdog_reset_flag();
    let (tx, _rx) = vcp.split();
    let mut link = Link::new(tx);

    defmt::info!("=== knock_collect {=str} ===", VERSION);
    note!(
        "I2C1 at {} Hz, silent while armed; piezo trigger {} counts, window -{}..+{} frames; accelerometer window -{}..+{} samples, read from the FIFOs after the knock; refractory {} ms, watchdog {} ms",
        board::I2C1_HZ,
        PIEZO_TRIGGER_COUNTS,
        PIEZO_PRE,
        PIEZO_POST - 1,
        PRE,
        POST - 1,
        REFRACTORY.as_millis(),
        WATCHDOG_TIMEOUT.as_millis()
    );
    if let Some(k) = PROVOKE {
        defmt::warn!(
            "TEST BUILD: a FIFO fault is provoked on I{=usize}; do not record data with it",
            k
        );
    }
    // Before the sensors are set up (which takes about 0.4 s), so a host
    // program sees the settings right after a reset.
    link.line(format_args!("{}", BANNER)).await;
    if watchdog_reset {
        defmt::error!(
            "reset by watchdog: the previous run hung for more than {=u64} ms",
            WATCHDOG_TIMEOUT.as_millis()
        );
        link.line(format_args!(
            "# restarted by the watchdog: the previous run hung for more than {} ms",
            WATCHDOG_TIMEOUT.as_millis()
        ))
        .await;
    }

    let array = imu::bring_up(&mut port).await;

    // From here on the firmware must feed the watchdog.
    let mut watchdog = imu::start_watchdog(iwdg, WATCHDOG_TIMEOUT);

    // The piezo side. Without it there is nothing to collect: say so and
    // stay alive.
    let storage =
        cortex_m::singleton!(: [u16; PIEZO_WINDOW * CHANNELS] = [0; PIEZO_WINDOW * CHANNELS]);
    let recorder =
        storage.and_then(|storage| Recorder::new(&mut storage[..], PIEZO_PRE, PIEZO_POST, 1));
    let (piezo, recorder) = match (Piezo::new(resources), recorder) {
        (Ok(piezo), Some(recorder)) => (piezo, recorder),
        (piezo, _) => {
            let error = piezo.err();
            defmt::error!("piezo acquisition did not start: {}", error);
            loop {
                link.line(format_args!(
                    "# error piezo acquisition did not start ({error:?}); state=no_adc"
                ))
                .await;
                for _ in 0..50 {
                    watchdog.pet();
                    Timer::after(Duration::from_millis(100)).await;
                }
                link.line(format_args!("{}", BANNER)).await;
            }
        }
    };
    let mut stream = Stream::new(piezo, recorder);
    // Let the front end and the ADC settle after reset.
    Timer::after(FRONT_END_SETTLE).await;
    watchdog.pet();

    let started = Instant::now();
    let mut collector = Collector {
        array,
        imus: [const { Imu::new() }; SENSORS],
        fifo: [0; bmi160::FIFO_CAPACITY],
        link,
        watchdog,
        led: led2,
        armed: false,
        since: started,
        knocks: 0,
        i2c_errors: 0,
        bus_recoveries: 0,
        reinits: 0,
        pauses: 0,
        acq: Acquisition::new(),
        fifos: Fifos::default(),
        timing: Timing::default(),
        adc_lost: false,
        fifo_broken: false,
        junk_lines: 0,
        hold_off: started,
        history_from: started,
        // The settings line has just been sent; the status lines follow
        // with the first turn.
        next_banner: started,
        reported_link_failures: 0,
    };
    // Sensors missing at the start are out of the readout from the
    // beginning, so plugging one in later is handled like any recovery.
    for (k, imu) in collector.imus.iter_mut().enumerate() {
        if !collector.array.is_ready(k) {
            imu.outage.fail(started.as_micros());
        }
    }

    // How long a read of the piezo stream takes, for aiming its restarts.
    if let Err(e) = stream.calibrate().await {
        collector.adc_dead(e).await;
    }
    collector.watchdog.pet();
    collector.timing.copy_us = u32::try_from(stream.copy.as_micros()).unwrap_or(u32::MAX);
    note!(
        "one read of the piezo stream takes {} us; measuring the sensors' sample periods (0.3 s), then collecting: knock on the plate when LED2 is on",
        collector.timing.copy_us
    );

    loop {
        {
            let mut i2c = TimeoutI2c::new(port.bus());
            collector.run(&mut stream, &mut i2c).await;
        } // the bus is dropped here

        collector.bus_recoveries = collector.bus_recoveries.saturating_add(1);
        let state = port.recover().await;
        if collector.bus_recoveries <= RECOVERIES_LOGGED {
            note!(
                "bus hung; recovery {}: {:?}",
                collector.bus_recoveries,
                state
            );
        }
        collector.watchdog.pet();
    }
}
