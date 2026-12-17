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
//! **Not run on hardware.** Everything under "Timing budget" is arithmetic;
//! the `# status` lines report the numbers that decide whether it holds.
//!
//! # Output on the virtual COM port (921600 8N1)
//!
//! ```text
//! # knock_collect 0.2.0 thr_counts=60 thr_mg=300.0 imu_pre=4 imu_post=16 imu_hz=400 piezo_pre=100 piezo_post=1000 piezo_hz=100000
//! # status sensors=111111111 state=armed knocks=0 i2c_errors=0 bus_recoveries=0 reinits=0 pauses=0 tx_failed=0
//! # status acq adc_lost=0 adc_overruns=0 fifo_overflows=0 imu_short=0 visits_skipped=0 partial_reads=0 fifo_max=41
//! # status timing late_us=1612/3950 unread_us=10480/13100 proc_us=1110/1330 visit_us=6890/7420 align_us=1498 copy_us=1004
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
//! # How the two acquisitions share the processor
//!
//! The piezo trigger is the master and the accelerometer FIFOs are the
//! accelerometers' history.
//!
//! - The ADC free-runs into a DMA buffer of 20.48 ms, read in halves
//!   (10.24 ms, `Piezo::read_chunk`). While armed, each half is searched
//!   for the trigger (`Trigger::scan`) and copied into the window recorder,
//!   which so always holds the last 11 ms.
//! - I2C1 transfers block the processor. So after each half **one** sensor
//!   is visited: at most 48 frames of its FIFO are read into that sensor's
//!   history ring. Nine sensors take turns, each every 92 ms; a FIFO holds
//!   425 ms. A visit is put off when the piezo stream is behind, and a
//!   FIFO that holds more than one visit reads keeps the rest: the piezo
//!   stream never waits for the accelerometers.
//! - On a piezo trigger the visits stop until the piezo window is complete
//!   (10 ms after the trigger). From then on the ADC is not needed. 50 ms
//!   after the trigger all FIFOs are read out in full, and each sensor's
//!   window (−4…+15 samples around the trigger time) is cut out of its
//!   history. Then the lines are sent (about 0.4 s).
//! - Before `# ready`: FIFOs emptied, histories restarted, the piezo stream
//!   restarted, the inputs quiet for 50 ms (the baseline is taken again),
//!   and at least 300 ms since the trigger.
//!
//! An accelerometer over the threshold while armed, with no piezo trigger
//! up to 5 ms after that sample, also gives a knock (`K:<n>,I<k>,…`),
//! without piezo rows (`no_piezo`): by the time a visit sees it the piezo
//! samples are gone. It shows that the piezo trigger missed a knock.
//!
//! Between a knock's `K` and `E` lines nothing else is sent, and `# ready`
//! follows every knock once the firmware is armed again.
//!
//! # Timing budget
//!
//! Per 10.24 ms (one buffer half), while armed and quiet:
//!
//! | Step | Cost | From |
//! |---|---|---|
//! | Read: the HAL copies 4096 samples out of the DMA buffer | about 1.0 ms | 4096 × about 20 cycles (it takes a modulo per sample); an estimate. Measured at start-up: `copy_us` |
//! | `Trigger::scan`: trigger and baseline in one pass | about 1.0 ms | 1024 frames × 56 machine instructions (counted in the release build), taken as 80 cycles |
//! | Copy into the recorder | under 0.1 ms | one 8 kB copy |
//! | One sensor visit: 37 frames + addressing = 232 bytes | 5.2 ms nominal, about 6.4 ms real | 400 kHz; t04's rounds took 23 % longer than nominal |
//! | **Total** | **about 8.5 ms of 10.24 ms** | |
//!
//! So about 83 % of the processor while waiting for a knock, 62 % of it
//! blocked in I2C. The margin is 17 % on numbers that are estimates.
//!
//! What decides whether piezo samples are lost is how old the oldest
//! *unread* sample gets: the DMA buffer holds 20.48 ms. When a read
//! returns, that age is `late_us` (normally `ALIGN_LEAD` + the copy, about
//! 1.5 ms). A visit starts only if it is at most 2 ms more than that
//! (`VISIT_SLACK`), so 3.5 ms; then come the processing (1.1 ms) and the
//! visit, bounded at 48 frames (8.2 ms real): 12.8 ms at the next read,
//! against 20.48 ms. After such a longest visit the next read is 12.8 −
//! 10.24 = 2.6 ms late plus its copy, and the visit after it is put off.
//! In the terms of the status line: `late_us` stays far below 10 240,
//! `unread_us` below about 13 000.
//!
//! The one-sample spikes of the piezo inputs (about 1500 per second over
//! the four channels, a few of them over the threshold) cost
//! `Trigger::scan` two `push` calls each; that is under 1 % of the
//! processor.
//!
//! What is assumed and not measured, each visible in the first run:
//!
//! - the HAL's copy time, the processing time and the real duration of a
//!   visit: `copy_us`, `proc_us`, `visit_us`;
//! - that the stream restart lands where it is aimed (`align_us` about
//!   500 + `copy_us`): the HAL wakes the reader only at the DMA half and
//!   full interrupts, so a stream restarted just *after* one would always
//!   be read 10 ms late (the firmware restarts again if it sees that);
//! - that nothing else holds the processor: `late_us`, `unread_us`,
//!   `adc_overruns`, `visits_skipped`, `partial_reads`, `fifo_max`.
//!
//! If the budget does not hold, the piezo stream still comes first: visits
//! are skipped, the FIFOs fill (`fifo_max`), and a FIFO found full is
//! discarded (`fifo_overflows`, flag `fifo_overflow`; that sensor then has
//! no rows for a knock in the next 12 ms, flag `imu_short`).
//!
//! # Faults
//!
//! As `knock_live`, with one difference: anything that blocks longer than
//! the ADC buffer holds (a sensor re-initialisation, about 42 ms; a bus
//! recovery) *pauses* collection. The firmware sends `# paused <reason>`,
//! does the work, and arms again with `# ready`.
//!
//! - A transfer that times out: the bus is recovered and that sensor leaves
//!   the readout. A readout that fails otherwise is retried at the sensor's
//!   next turn; after `FAIL_ROUNDS` failures in a row it leaves the readout.
//! - A sensor outside the readout is probed every 500 ms and
//!   re-initialised when it answers.
//! - A sensor that answers but has delivered no frames for 1 s is
//!   re-initialised; its registers are logged first (`DIAG` line).
//! - Piezo samples lost (the reader fell behind): counted, flagged on the
//!   next `E` line, and the stream is restarted.
//! - The ADC stops delivering: `# error …`, and the watchdog resets the
//!   board.
//! - The independent watchdog (2 s) is fed after every buffer half, before
//!   a re-initialisation, after a bus recovery, and while a knock is read
//!   out and sent.

#![no_std]
#![no_main]

#[path = "../common.rs"]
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
use knock_bench::imu::{self, Drain, Fault, ImuArray, SENSORS, Secs};
use knock_bench::note;
use knock_bench::piezo::{self, Piezo, PiezoError};
use knock_bench::report::CSV_LINE_CAP;
use knock_drivers::collect::{
    self, Acquisition, Banner, End, Flags, ImuRow, Knock, PiezoRow, Ready, Source, State, Status,
    StreamClock, Timing,
};
use knock_drivers::knock::{self, SampleRing};
use knock_drivers::piezo::{self as sig, CHANNELS, IdleStats, Recorder, Trigger};
use knock_drivers::{Accel, bmi160, rate, zone};

use crate::common::{Link, RING, Sensor, retry_after};
use crate::config::{
    ALIGN_LEAD, ALIGN_RETRIES, ALIGN_TOLERANCE, BANNER_EVERY, BANNER_OVERDUE, COLLECT_RETRY,
    COLLECT_TIMEOUT, FAIL_ROUNDS, FRONT_END_SETTLE, HISTORY_MIN, IDLE_READ_MAX_FRAMES, IMU_GRACE,
    IMU_POST_WAIT, NOT_QUIET_NOTE, PIEZO_POST, PIEZO_PRE, PIEZO_TRIGGER_COUNTS, POST, PRE,
    PROBE_BACKOFF, PROBE_INTERVAL, RECOVERIES_LOGGED, REFRACTORY, SETTLE_QUIET_CHUNKS, TRIGGER_MG,
    VISIT_SLACK, WATCHDOG_TIMEOUT,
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
// A history ring still holds a window when it is cut: at the latest one
// collect timeout and 60 ms of reading after the trigger sample, and the
// window starts `PRE` samples before it.
const _: () = assert!(
    (COLLECT_TIMEOUT.as_micros() + 60_000) / knock::SAMPLE_PERIOD_US + (PRE as u64) < RING as u64
);
// The post-trigger wait covers the window.
const _: () = assert!(IMU_POST_WAIT.as_micros() > POST as u64 * knock::SAMPLE_PERIOD_US);

/// Nominal bus time of the longest sensor visit while armed: the mux write
/// (2 bytes), FIFO_LENGTH (5) and the burst (3 + 6 per frame).
const VISIT_NOMINAL: Duration =
    bus::transfer_time(IDLE_READ_MAX_FRAMES as u32 * 6 + 10, board::I2C1_HZ);
/// Time allowed for reading and looking through one buffer half (the
/// HAL's copy, the trigger, the recorder): 2.5 times the estimate.
const PROC_ALLOWED: Duration = Duration::from_millis(4);
// The DMA buffer (two halves) never holds more unread data than it has
// room for. When a visit starts, the oldest unread sample is at most
// `ALIGN_LEAD` + the read and processing time + `VISIT_SLACK` old; that and
// a visit 25 % slower than nominal stay within three quarters of the
// buffer. (At 100 kHz the bus is too slow for this program, as for
// `knock_live`; it still builds.)
const _: () = assert!(
    board::I2C1_HZ < 400_000
        || ALIGN_LEAD.as_micros()
            + VISIT_SLACK.as_micros()
            + PROC_ALLOWED.as_micros()
            + VISIT_NOMINAL.as_micros() * 5 / 4
            <= 2 * CHUNK.as_micros() * 3 / 4
);

/// Time allowed between two `watchdog.pet()` calls for the lines on the
/// virtual COM port: at most `PIEZO_ROWS_PER_PET` piezo rows, the 20
/// accelerometer rows of one sensor, or the periodic lines; under 1900
/// bytes, 20 ms at 921600 baud.
const LINES_BUDGET: Duration = Duration::from_millis(20);

/// Upper bound of the time between two `watchdog.pet()` calls, as in
/// `knock_live` (and `t13_recovery`, whose `WORST_ROUND` has the
/// derivation). With T = `board::I2C1_TIMEOUT`:
///
/// ```text
///   9 x T/2    reading nine full FIFOs after a knock, none hangs
/// + 20 ms      lines
/// + 50 ms      probe and re-initialisation of one sensor, or the wait
///              for the post-trigger samples
/// + 2 x T      the last transfer hangs
/// = 6.5 T + 70 ms = 720 ms at 400 kHz, 1695 ms at 100 kHz
/// ```
const WORST_GAP: Duration = Duration::from_micros(
    13 * board::I2C1_TIMEOUT.as_micros() / 2 + 50_000 + LINES_BUDGET.as_micros(),
);
// The IWDG runs from the LSI oscillator, which may be several percent fast.
const _: () = assert!(WORST_GAP.as_micros() * 100 <= WATCHDOG_TIMEOUT.as_micros() * 85);
const _: () = assert!(IMU_POST_WAIT.as_micros() <= 50_000);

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

/// What one FIFO readout added to a sensor's history.
enum Absorbed {
    /// The FIFO was full: its contents cannot be placed in time.
    Overflow,
    /// Frames were taken (or none were there, or the sensor is still
    /// starting up). `crossing` is the time of the first sample over the
    /// trigger threshold, in µs; `left` the frames still in the FIFO.
    Taken { crossing: Option<u64>, left: u16 },
}

/// Take one FIFO readout into the sensor's history ring.
fn absorb(sensor: &mut Sensor, drain: &Drain<'_>, threshold_lsb: f32) -> Absorbed {
    sensor.fail_rounds = 0;
    if drain.level_bytes >= rate::FULL_LEVEL_BYTES {
        return Absorbed::Overflow;
    }
    let read = drain.frames.len();
    let left = (drain.level_bytes / bmi160_frame_len()).saturating_sub(read as u16);
    // An answer with an empty FIFO is not data.
    if read == 0 {
        sensor.quiet_rounds = sensor.quiet_rounds.saturating_add(1);
        return Absorbed::Taken {
            crossing: None,
            left,
        };
    }
    sensor.quiet_rounds = 0;
    let at_us = drain.at.as_micros();
    sensor.silence.frames(at_us);
    // Start-up samples after a re-initialisation.
    if drain.at < sensor.settle_until {
        return Absorbed::Taken {
            crossing: None,
            left,
        };
    }
    let mut first = None;
    for sample in drain.frames.clone() {
        let seq = sensor.ring.push(sample);
        if sensor.baseline.track(sample, threshold_lsb) > threshold_lsb && first.is_none() {
            first = Some(seq);
        }
    }
    sensor
        .ring
        .stamp(collect::newest_read_us(at_us, drain.level_bytes, read));
    Absorbed::Taken {
        crossing: first.and_then(|seq| sensor.ring.time_of(seq)),
        left,
    }
}

/// Bytes per FIFO frame, as `u16`.
const fn bmi160_frame_len() -> u16 {
    knock_drivers::fifo::FRAME_LEN as u16
}

/// What a sensor visit while armed led to.
enum Visit {
    /// Nothing to act on.
    Done,
    /// A sample over the accelerometer threshold, at this MCU time in µs.
    Crossing(u64),
    /// A transfer timed out: the bus must be recovered.
    Hung,
}

/// What the fault handling did in one turn.
enum Upkeep {
    /// Nothing was due.
    Nothing,
    /// A short probe; the piezo stream goes on.
    Quick,
    /// A re-initialisation: the piezo stream must be restarted.
    Disturbed,
    /// A transfer timed out: the bus must be recovered.
    Hung,
}

/// Everything but the piezo stream and the bus.
struct Collector<W: Write> {
    array: ImuArray,
    sensors: [Sensor; SENSORS],
    link: Link<W>,
    watchdog: IndependentWatchdog<'static, peripherals::IWDG>,
    led: Output<'static>,
    /// Start of the run in µs (stands in for "last frames" of a sensor that
    /// has not delivered any).
    started_us: u64,
    /// Accelerometer trigger threshold in LSB.
    threshold_lsb: f32,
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
    timing: Timing,
    /// For the next `E` line: piezo samples were lost while armed.
    adc_lost: bool,
    /// For the next `E` line: a FIFO was found full.
    fifo_overflow: bool,
    /// No arming before this: the refractory time after a trigger.
    hold_off: Instant,
    /// No arming before this: the FIFOs must hold a pre-trigger history.
    history_from: Instant,
    next_banner: Instant,
    next_sensor: usize,
    probe_cursor: usize,
    reinit_cursor: usize,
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

    /// A transfer to sensor `k` failed. A timeout takes the sensor out at
    /// once (the bus hung on it); other errors do after `FAIL_ROUNDS` in a
    /// row. Returns true if the bus must be recovered.
    fn sensor_fault(&mut self, k: usize, fault: Fault) -> bool {
        let now = Instant::now();
        let sensor = &mut self.sensors[k];
        sensor.fail_rounds = sensor.fail_rounds.saturating_add(1);
        self.i2c_errors = self.i2c_errors.saturating_add(1);
        if fault.is_timeout() || sensor.fail_rounds >= FAIL_ROUNDS {
            self.array.set_ready(k, false);
            if sensor.take_out(now, PROBE_INTERVAL) {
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

    /// Sensor `k`'s FIFO was found full: discard it and start its history
    /// anew. Returns true if the bus must be recovered.
    async fn discard_fifo(&mut self, i2c: &mut Bus<'_>, k: usize) -> bool {
        self.acq.fifo_overflows = self.acq.fifo_overflows.saturating_add(1);
        self.fifo_overflow = true;
        self.sensors[k].ring = SampleRing::new();
        defmt::warn!("I{=usize}: FIFO full, contents discarded", k);
        match self.array.flush(i2c, k).await {
            Ok(()) => false,
            Err(fault) => self.sensor_fault(k, fault),
        }
    }

    /// Get ready to arm: empty the FIFOs, start the histories anew and
    /// restart the piezo stream. Returns true if the bus must be recovered.
    async fn rearm(&mut self, stream: &mut Stream, i2c: &mut Bus<'_>) -> bool {
        self.disarm();
        self.watchdog.pet();
        if let Err((k, fault)) = self.array.flush_all(i2c).await {
            note!("I{}: FIFO flush failed: {:?}", k, fault);
            if self.sensor_fault(k, fault) {
                return true;
            }
        }
        for sensor in &mut self.sensors {
            sensor.ring = SampleRing::new();
        }
        self.history_from = Instant::now() + HISTORY_MIN;
        match stream.restart().await {
            Ok(()) => false,
            Err(e) => self.adc_dead(e).await,
        }
    }

    /// One sensor's turn while armed or settling: read at most
    /// `IDLE_READ_MAX_FRAMES` frames into its history.
    async fn visit(&mut self, i2c: &mut Bus<'_>, k: usize) -> Visit {
        let absorbed = match self.array.drain_up_to(i2c, k, IDLE_READ_MAX_FRAMES).await {
            Ok(drain) => {
                let level = drain.level_bytes / bmi160_frame_len();
                self.acq.fifo_max = self.acq.fifo_max.max(level);
                absorb(&mut self.sensors[k], &drain, self.threshold_lsb)
            }
            Err(fault) => {
                return if self.sensor_fault(k, fault) {
                    Visit::Hung
                } else {
                    Visit::Done
                };
            }
        };
        match absorbed {
            Absorbed::Overflow => {
                if self.discard_fifo(i2c, k).await {
                    Visit::Hung
                } else {
                    Visit::Done
                }
            }
            Absorbed::Taken { crossing, left } => {
                if left > 0 {
                    self.acq.partial_reads = self.acq.partial_reads.saturating_add(1);
                }
                crossing.map_or(Visit::Done, Visit::Crossing)
            }
        }
    }

    /// Probe or re-initialise at most one sensor (as `knock_live` does
    /// between rounds).
    async fn upkeep(&mut self, i2c: &mut Bus<'_>, now: Instant) -> Upkeep {
        let down = (0..SENSORS)
            .map(|i| (self.probe_cursor + i) % SENSORS)
            .find(|&k| self.sensors[k].outage.is_down() && now >= self.sensors[k].next_probe);
        // In the readout, answering, and no frames for more than
        // `imu::SILENT_LIMIT`.
        let silent = (0..SENSORS)
            .map(|i| (self.reinit_cursor + i) % SENSORS)
            .find(|&k| self.array.is_ready(k) && self.sensors[k].silence.due(now, self.started_us));

        if let Some(k) = down {
            // A sensor that is out: does it answer again?
            self.probe_cursor = (k + 1) % SENSORS;
            self.sensors[k].next_probe = now + PROBE_INTERVAL;
            match self.array.probe(i2c, k).await {
                Ok(()) => {
                    // About 42 ms, far longer than the ADC buffer holds.
                    self.pause("sensor_init").await;
                    self.watchdog.pet();
                    match self.array.init_sensor(i2c, k).await {
                        Ok(()) => {
                            let back = Instant::now();
                            let sensor = &mut self.sensors[k];
                            let out_us = sensor.outage.recover(back.as_micros()).unwrap_or(0);
                            // `init_sensor` has just seen the FIFO fill.
                            sensor.silence.frames(back.as_micros());
                            sensor.restart(back);
                            self.reinits = self.reinits.saturating_add(1);
                            note!(
                                "I{} ({}) answers again and is back in service after {} s",
                                k,
                                imu::place(&self.array, k),
                                Secs(out_us)
                            );
                            Upkeep::Disturbed
                        }
                        Err(fault) => {
                            self.sensors[k].next_probe = now + retry_after(fault);
                            defmt::warn!(
                                "I{=usize} answers but re-initialisation failed ({}); next attempt in {=u64} ms",
                                k,
                                defmt::Debug2Format(&fault),
                                retry_after(fault).as_millis()
                            );
                            if fault.is_timeout() {
                                Upkeep::Hung
                            } else {
                                Upkeep::Disturbed
                            }
                        }
                    }
                }
                // Still unplugged: stay quiet.
                Err(fault) => {
                    if fault.is_timeout() {
                        self.sensors[k].next_probe = now + PROBE_BACKOFF;
                        self.pause("bus").await;
                        Upkeep::Hung
                    } else {
                        Upkeep::Quick
                    }
                }
            }
        } else if let Some(k) = silent {
            // A sensor that answers but delivers nothing: it has usually
            // reset itself after a supply dip.
            self.reinit_cursor = (k + 1) % SENSORS;
            self.sensors[k].silence.schedule(now, self.started_us);
            let (silent_us, _) = self.sensors[k].silence.attempt(now.as_micros());
            self.pause("sensor_init").await;
            // What the chip says before it is reset.
            let result = match self.array.log_diagnostics(i2c, k).await {
                Ok(()) => {
                    note!(
                        "I{} ({}): silent {} s, re-initialising",
                        k,
                        imu::place(&self.array, k),
                        Secs(silent_us)
                    );
                    self.watchdog.pet();
                    self.array.init_sensor(i2c, k).await
                }
                Err(fault) => Err(fault),
            };
            match result {
                Ok(()) => {
                    let back = Instant::now();
                    let sensor = &mut self.sensors[k];
                    sensor.silence.reinitialised(back.as_micros());
                    sensor.restart(back);
                    self.reinits = self.reinits.saturating_add(1);
                    note!("I{}: back in service", k);
                    Upkeep::Disturbed
                }
                // From here on it is out of the readout and the probe above
                // brings it back.
                Err(fault) => {
                    self.array.set_ready(k, false);
                    self.sensors[k].take_out(now, retry_after(fault));
                    defmt::warn!(
                        "I{=usize}: silent and not re-initialised ({}); out of the readout, next attempt in {=u64} ms",
                        k,
                        defmt::Debug2Format(&fault),
                        retry_after(fault).as_millis()
                    );
                    if fault.is_timeout() {
                        Upkeep::Hung
                    } else {
                        Upkeep::Disturbed
                    }
                }
            }
        } else {
            Upkeep::Nothing
        }
    }

    /// The settings line and the three status lines.
    async fn periodic(&mut self, stream: &Stream, now: Instant) {
        self.next_banner = now + BANNER_EVERY;
        self.link.line(format_args!("{}", BANNER)).await;
        let status = Status {
            in_readout: core::array::from_fn(|k| self.array.is_ready(k)),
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
        self.link.line(format_args!("{}", self.acq)).await;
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

    /// Read out the accelerometers for the knock triggered at `t_us` and
    /// send the knock. `window` is its piezo window, if there is one.
    /// Returns true if the bus must be recovered.
    async fn knock(
        &mut self,
        i2c: &mut Bus<'_>,
        window: Option<sig::Window<'_>>,
        src: Source,
        t_us: u64,
    ) -> bool {
        self.disarm();
        let trigger = Instant::from_micros(t_us);
        self.hold_off = trigger + REFRACTORY;

        // 1. Wait for the post-trigger samples, then read every FIFO in
        //    full until each sensor that delivers has its window.
        self.watchdog.pet();
        Timer::at(trigger + IMU_POST_WAIT).await;
        let deadline = trigger + COLLECT_TIMEOUT;
        let mut hung = false;
        loop {
            self.watchdog.pet();
            let mut failed: [Option<Fault>; SENSORS] = [None; SENSORS];
            let mut overflowed = [false; SENSORS];
            let sensors = &mut self.sensors;
            let threshold_lsb = self.threshold_lsb;
            let round = self
                .array
                .drain_round(i2c, |k, result| match result {
                    Ok(drain) => {
                        if matches!(
                            absorb(&mut sensors[k], &drain, threshold_lsb),
                            Absorbed::Overflow
                        ) {
                            overflowed[k] = true;
                        }
                    }
                    Err(fault) => failed[k] = Some(fault),
                })
                .await;
            for k in 0..SENSORS {
                if let Some(fault) = failed[k] {
                    self.sensor_fault(k, fault);
                }
                if overflowed[k] && !hung {
                    hung = self.discard_fifo(i2c, k).await;
                }
            }
            if round.aborted.is_some() || hung {
                hung = true;
                break;
            }
            let complete = (0..SENSORS).all(|k| {
                let sensor = &self.sensors[k];
                !(self.array.is_ready(k) && sensor.delivering())
                    || sensor
                        .ring
                        .seq_at(t_us)
                        .is_none_or(|center| knock::window_complete(&sensor.ring, center, POST))
            });
            if complete || Instant::now() >= deadline {
                break;
            }
            Timer::after(COLLECT_RETRY).await;
        }

        // 2. The lines.
        self.knocks = self.knocks.saturating_add(1);
        let n = self.knocks;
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
        let mut samples = [Accel::new(0, 0, 0); IMU_WINDOW];
        for k in 0..SENSORS {
            if !self.array.is_ready(k) {
                flags.insert(Flags::IMU_MISSING);
                continue;
            }
            match collect::imu_window(&self.sensors[k].ring, t_us, PRE, &mut samples) {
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
                    }
                }
            }
            None => flags.insert(Flags::NO_PIEZO),
        }

        // A FIFO found full since the previous knock, this readout included.
        flags.insert_if(
            core::mem::take(&mut self.fifo_overflow),
            Flags::FIFO_OVERFLOW,
        );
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
            "knock {}: triggered by {} at {} ms; {}",
            n,
            src,
            t_us / 1000,
            end
        );
        hung
    }

    /// Run on one bus until a transfer times out.
    async fn run(&mut self, stream: &mut Stream, i2c: &mut Bus<'_>) {
        if self.rearm(stream, i2c).await {
            return;
        }
        // The knock whose piezo window is still being recorded.
        let mut pending: Option<(Source, u64)> = None;
        // An accelerometer sample over the threshold (sensor, MCU time in
        // µs) for which the piezo trigger may still fire.
        let mut crossing: Option<(u8, u64)> = None;
        // The previous read of the stream, while it is continuous.
        let mut last_read: Option<Instant> = None;
        // Stream restarts in a row that landed in the wrong place.
        let mut misaligned = 0u8;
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
                    let knock = pending
                        .take()
                        .or(crossing.take().map(|(k, t_us)| (Source::Imu(k), t_us)));
                    let hung = match knock {
                        Some((src, t_us)) => self.knock(i2c, None, src, t_us).await,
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
                    pending = Some((Source::Piezo(channel), t_us));
                    crossing = None;
                    complete
                }
                Event::Complete => true,
                Event::Idle => false,
            };
            if let Some((src, t_us)) = pending {
                // Nothing else while the piezo window is being recorded.
                if !complete {
                    continue;
                }
                pending = None;
                let hung = self.knock(i2c, stream.window(), src, t_us).await;
                if hung || self.rearm(stream, i2c).await {
                    return;
                }
                last_read = None;
                continue;
            }
            // An accelerometer saw a knock and the piezo stream has now been
            // looked through to `IMU_GRACE` past that sample without a
            // trigger: the piezo trigger missed it.
            if let Some((k, t_us)) = crossing
                && now.as_micros().saturating_sub(step.late_us) >= t_us + IMU_GRACE.as_micros()
            {
                crossing = None;
                let hung = self.knock(i2c, None, Source::Imu(k), t_us).await;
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

            // 3. One piece of work for the rest of this buffer half, and
            //    none while the piezo stream is behind. The periodic lines
            //    are sent all the same once they are long overdue.
            let behind = step.late_us > (stream.aimed_late() + VISIT_SLACK).as_micros();
            if now >= self.next_banner && (!behind || now >= self.next_banner + BANNER_OVERDUE) {
                self.periodic(stream, now).await;
                continue;
            }
            if behind {
                self.acq.visits_skipped = self.acq.visits_skipped.saturating_add(1);
                continue;
            }
            match self.upkeep(i2c, now).await {
                Upkeep::Nothing => {}
                Upkeep::Quick => continue,
                Upkeep::Disturbed => {
                    crossing = None;
                    if self.rearm(stream, i2c).await {
                        return;
                    }
                    last_read = None;
                    continue;
                }
                Upkeep::Hung => return,
            }
            let Some(k) = (0..SENSORS)
                .map(|i| (self.next_sensor + i) % SENSORS)
                .find(|&k| self.array.is_ready(k))
            else {
                continue;
            };
            self.next_sensor = (k + 1) % SENSORS;
            let started = Instant::now();
            let visit = self.visit(i2c, k).await;
            self.timing.visit.record(started.elapsed().as_micros());
            match visit {
                Visit::Done => {}
                Visit::Hung => {
                    self.pause("bus").await;
                    return;
                }
                // Samples from before the firmware armed do not count, and
                // the earliest sensor of a knock stands for it.
                Visit::Crossing(t_us) => {
                    if self.armed
                        && t_us >= self.since.as_micros()
                        && crossing.is_none_or(|(_, earliest)| t_us < earliest)
                    {
                        crossing = Some((k as u8, t_us));
                    }
                }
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
        "I2C1 at {} Hz; piezo trigger {} counts, window -{}..+{} frames; accelerometer trigger {} mg, window -{}..+{} samples; refractory {} ms, watchdog {} ms",
        board::I2C1_HZ,
        PIEZO_TRIGGER_COUNTS,
        PIEZO_PRE,
        PIEZO_POST - 1,
        TRIGGER_MG,
        PRE,
        POST - 1,
        REFRACTORY.as_millis(),
        WATCHDOG_TIMEOUT.as_millis()
    );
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
        sensors: [const { Sensor::new() }; SENSORS],
        link,
        watchdog,
        led: led2,
        started_us: started.as_micros(),
        threshold_lsb: TRIGGER_MG * bmi160::LSB_PER_G_16G as f32 / 1000.0,
        armed: false,
        since: started,
        knocks: 0,
        i2c_errors: 0,
        bus_recoveries: 0,
        reinits: 0,
        pauses: 0,
        acq: Acquisition::default(),
        timing: Timing::default(),
        adc_lost: false,
        fifo_overflow: false,
        hold_off: started,
        history_from: started,
        // The settings line has just been sent; the status lines follow
        // with the first turn.
        next_banner: started,
        next_sensor: 0,
        probe_cursor: 0,
        reinit_cursor: 0,
        reported_link_failures: 0,
    };
    // Sensors missing at the start are out of the readout from the
    // beginning, so plugging one in later is handled like any recovery.
    for (k, sensor) in collector.sensors.iter_mut().enumerate() {
        if !collector.array.is_ready(k) {
            sensor.outage.fail(collector.started_us);
        }
    }

    // How long a read of the piezo stream takes, for aiming its restarts.
    if let Err(e) = stream.calibrate().await {
        collector.adc_dead(e).await;
    }
    collector.watchdog.pet();
    collector.timing.copy_us = u32::try_from(stream.copy.as_micros()).unwrap_or(u32::MAX);
    note!(
        "one read of the piezo stream takes {} us; collecting: knock on the plate when LED2 is on",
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
