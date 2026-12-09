//! `knock_live`: Benchmark 1 live (proposal §4.2–4.4, §5.1).
//!
//! Wiring: the full array on the plate (TCA9548A + I0…I7, I8 on the trunk).
//! Sensors that are missing are left out and looked for again while the
//! program runs. Accelerometers only: no piezos, no table reference.
//!
//! All FIFOs are drained every 20 ms into one ring buffer per sensor, as in
//! `t07_capture`. A knock is triggered when any sensor's dynamic acceleration
//! |a − gravity| exceeds `config::TRIGGER_MG`. Once every sensor's window
//! (−4…+15 samples around the trigger) is there, the peak dynamic
//! acceleration A_i of each sensor is scaled by its gain c_i and
//!
//! ```text
//! zone = argmax(c_i · A_i),  accepted if largest ≥ RATIO × second largest
//! ```
//!
//! # Output on the virtual COM port (921600 8N1)
//!
//! One text line per item, terminated by `\n`:
//!
//! ```text
//! # knock_live 0.1.0 thr_mg=300.0 ratio=1.30 gains=1.0000,…,1.0000
//! # status sensors=111111111 i2c_errors=0 bus_recoveries=0 reinits=0
//! HIT:3
//! FEAT:1,101.2,80.4,512.9,1630.5,498.0,77.3,64.0,95.1,240.6,nan,nan,nan,nan,nan,nan,nan,nan
//! # knock 1 saturated on I3
//! ```
//!
//! - `# knock_live …`: the settings. Sent at start-up, before the sensors are
//!   set up, and again every 5 s while no knock is being collected.
//! - `# status …`: `sensors=` has one character per sensor I0…I8, `1` = in
//!   the readout, `0` = not. Sent after each `# knock_live` line, and when
//!   the sensors, the bus recoveries or the re-initialisations change (at
//!   most once per second).
//! - `HIT:<zone>`: `0`…`8`, or `?` if the guard rejected the knock or no
//!   sensor delivered a window. Sent first, as soon as the decision exists.
//! - `FEAT:<n>,<A0>,…,<A8>,<t0>,…,<t3>,<P0>,…,<P3>`: knock number from 1;
//!   c_i · A_i in mg with one decimal, `nan` for a sensor that is absent or
//!   has no complete window; the eight piezo fields are `nan` in this
//!   version.
//! - `# knock <n> saturated on I<k> …`: an axis of those sensors reached
//!   15.5 g, so their A_i is clipped. The knock is classified all the same.
//! - Every other line starting with `#` is a comment for people.
//!
//! The formats are defined and tested in `knock_drivers::zone`.
//!
//! # Latency
//!
//! From the trigger sample to the last byte of `HIT` leaving the MCU, with
//! no fault being handled: 37.5 ms (the post-trigger window) + up to 2.5 ms
//! (the sensors are not synchronised) + up to 20 ms (waiting for the next
//! readout round) + 13–19 ms (the round itself, measured by t04) + 0.1 ms
//! (the line). About 51 ms at best, 65 ms typically, 80 ms at worst. Nothing
//! waits between the decision and the `HIT` line: the windows are cut and
//! the nine peaks computed in the same poll, and the log line comes after.
//!
//! # Faults
//!
//! - A transfer that times out means the bus is stuck: the round stops, the
//!   bus is recovered (`I2c1Port::recover`), and that sensor leaves the
//!   readout. A readout that fails otherwise is retried in the next round;
//!   after `config::FAIL_ROUNDS` failures in a row the sensor leaves the
//!   readout too.
//! - A sensor outside the readout is probed every 500 ms and re-initialised
//!   when it answers (`ImuArray::init_sensor`, about 42 ms).
//! - A sensor that answers but has delivered no frames for 1 s
//!   (`imu::SILENT_LIMIT`) is re-initialised; its registers are logged first
//!   (`DIAG` line).
//! - No sensor is probed or re-initialised while a knock is being collected.
//! - The independent watchdog (2 s) is fed once per round, before a
//!   re-initialisation and after a bus recovery. After a watchdog reset the
//!   program starts again and says so.
//!
//! Faults are logged on defmt when they happen; the host sees their effect
//! in the `# status` line. The program runs until reset.

#![no_std]
#![no_main]

mod config;

use core::fmt;

use embassy_executor::Spawner;
use embassy_time::{Duration, Instant, Ticker};
use embedded_io_async::Write;
use knock_bench::board::{self, Board};
use knock_bench::bus::TimeoutI2c;
use knock_bench::imu::{self, Fault, ROUND_PERIOD, SENSORS, Secs, Silence};
use knock_bench::note;
use knock_bench::report::{CSV_LINE_CAP, CsvWriter};
use knock_drivers::health::OutageTracker;
use knock_drivers::knock::{self, Baseline, Earliest, Refractory, SampleRing, WindowError};
use knock_drivers::zone::{self, Banner, Decision, Feat, Hit, Peaks, SaturatedNote};
use knock_drivers::{Accel, bmi160};

use crate::config::{
    BANNER_EVERY, COLLECT_TIMEOUT, FAIL_ROUNDS, GAINS, LED_FLASH, POST, PRE, PROBE_BACKOFF,
    PROBE_INTERVAL, QUIET_ROUNDS, RATIO, RECOVERIES_LOGGED, REFRACTORY, REINIT_RETRY, SETTLE,
    STATUS_MIN_GAP, TRIGGER_MG, WATCHDOG_TIMEOUT,
};

/// Version printed in the start-up line.
const VERSION: &str = env!("CARGO_PKG_VERSION");
/// Window length in samples.
const WINDOW: usize = PRE + POST;
/// Ring buffer length per sensor (320 ms at 400 Hz), as in t07.
const RING: usize = 128;

/// The start-up line: the settings in use.
const BANNER: Banner<'static> = Banner {
    version: VERSION,
    threshold_mg: TRIGGER_MG,
    ratio: RATIO,
    gains: &GAINS,
};

// The settings in `config.rs` are usable, and every protocol line fits one
// `CsvWriter` line with its terminator.
const _: () = assert!(BANNER.is_valid());
const _: () = assert!(zone::ZONES == SENSORS);
const _: () = assert!(zone::BANNER_LINE_MAX < CSV_LINE_CAP);
const _: () = assert!(zone::FEAT_LINE_MAX < CSV_LINE_CAP);
const _: () = assert!(zone::SATURATED_LINE_MAX < CSV_LINE_CAP);
// The ring still holds a window when it is cut. That is at the latest four
// rounds and one collect timeout after the trigger sample (two rounds until
// the knock is detected, two until the round after the deadline has ended),
// and the window starts `PRE` samples before it.
const _: () = assert!(
    (COLLECT_TIMEOUT.as_micros() + 4 * ROUND_PERIOD.as_micros()) / knock::SAMPLE_PERIOD_US
        + (PRE as u64)
        < RING as u64
);

/// Time allowed per round for the lines on the virtual COM port. One round
/// sends at most `HIT`, `FEAT`, the saturation comment, the start-up line and
/// the status line: under 600 bytes, 6.5 ms at 921600 baud.
const LINES_BUDGET: Duration = Duration::from_millis(20);

/// Upper bound of the time between two `watchdog.pet()` calls: the worst
/// round of `t13_recovery` (its `WORST_ROUND` has the derivation) plus the
/// lines this program sends. With T = `board::I2C1_TIMEOUT`:
///
/// ```text
///   9 x T/2    a round in which all nine FIFOs are full and none hangs
/// + 20 ms      the lines of one knock and the periodic lines
/// + 50 ms      probe and re-initialisation of one sensor, bus recovery
/// + 2 x T      the re-initialisation's last transfer hangs
/// = 6.5 T + 70 ms = 720 ms at 400 kHz, 1695 ms at 100 kHz
/// ```
const WORST_ROUND: Duration = Duration::from_micros(
    13 * board::I2C1_TIMEOUT.as_micros() / 2 + 50_000 + LINES_BUDGET.as_micros(),
);
// The IWDG runs from the LSI oscillator, which may be several percent fast.
const _: () = assert!(WORST_ROUND.as_micros() * 100 <= WATCHDOG_TIMEOUT.as_micros() * 85);

/// What is kept per sensor.
struct Sensor {
    /// The newest samples.
    ring: SampleRing<RING>,
    /// Gravity estimate for the trigger.
    baseline: Baseline,
    /// Out of the readout (not answering, or not usable) since when.
    outage: OutageTracker,
    /// When frames last arrived, for "answers but delivers nothing".
    silence: Silence,
    /// Earliest time of the next probe while the sensor is out.
    next_probe: Instant,
    /// Frames stamped before this time are dropped (start-up after a
    /// re-initialisation).
    settle_until: Instant,
    /// Readout rounds in a row that failed.
    fail_rounds: u8,
    /// Readout rounds in a row that returned an empty FIFO.
    quiet_rounds: u8,
}

impl Sensor {
    const fn new() -> Self {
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
    const fn delivering(&self) -> bool {
        self.fail_rounds == 0 && self.quiet_rounds < QUIET_ROUNDS
    }

    /// The sensor was re-initialised at `back`: its old samples do not
    /// connect to the new ones, the chip starts up again, and the baseline
    /// is primed by the first frame after the settling time.
    fn restart(&mut self, back: Instant) {
        self.ring = SampleRing::new();
        self.baseline = Baseline::new();
        self.settle_until = back + SETTLE;
        self.fail_rounds = 0;
        self.quiet_rounds = 0;
    }

    /// The sensor leaves the readout at `now`; the next probe is due after
    /// `wait`. Returns true if this starts a new outage.
    fn take_out(&mut self, now: Instant, wait: Duration) -> bool {
        self.silence.end(now.as_micros());
        self.next_probe = now + wait;
        self.outage.fail(now.as_micros())
    }
}

/// How long to wait before probing a sensor again after `fault`.
fn retry_after(fault: Fault) -> Duration {
    if fault.is_timeout() {
        PROBE_BACKOFF
    } else if fault.answered() {
        REINIT_RETRY
    } else {
        PROBE_INTERVAL
    }
}

/// A triggered knock whose post-trigger samples are still arriving.
struct Pending {
    /// Sensor that crossed the threshold first.
    sensor: u8,
    /// Sample number of window sample 0, per sensor (`None`: not in the
    /// readout, or no samples yet).
    centers: [Option<u64>; SENSORS],
    /// When to stop waiting for late samples.
    deadline: Instant,
}

/// The windows of one knock, measured.
struct Measured {
    /// Peak dynamic acceleration A_i in mg; `None` without a window.
    peaks_mg: Peaks,
    /// Sensors with an axis at the limit in their window.
    clipped: [bool; SENSORS],
    /// Why a sensor that should have a window has none.
    missing: [Option<WindowError>; SENSORS],
}

/// Cut the window of every sensor that has a centre and measure it.
fn measure(sensors: &[Sensor; SENSORS], centers: &[Option<u64>; SENSORS]) -> Measured {
    let mut measured = Measured {
        peaks_mg: [None; SENSORS],
        clipped: [false; SENSORS],
        missing: [None; SENSORS],
    };
    let mut window = [Accel::new(0, 0, 0); WINDOW];
    for (k, sensor) in sensors.iter().enumerate() {
        let Some(center) = centers[k] else { continue };
        match knock::extract_window(&sensor.ring, center, PRE, &mut window) {
            Ok(()) => {
                let peak_lsb = knock::peak_dynamic(&window, PRE);
                measured.peaks_mg[k] = Some(bmi160::raw_to_mg_16g_f32(peak_lsb));
                measured.clipped[k] = zone::saturated(&window);
            }
            Err(e) => measured.missing[k] = Some(e),
        }
    }
    measured
}

/// Counters shown in the status line.
#[derive(Clone, Copy, PartialEq, Eq)]
struct Counters {
    /// Sensor readouts that failed.
    i2c_errors: u32,
    /// Bus recoveries after a transfer that timed out.
    bus_recoveries: u32,
    /// Re-initialisations that put a sensor back in the readout.
    reinits: u32,
}

/// The status comment:
/// `# status sensors=111101111 i2c_errors=3 bus_recoveries=0 reinits=1`.
struct Status {
    /// Per sensor: in the readout.
    in_readout: [bool; SENSORS],
    counters: Counters,
}

impl Status {
    /// True if `other` would print a line that differs in more than the
    /// I2C error count (which alone is not worth a line).
    fn differs(&self, other: &Status) -> bool {
        self.in_readout != other.in_readout
            || self.counters.bus_recoveries != other.counters.bus_recoveries
            || self.counters.reinits != other.counters.reinits
    }
}

impl fmt::Display for Status {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("# status sensors=")?;
        for in_readout in self.in_readout {
            f.write_str(if in_readout { "1" } else { "0" })?;
        }
        write!(
            f,
            " i2c_errors={} bus_recoveries={} reinits={}",
            self.counters.i2c_errors, self.counters.bus_recoveries, self.counters.reinits
        )
    }
}

/// The line output to the host. A line that cannot be sent is counted and
/// the program goes on: the next knock may get through.
struct Link<W> {
    csv: CsvWriter<W>,
    /// Lines that could not be sent.
    failed: u32,
}

impl<W: Write> Link<W> {
    const fn new(out: W) -> Self {
        Self {
            csv: CsvWriter::new(out),
            failed: 0,
        }
    }

    /// Send one line (the terminator is added).
    async fn line(&mut self, line: fmt::Arguments<'_>) {
        if self.csv.row(line).await.is_err() {
            self.failed = self.failed.saturating_add(1);
        }
    }
}

#[embassy_executor::main]
async fn main(_spawner: Spawner) {
    let Board {
        i2c1: mut port,
        vcp,
        mut led2,
        iwdg,
        ..
    } = Board::init();
    let watchdog_reset = imu::take_watchdog_reset_flag();
    let (tx, _rx) = vcp.split();
    let mut link = Link::new(tx);

    defmt::info!("=== knock_live {=str} ===", VERSION);
    note!(
        "I2C1 at {} Hz; trigger {} mg, guard ratio {}, window -{}..+{} samples, refractory {} ms, watchdog {} ms",
        board::I2C1_HZ,
        TRIGGER_MG,
        RATIO,
        PRE,
        POST - 1,
        REFRACTORY.as_millis(),
        WATCHDOG_TIMEOUT.as_millis()
    );
    note!("gains: {:?}", GAINS);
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

    let mut array = imu::bring_up(&mut port).await;

    // From here on the firmware must feed the watchdog.
    let mut watchdog = imu::start_watchdog(iwdg, WATCHDOG_TIMEOUT);

    let started = Instant::now();
    let started_us = started.as_micros();
    let threshold_lsb = TRIGGER_MG * bmi160::LSB_PER_G_16G as f32 / 1000.0;
    let mut sensors = [const { Sensor::new() }; SENSORS];
    // Sensors missing at the start are out of the readout from the beginning,
    // so plugging one in later is handled like any other recovery.
    for (k, sensor) in sensors.iter_mut().enumerate() {
        if !array.is_ready(k) {
            sensor.outage.fail(started_us);
        }
    }
    let mut refractory = Refractory::new();
    let mut pending: Option<Pending> = None;
    let mut knocks = 0u32;
    let mut counters = Counters {
        i2c_errors: 0,
        bus_recoveries: 0,
        reinits: 0,
    };
    let mut flushed = false;
    let mut probe_cursor = 0usize;
    let mut reinit_cursor = 0usize;
    let mut led_off_at: Option<Instant> = None;
    // The start-up line has just been sent; the first status line follows in
    // the first round.
    let mut next_banner = started + BANNER_EVERY;
    let mut next_status = started;
    let mut reported: Option<Status> = None;
    let mut reported_link_failures = 0u32;

    note!("ready: knock on the plate");

    loop {
        {
            let mut i2c = TimeoutI2c::new(port.bus());
            if !flushed {
                if let Err((k, fault)) = array.flush_all(&mut i2c).await {
                    note!("I{}: FIFO flush failed: {:?}", k, fault);
                }
                flushed = true;
            }
            let mut ticker = Ticker::every(ROUND_PERIOD);
            loop {
                ticker.next().await;
                watchdog.pet();
                if let Some(at) = led_off_at
                    && Instant::now() >= at
                {
                    led2.set_low();
                    led_off_at = None;
                }

                // 1. Drain every FIFO into its ring and look for the earliest
                //    threshold crossing among the new samples.
                let mut earliest = Earliest::new();
                let mut failed: [Option<Fault>; SENSORS] = [None; SENSORS];
                let round = array
                    .drain_round(&mut i2c, |k, result| match result {
                        Ok(drain) => {
                            let sensor = &mut sensors[k];
                            sensor.fail_rounds = 0;
                            // An answer with an empty FIFO is not data.
                            if drain.frames.len() == 0 {
                                sensor.quiet_rounds = sensor.quiet_rounds.saturating_add(1);
                                return;
                            }
                            sensor.quiet_rounds = 0;
                            let at_us = drain.at.as_micros();
                            sensor.silence.frames(at_us);
                            // Start-up samples after a re-initialisation.
                            if drain.at < sensor.settle_until {
                                return;
                            }
                            let mut crossing = None;
                            for sample in drain.frames {
                                let seq = sensor.ring.push(sample);
                                if sensor.baseline.track(sample, threshold_lsb) > threshold_lsb
                                    && crossing.is_none()
                                {
                                    crossing = Some(seq);
                                }
                            }
                            sensor.ring.stamp(at_us);
                            if let Some(seq) = crossing
                                && let Some(t_us) = sensor.ring.time_of(seq)
                            {
                                earliest.offer(t_us, k as u8);
                            }
                        }
                        Err(fault) => {
                            sensors[k].fail_rounds = sensors[k].fail_rounds.saturating_add(1);
                            failed[k] = Some(fault);
                        }
                    })
                    .await;

                // 2. The knock: trigger, wait for the windows, decide.
                match &pending {
                    None => {
                        if let Some((t_us, sensor)) = earliest.get()
                            && refractory.ready(t_us)
                        {
                            let mut centers = [None; SENSORS];
                            for k in (0..SENSORS).filter(|k| array.is_ready(*k)) {
                                centers[k] = sensors[k].ring.seq_at(t_us);
                            }
                            refractory.start(t_us, REFRACTORY.as_micros());
                            pending = Some(Pending {
                                sensor,
                                centers,
                                deadline: Instant::now() + COLLECT_TIMEOUT,
                            });
                        }
                    }
                    Some(p) => {
                        // A sensor that has stopped delivering since the
                        // trigger is not waited for: its window stays
                        // incomplete and its value is `nan`.
                        let complete = (0..SENSORS).all(|k| {
                            p.centers[k].is_none_or(|center| {
                                !(array.is_ready(k) && sensors[k].delivering())
                                    || knock::window_complete(&sensors[k].ring, center, POST)
                            })
                        });
                        if complete || Instant::now() >= p.deadline {
                            knocks = knocks.saturating_add(1);
                            let measured = measure(&sensors, &p.centers);
                            let scaled = zone::apply_gains(&measured.peaks_mg, &GAINS);
                            let decision = zone::classify(&scaled, RATIO);

                            // `HIT` first: nothing waits between the decision
                            // and this line, and the log comes after it.
                            link.line(format_args!("{}", Hit(decision))).await;
                            led2.set_high();
                            led_off_at = Some(Instant::now() + LED_FLASH);

                            let feat = Feat {
                                n: knocks,
                                scaled: &scaled,
                            };
                            link.line(format_args!("{}", feat)).await;
                            let clipped = SaturatedNote {
                                n: knocks,
                                sensors: &measured.clipped,
                            };
                            if clipped.any() {
                                link.line(format_args!("{}", clipped)).await;
                            }

                            note!(
                                "knock {}: {:?}, triggered by I{}; {}",
                                knocks,
                                decision,
                                p.sensor,
                                feat
                            );
                            if clipped.any() {
                                defmt::warn!("{}", defmt::Display2Format(&clipped));
                            }
                            if let Decision::Uncertain { first, second } = decision {
                                note!(
                                    "knock {}: I{} is less than {} x I{}: no zone",
                                    knocks,
                                    first,
                                    RATIO,
                                    second
                                );
                            }
                            for (k, missing) in measured.missing.iter().enumerate() {
                                if let Some(e) = missing {
                                    defmt::warn!(
                                        "knock {=u32}: I{=usize}: window not available: {}",
                                        knocks,
                                        k,
                                        e
                                    );
                                }
                            }
                            pending = None;
                        }
                    }
                }

                // 3. Sensors whose readout failed. A timeout takes the sensor
                //    out at once (the bus hung on it); other errors do after
                //    `FAIL_ROUNDS` rounds in a row.
                let now = Instant::now();
                for (k, fault) in failed.iter().enumerate() {
                    let Some(fault) = *fault else { continue };
                    counters.i2c_errors = counters.i2c_errors.saturating_add(1);
                    if !fault.is_timeout() && sensors[k].fail_rounds < FAIL_ROUNDS {
                        continue;
                    }
                    array.set_ready(k, false);
                    if sensors[k].take_out(now, PROBE_INTERVAL) {
                        defmt::warn!(
                            "I{=usize} ({=str}) stopped answering ({}); the others keep running",
                            k,
                            imu::place(&array, k),
                            defmt::Debug2Format(&fault)
                        );
                    }
                }
                let mut hung = round.aborted.is_some();

                // 4. Probe or re-initialise at most one sensor per round, and
                //    none while a knock is being collected (the 42 ms would
                //    delay its `HIT`).
                if !hung && pending.is_none() {
                    let down = (0..SENSORS)
                        .map(|i| (probe_cursor + i) % SENSORS)
                        .find(|&k| sensors[k].outage.is_down() && now >= sensors[k].next_probe);
                    // In the readout, answering, and no frames for more than
                    // `imu::SILENT_LIMIT`.
                    let silent = (0..SENSORS)
                        .map(|i| (reinit_cursor + i) % SENSORS)
                        .find(|&k| array.is_ready(k) && sensors[k].silence.due(now, started_us));

                    if let Some(k) = down {
                        // 4a. A sensor that is out: does it answer again?
                        probe_cursor = (k + 1) % SENSORS;
                        let sensor = &mut sensors[k];
                        sensor.next_probe = now + PROBE_INTERVAL;
                        match array.probe(&mut i2c, k).await {
                            Ok(()) => {
                                // About 42 ms, or up to about 42 ms + 2 x
                                // `I2C1_TIMEOUT` if a transfer hangs: start
                                // it with a full watchdog period.
                                watchdog.pet();
                                match array.init_sensor(&mut i2c, k).await {
                                    Ok(()) => {
                                        let back = Instant::now();
                                        let out_us =
                                            sensor.outage.recover(back.as_micros()).unwrap_or(0);
                                        // `init_sensor` has just seen the FIFO fill.
                                        sensor.silence.frames(back.as_micros());
                                        sensor.restart(back);
                                        counters.reinits = counters.reinits.saturating_add(1);
                                        note!(
                                            "I{} ({}) answers again and is back in service after {} s",
                                            k,
                                            imu::place(&array, k),
                                            Secs(out_us)
                                        );
                                    }
                                    Err(fault) => {
                                        hung = fault.is_timeout();
                                        sensor.next_probe = now + retry_after(fault);
                                        defmt::warn!(
                                            "I{=usize} answers but re-initialisation failed ({}); next attempt in {=u64} ms",
                                            k,
                                            defmt::Debug2Format(&fault),
                                            retry_after(fault).as_millis()
                                        );
                                    }
                                }
                            }
                            // Still unplugged: stay quiet.
                            Err(fault) => {
                                if fault.is_timeout() {
                                    hung = true;
                                    sensor.next_probe = now + PROBE_BACKOFF;
                                }
                            }
                        }
                    } else if let Some(k) = silent {
                        // 4b. A sensor that answers but delivers nothing: it
                        //     has usually reset itself after a supply dip.
                        reinit_cursor = (k + 1) % SENSORS;
                        let sensor = &mut sensors[k];
                        sensor.silence.schedule(now, started_us);
                        let (silent_us, _) = sensor.silence.attempt(now.as_micros());
                        // What the chip says before it is reset.
                        let asked = array.log_diagnostics(&mut i2c, k).await;
                        let result = match asked {
                            Ok(()) => {
                                note!(
                                    "I{} ({}): silent {} s, re-initialising",
                                    k,
                                    imu::place(&array, k),
                                    Secs(silent_us)
                                );
                                watchdog.pet();
                                array.init_sensor(&mut i2c, k).await
                            }
                            Err(fault) => Err(fault),
                        };
                        match result {
                            Ok(()) => {
                                let back = Instant::now();
                                sensor.silence.reinitialised(back.as_micros());
                                sensor.restart(back);
                                counters.reinits = counters.reinits.saturating_add(1);
                                note!("I{}: back in service", k);
                            }
                            // From here on it is out of the readout and the
                            // probe above brings it back.
                            Err(fault) => {
                                hung = fault.is_timeout();
                                array.set_ready(k, false);
                                sensor.take_out(now, retry_after(fault));
                                defmt::warn!(
                                    "I{=usize}: silent and not re-initialised ({}); out of the readout, next attempt in {=u64} ms",
                                    k,
                                    defmt::Debug2Format(&fault),
                                    retry_after(fault).as_millis()
                                );
                            }
                        }
                    }
                }

                // 5. The periodic lines, while no knock is being collected.
                if !hung && pending.is_none() {
                    let status = Status {
                        in_readout: core::array::from_fn(|k| array.is_ready(k)),
                        counters,
                    };
                    let banner_due = now >= next_banner;
                    if banner_due {
                        next_banner = now + BANNER_EVERY;
                        link.line(format_args!("{}", BANNER)).await;
                    }
                    let changed = reported.as_ref().is_none_or(|r| r.differs(&status));
                    if banner_due || (changed && now >= next_status) {
                        next_status = now + STATUS_MIN_GAP;
                        link.line(format_args!("{}", status)).await;
                        if changed {
                            note!("{}", status);
                        }
                        reported = Some(status);
                        if link.failed != reported_link_failures {
                            reported_link_failures = link.failed;
                            defmt::error!(
                                "{=u32} lines could not be sent on the virtual COM port so far",
                                link.failed
                            );
                        }
                    }
                }

                if hung {
                    break;
                }
            }
        } // the bus is dropped here

        counters.bus_recoveries = counters.bus_recoveries.saturating_add(1);
        let state = port.recover().await;
        if counters.bus_recoveries <= RECOVERIES_LOGGED {
            note!(
                "bus hung; recovery {}: {:?}",
                counters.bus_recoveries,
                state
            );
        }
        watchdog.pet();
    }
}
