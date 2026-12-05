//! T5: output data rate and saturation.
//!
//! Wiring: the full array, mounted on the plate.
//!
//! Phase 1 (10 s, **do not touch the plate**): counts the frames each sensor
//! delivers through its FIFO and reports frames per second. Pass if every
//! configured sensor is within 400 Hz ± 4 %; a sensor outside (including one
//! that delivers no frames at all) also gets a `DIAG` line with its
//! registers. The BMI160 datasheet (table 2, "output data rate accuracy",
//! normal mode, whole temperature range) gives ±1 %; the limit is wider, see
//! `imu::RATE_TOLERANCE_PERCENT` for the reasons.
//!
//! Phase 2 (LED2 on, until the blue user button is pressed): **knock as hard
//! as you ever will, right next to each module.** A knock is detected when any
//! sensor's dynamic acceleration exceeds 300 mg; for the following 60 ms the
//! peak |a| (vector magnitude, gravity included) of every sensor is collected
//! and printed in g, and any axis reaching 15.5 g is flagged as saturated
//! (full scale is ±16 g). Knocks closer together than 300 ms count as one.
//! A sensor that delivered no frames in a knock's window prints `--` instead
//! of a number, and does not count toward saturation or the worst peak.
//!
//! # A sensor that stops delivering frames (phase 2 only)
//!
//! Hard knocks next to a module can shake its connector: the chip loses power
//! for a moment, resets, and then answers every readout with an empty FIFO.
//! The handling is the one of `t13_recovery`, with the bookkeeping shared
//! through `imu::Silence`:
//!
//! - A sensor that has delivered no frames for more than 1 s
//!   (`imu::SILENT_LIMIT`) is silent. Its registers are logged once per
//!   episode (`DIAG` line), then it is re-initialised as at start-up
//!   (`ImuArray::init_sensor`, about 42 ms). If that fails while it still
//!   answers, it is taken out of the readout and tried again once per second
//!   (`imu::REINIT_BACKOFF`).
//! - If it does not answer at all (the `DIAG` read or the re-initialisation
//!   ends in a bus error), that is reported once, the sensor is taken out of
//!   the readout and probed once per second (CHIP_ID, two short transfers;
//!   every 2 s after a probe that hung the bus); when it answers again it is
//!   re-initialised. T5 has no outage bookkeeping like T13: a sensor whose
//!   readout fails with a NACK or bus error stays in the readout for that
//!   first second (a contact that only bounces comes back by itself), then
//!   it is handled as above.
//! - A readout that times out (stuck bus) ends the round there and costs
//!   `board::I2C1_TIMEOUT` (100 ms; 250 ms at 100 kHz) and the bus recovery,
//!   during which the sensors after it are not read. That sensor is
//!   therefore taken out of the readout at once and probed every 2 s, so it
//!   cannot starve the others into looking silent.
//! - Sensors that were not ready after bring-up are left alone (the test has
//!   already failed on them).
//! - At most one sensor is serviced per 20 ms round, and none while a knock's
//!   60 ms window is open, so a knock line is never stretched by the 42 ms.
//!   The other sensors' frames wait in their FIFOs (170 frames, 425 ms).
//! - After a re-initialisation the sensor's gravity baseline is started
//!   afresh and its frames are left out of the knock detection and the peaks
//!   for 100 ms (`SETTLE`), so the chip's start-up samples cannot look like a
//!   knock. A knock in those 100 ms shows `--` for that sensor.
//! - Nothing is re-initialised in phase 1: it would spoil the rate, and a
//!   sensor that is silent there fails the rate check anyway. Phase 2 then
//!   picks it up at once.
//!
//! # I2C errors
//!
//! Failed readouts and failed re-initialisation transfers are counted per
//! sensor; the last lines list every sensor with a non-zero count, then the
//! total. They do not fail this test (the bus is judged by T3 and T4, and
//! phase 2 is hard knocking), but errors during knocking point to that
//! sensor's connector. The quiet once-per-second probes of a sensor already
//! reported as not answering are not counted.
//!
//! With `--features knock-bench/verbose` each counted error is also printed
//! when it happens (time since boot, sensor, where it sits, phase, kind):
//!
//! ```text
//! t = 27.412 s: I5 (mux ch5, 0x68): I2C error in phase 2: Bus(Nack)
//! ```
//!
//! At most `VERBOSE_LINES_PER_SECOND` (10) such lines are printed per second;
//! the rest of that second is summed up in one `... and N more` line. A dead
//! contact gives 50 errors per second, and an unbounded burst of log lines
//! could hold up the 20 ms loop.
//!
//! Pass: rates in range, at least one knock seen, no axis saturated, and no
//! sensor silent or not answering at the end. A sensor that fell silent and
//! was brought back does not fail the test; it is reported.
//!
//! Build with `--features knock-bench/quick` to shorten phase 1 to 3 s. Ends
//! with the RESULT line, then LED2 blinks slowly on PASS and fast on FAIL.

#![no_std]
#![no_main]

use core::fmt::Write as _;

use embassy_executor::Spawner;
use embassy_time::{Duration, Instant, Ticker};
use heapless::String;
use knock_bench::board::{self, Board};
use knock_bench::bus::TimeoutI2c;
use knock_bench::drivers::bmi160;
use knock_bench::drivers::health::ErrorCounters;
use knock_bench::drivers::knock::Baseline;
use knock_bench::drivers::rate::{self, RateMeter};
use knock_bench::imu::{
    self, Fault, RATE_TOLERANCE_PERCENT, REINIT_BACKOFF, ROUND_PERIOD, SENSORS, Secs, Silence,
};
use knock_bench::report::{self, Report};
use knock_bench::{check, fail, note, pass};

/// Length of the still phase.
const STILL_PHASE: Duration = if cfg!(feature = "quick") {
    Duration::from_secs(3)
} else {
    Duration::from_secs(10)
};
/// Dynamic acceleration that starts a knock, in mg.
const TRIGGER_MG: f32 = 300.0;
/// Peaks are collected for this long after the trigger.
const EVENT_WINDOW: Duration = Duration::from_millis(60);
/// No new knock is accepted for this long after a trigger.
const REFRACTORY: Duration = Duration::from_millis(300);
/// An axis at or beyond this value counts as saturated: 15.5 g in LSB.
const SATURATION_LSB: i32 = 31 * bmi160::LSB_PER_G_16G / 2;
/// Give up after this many bus recoveries: the bus is not usable.
const MAX_RECOVERIES: u32 = 20;
/// After a re-initialisation a sensor's frames are ignored by the knock
/// detection and the peaks for this long (40 samples), and its baseline is
/// primed by the first frame after it.
const SETTLE: Duration = Duration::from_millis(100);
/// Wait before the next probe of a sensor whose probe hung the bus.
const HUNG_BACKOFF: Duration = Duration::from_secs(2);

/// Print each I2C error when it happens.
const VERBOSE: bool = cfg!(feature = "verbose");
/// Cap on the per-error lines of the `verbose` feature.
const VERBOSE_LINES_PER_SECOND: u32 = 10;

const LSB_PER_G: f32 = bmi160::LSB_PER_G_16G as f32;

/// Peak values of one sensor over a stretch of at least one frame.
#[derive(Clone, Copy)]
struct Peak {
    /// Largest vector magnitude |a| in LSB.
    magnitude: f32,
    /// Largest absolute single-axis value in LSB.
    axis: i32,
}

/// Peak values of every sensor over some stretch of samples.
#[derive(Clone, Copy)]
struct Peaks {
    /// Per sensor; `None` if it delivered no frames in that stretch.
    sensor: [Option<Peak>; SENSORS],
    /// Largest dynamic acceleration of any sensor, in LSB.
    dynamic: f32,
}

impl Peaks {
    const fn new() -> Self {
        Self {
            sensor: [None; SENSORS],
            dynamic: 0.0,
        }
    }

    /// Take in one frame of sensor `k`.
    fn frame(&mut self, k: usize, magnitude: f32, axis: i32) {
        let one = Peak { magnitude, axis };
        self.sensor[k] = Some(match self.sensor[k] {
            Some(peak) => peak.max(one),
            None => one,
        });
    }

    fn merge(&mut self, other: &Peaks) {
        for (mine, theirs) in self.sensor.iter_mut().zip(other.sensor) {
            *mine = match (*mine, theirs) {
                (Some(a), Some(b)) => Some(a.max(b)),
                (a, b) => a.or(b),
            };
        }
        self.dynamic = self.dynamic.max(other.dynamic);
    }
}

impl Peak {
    fn max(self, other: Peak) -> Peak {
        Peak {
            magnitude: self.magnitude.max(other.magnitude),
            axis: self.axis.max(other.axis),
        }
    }
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum Phase {
    Still,
    Knocks,
}

impl Phase {
    const fn number(self) -> u8 {
        match self {
            Phase::Still => 1,
            Phase::Knocks => 2,
        }
    }
}

/// What is tracked per sensor.
#[derive(Clone, Copy)]
struct SensorState {
    /// Ready after bring-up. Only these sensors are printed in the knock
    /// lines, watched for silence and judged at the end.
    present: bool,
    /// Readouts and I2C errors.
    errors: ErrorCounters,
    /// Silent episodes and re-initialisations.
    silence: Silence,
    /// False from the moment the sensor failed to answer in the open silent
    /// episode until it answers again.
    answering: bool,
    /// Frames stamped before this time are not used for knock detection and
    /// peaks (start-up after a re-initialisation).
    settle_until: Instant,
}

impl SensorState {
    const fn new() -> Self {
        Self {
            present: false,
            errors: ErrorCounters::new(),
            silence: Silence::new(),
            answering: true,
            settle_until: Instant::MIN,
        }
    }

    /// The sensor failed to answer during silent-sensor handling at `now`:
    /// count it, report the change once, and slow down if the bus hung.
    /// Returns true if the bus needs recovery. The caller takes the sensor
    /// out of the readout.
    fn no_answer(
        &mut self,
        k: usize,
        place: &str,
        now: Instant,
        fault: Fault,
        counted: bool,
        errors: &mut ErrorLog,
    ) -> bool {
        if counted {
            self.errors.record(fault.class());
            errors.error(now, Phase::Knocks, k, place, fault);
        }
        if self.answering {
            self.answering = false;
            defmt::warn!(
                "t = {} s: I{=usize} ({=str}): does not answer ({}); left out of the readout and probed until it answers again",
                defmt::Display2Format(&Clock(now)),
                k,
                place,
                defmt::Debug2Format(&fault)
            );
        }
        if fault.is_timeout() {
            self.silence.retry_at(now + HUNG_BACKOFF);
        }
        fault.is_timeout()
    }
}

/// MCU time since boot, printed as seconds with three decimals (`27.412`):
/// the clock of the timestamp at the start of every log line.
struct Clock(Instant);

impl core::fmt::Display for Clock {
    fn fmt(&self, f: &mut core::fmt::Formatter<'_>) -> core::fmt::Result {
        let millis = self.0.as_millis();
        write!(f, "{}.{:03}", millis / 1000, millis % 1000)
    }
}

/// Prints I2C errors when they happen (`verbose` feature only), at most
/// [`VERBOSE_LINES_PER_SECOND`] lines per second.
struct ErrorLog {
    window_start: Instant,
    shown: u32,
    hidden: u32,
}

impl ErrorLog {
    const fn new() -> Self {
        Self {
            window_start: Instant::MIN,
            shown: 0,
            hidden: 0,
        }
    }

    /// One I2C error of sensor `k`.
    fn error(&mut self, now: Instant, phase: Phase, k: usize, place: &str, fault: Fault) {
        if !VERBOSE {
            return;
        }
        self.roll(now);
        if self.shown < VERBOSE_LINES_PER_SECOND {
            self.shown += 1;
            defmt::warn!(
                "t = {} s: I{=usize} ({=str}): I2C error in phase {=u8}: {}",
                defmt::Display2Format(&Clock(now)),
                k,
                place,
                phase.number(),
                defmt::Debug2Format(&fault)
            );
        } else {
            self.hidden += 1;
        }
    }

    /// Start a new one-second window if the current one is over. Call once
    /// per round, so the "more" line is not held back until the next error.
    fn roll(&mut self, now: Instant) {
        if now.saturating_duration_since(self.window_start) >= Duration::from_secs(1) {
            self.flush();
            self.window_start = now;
            self.shown = 0;
        }
    }

    /// Print the "more" line for the errors that were not shown.
    fn flush(&mut self) {
        if self.hidden != 0 {
            defmt::warn!(
                "... and {=u32} more I2C errors not shown (at most {=u32} lines per second)",
                self.hidden,
                VERBOSE_LINES_PER_SECOND
            );
            self.hidden = 0;
        }
    }
}

#[embassy_executor::main]
async fn main(_spawner: Spawner) {
    let Board {
        i2c1: mut port,
        mut led2,
        button,
        ..
    } = Board::init();

    let mut report = Report::begin("T05", "odr and saturation");
    note!("I2C1 at {} Hz", board::I2C1_HZ);
    if VERBOSE {
        note!(
            "verbose: every I2C error is printed when it happens, at most {} lines per second",
            VERBOSE_LINES_PER_SECOND
        );
    }

    let mut array = imu::bring_up(&mut port).await;
    check!(
        report,
        array.ready_count() == SENSORS,
        "{} of {} sensors configured",
        array.ready_count(),
        SENSORS
    );
    if array.ready_count() == 0 {
        let verdict = report.finish();
        report::idle_blink(&mut led2, verdict).await
    }

    let threshold_lsb = TRIGGER_MG * LSB_PER_G / 1000.0;
    let mut rates = [RateMeter::new(); SENSORS];
    let mut baselines = [Baseline::new(); SENSORS];
    let mut sensors = [SensorState::new(); SENSORS];
    for (k, s) in sensors.iter_mut().enumerate() {
        s.present = array.is_ready(k);
    }
    let mut error_log = ErrorLog::new();
    let mut phase = Phase::Still;
    let mut flushed = false;
    let mut started = Instant::now();
    let mut recoveries = 0u32;

    // Phase 2 state.
    let mut event: Option<(Peaks, Instant)> = None;
    let mut hold_until = Instant::MIN;
    let mut knocks = 0u32;
    let mut saturated_knocks = 0u32;
    // (peak |a| in LSB, sensor, knock number)
    let mut worst: Option<(f32, usize, u32)> = None;
    let mut reinit_cursor = 0usize;

    note!(
        "phase 1: measuring the frame rate for {} s, do not touch the plate",
        STILL_PHASE.as_secs()
    );

    'run: loop {
        {
            let mut i2c = TimeoutI2c::new(port.bus());
            if !flushed {
                if let Err((k, fault)) = array.flush_all(&mut i2c).await {
                    note!("I{}: FIFO flush failed: {:?}", k, fault);
                }
                flushed = true;
                started = Instant::now();
            }
            let started_us = started.as_micros();
            let mut ticker = Ticker::every(ROUND_PERIOD);
            loop {
                ticker.next().await;

                match phase {
                    Phase::Still if started.elapsed() >= STILL_PHASE => {
                        for (k, meter) in rates.iter().enumerate() {
                            if !array.is_ready(k) {
                                continue;
                            }
                            let hz = meter.rate_hz().unwrap_or(0.0);
                            let in_range = check!(
                                report,
                                rate::within_percent(
                                    hz,
                                    bmi160::ODR_HZ as f32,
                                    RATE_TOLERANCE_PERCENT
                                ),
                                "I{}: {:.1} frames/s ({} frames in {} ms; expected 400 +-{} %)",
                                k,
                                hz,
                                meter.frames(),
                                meter.span_us() / 1000,
                                RATE_TOLERANCE_PERCENT
                            );
                            if !in_range {
                                // A timeout here is caught by the next round.
                                let _ = array.log_diagnostics(&mut i2c, k).await;
                            }
                        }
                        phase = Phase::Knocks;
                        led2.set_high();
                        note!(
                            "phase 2: knock hard next to each module; press the user button to finish"
                        );
                    }
                    Phase::Knocks if button.is_low() => {
                        // A sensor that answers but is silent now: ask the
                        // chip why, for the FAIL line below.
                        let end_us = Instant::now().as_micros();
                        for (k, s) in sensors.iter().enumerate() {
                            if s.present
                                && s.answering
                                && s.silence.silent_for(end_us, started_us).is_some()
                                && let Err(fault) = array.log_diagnostics(&mut i2c, k).await
                                && fault.is_timeout()
                            {
                                break;
                            }
                        }
                        array.park(&mut i2c).await;
                        break 'run;
                    }
                    _ => {}
                }

                // 1. Read every sensor that is in the readout.
                let mut seen = Peaks::new();
                let mut failed: [Option<Fault>; SENSORS] = [None; SENSORS];
                let round = array
                    .drain_round(&mut i2c, |k, result| match result {
                        Ok(drain) => {
                            let s = &mut sensors[k];
                            s.errors.record_ok();
                            let n = drain.frames.len() as u32;
                            rates[k].burst(drain.at.as_micros(), n);
                            // An answer with an empty FIFO is not data.
                            if n != 0 {
                                s.silence.frames(drain.at.as_micros());
                            }
                            // Start-up samples after a re-initialisation.
                            if drain.at < s.settle_until {
                                return;
                            }
                            for sample in drain.frames {
                                let dynamic = baselines[k].track(sample, threshold_lsb);
                                seen.dynamic = seen.dynamic.max(dynamic);
                                let axis = sample
                                    .to_array()
                                    .into_iter()
                                    .map(|axis| i32::from(axis).abs())
                                    .max()
                                    .unwrap_or(0);
                                seen.frame(k, sample.magnitude(), axis);
                            }
                        }
                        Err(fault) => {
                            sensors[k].errors.record(fault.class());
                            failed[k] = Some(fault);
                        }
                    })
                    .await;
                let now = Instant::now();
                for (k, fault) in failed.iter().enumerate() {
                    if let Some(fault) = fault {
                        error_log.error(now, phase, k, imu::place(&array, k), *fault);
                    }
                }
                error_log.roll(now);
                // A silent sensor that delivers frames again without having
                // been re-initialised: the episode is over.
                for (k, s) in sensors.iter_mut().enumerate() {
                    if let Some(silent_us) = s.silence.resumed() {
                        s.answering = true;
                        note!(
                            "t = {} s: I{}: delivers frames again after {} s, without a re-initialisation",
                            Clock(now),
                            k,
                            Secs(silent_us)
                        );
                    }
                }

                // 2. Knock detection and the knock line.
                if phase == Phase::Knocks {
                    match &mut event {
                        Some((peaks, end)) => {
                            peaks.merge(&seen);
                            if now >= *end {
                                knocks += 1;
                                let mut line: String<160> = String::new();
                                let mut saturated = false;
                                for k in (0..SENSORS).filter(|k| sensors[*k].present) {
                                    // 9 x " I8 16.00" fits easily in 160 bytes.
                                    let Some(peak) = peaks.sensor[k] else {
                                        // No frames in the window: not a
                                        // measurement of 0 g.
                                        let _ = write!(line, " I{} {:>4}", k, "--");
                                        continue;
                                    };
                                    let _ =
                                        write!(line, " I{} {:.2}", k, peak.magnitude / LSB_PER_G);
                                    if worst.is_none_or(|(w, _, _)| peak.magnitude > w) {
                                        worst = Some((peak.magnitude, k, knocks));
                                    }
                                    if peak.axis >= SATURATION_LSB {
                                        saturated = true;
                                        defmt::warn!(
                                            "knock {=u32}: I{=usize} SATURATED: an axis reached {=f32} g",
                                            knocks,
                                            k,
                                            peak.axis as f32 / LSB_PER_G
                                        );
                                    }
                                }
                                if saturated {
                                    saturated_knocks += 1;
                                }
                                note!("knock {}: peak |a| in g:{}", knocks, line);
                                event = None;
                            }
                        }
                        None if now >= hold_until && seen.dynamic > threshold_lsb => {
                            event = Some((seen, now + EVENT_WINDOW));
                            hold_until = now + REFRACTORY;
                        }
                        None => {}
                    }
                }

                // 3. Service at most one sensor that has gone silent: only in
                //    phase 2 (phase 1 measures the rate) and not while a
                //    knock's window is open (the 42 ms would stretch it).
                let mut hung = round.aborted.is_some();
                // A readout that hung the bus: that sensor leaves the
                // readout now (no bus traffic here, the bus is stuck). The
                // error itself was counted and printed above.
                if phase == Phase::Knocks
                    && let Some(k) = round.aborted.map(usize::from)
                    && let Some(fault) = failed[k]
                {
                    let place = imu::place(&array, k);
                    sensors[k].silence.schedule(now, started_us);
                    array.set_ready(k, false);
                    sensors[k].no_answer(k, place, now, fault, false, &mut error_log);
                }
                if phase == Phase::Knocks && event.is_none() && !hung {
                    let due = (0..SENSORS)
                        .map(|i| (reinit_cursor + i) % SENSORS)
                        .find(|&k| sensors[k].present && sensors[k].silence.due(now, started_us));
                    if let Some(k) = due {
                        reinit_cursor = (k + 1) % SENSORS;
                        let place = imu::place(&array, k);
                        let s = &mut sensors[k];
                        // Does it answer? A new episode starts with the
                        // chip's registers before the reset (which also
                        // tells); a sensor already reported as not answering
                        // is probed quietly.
                        let new_episode = s.silence.schedule(now, started_us);
                        let answer = if new_episode {
                            array.log_diagnostics(&mut i2c, k).await
                        } else if !s.answering {
                            array.probe(&mut i2c, k).await
                        } else {
                            Ok(())
                        };
                        match answer {
                            Err(fault) => {
                                array.set_ready(k, false);
                                hung =
                                    s.no_answer(k, place, now, fault, new_episode, &mut error_log);
                            }
                            Ok(()) => {
                                s.answering = true;
                                let (silent_us, attempt) = s.silence.attempt(now.as_micros());
                                note!(
                                    "t = {} s: I{} ({}): silent {} s, re-initialising (attempt {})",
                                    Clock(now),
                                    k,
                                    place,
                                    Secs(silent_us),
                                    attempt
                                );
                                // About 42 ms, or up to about 42 ms + 2 x
                                // `I2C1_TIMEOUT` if a transfer hangs.
                                match array.init_sensor(&mut i2c, k).await {
                                    Ok(()) => {
                                        let back = Instant::now();
                                        let silent_us = s.silence.reinitialised(back.as_micros());
                                        // The chip starts up again: let it
                                        // settle, then prime the baseline
                                        // from its first frame.
                                        baselines[k] = Baseline::new();
                                        s.settle_until = back + SETTLE;
                                        note!(
                                            "t = {} s: I{}: back in service after {} s",
                                            Clock(back),
                                            k,
                                            Secs(silent_us)
                                        );
                                    }
                                    // It answers but a check failed (its DIAG
                                    // line was logged by `init_sensor`, which
                                    // also took it out of the readout). The
                                    // episode stays open; the next attempt is
                                    // due after the back-off.
                                    Err(fault) if fault.answered() => {
                                        defmt::warn!(
                                            "t = {} s: I{=usize}: re-initialisation failed ({}); next attempt in {=u64} ms",
                                            defmt::Display2Format(&Clock(now)),
                                            k,
                                            defmt::Debug2Format(&fault),
                                            REINIT_BACKOFF.as_millis()
                                        );
                                    }
                                    // It stopped answering half-way
                                    // (`init_sensor` took it out of the
                                    // readout).
                                    Err(fault) => {
                                        hung =
                                            s.no_answer(k, place, now, fault, true, &mut error_log);
                                    }
                                }
                            }
                        }
                    }
                }

                if hung {
                    break;
                }
            }
        } // the bus is dropped here

        recoveries += 1;
        let state = port.recover().await;
        note!("bus recovery {}: {:?}", recoveries, state);
        if recoveries > MAX_RECOVERIES {
            fail!(
                report,
                "run abandoned after {} bus recoveries: the bus kept hanging",
                recoveries
            );
            break;
        }
    }
    led2.set_low();
    error_log.flush();

    let end_us = Instant::now().as_micros();
    let started_us = started.as_micros();
    if phase == Phase::Still {
        fail!(report, "phase 1 did not finish");
    } else {
        check!(report, knocks > 0, "{} knocks detected", knocks);
        check!(
            report,
            saturated_knocks == 0,
            "{} of {} knocks saturated an axis (>= 15.5 g)",
            saturated_knocks,
            knocks
        );
        if let Some((magnitude, k, knock)) = worst {
            note!(
                "worst peak: {:.2} g on I{} (knock {}); full scale is 16 g per axis",
                magnitude / LSB_PER_G,
                k,
                knock
            );
        }
    }

    // I2C errors: per sensor, then the total. They do not fail the test.
    let mut i2c_errors = 0u32;
    for (k, s) in sensors.iter().enumerate() {
        let errors = s.errors.errors();
        i2c_errors = i2c_errors.saturating_add(errors);
        if errors != 0 {
            note!(
                "I{} ({}): {} I2C errors ({} NACK, {} timeout, {} other)",
                k,
                imu::place(&array, k),
                errors,
                s.errors.nack,
                s.errors.timeout,
                s.errors.wrong_chip_id.saturating_add(s.errors.other)
            );
        }
    }
    if i2c_errors != 0 || recoveries != 0 {
        note!(
            "{} I2C errors, {} bus recoveries during the run",
            i2c_errors,
            recoveries
        );
    }
    // Sensors that fell silent. Printed even when every re-initialisation
    // worked, because that alone does not fail the test.
    let mut fell_silent = false;
    for (k, s) in sensors.iter().enumerate() {
        if s.silence.episodes() != 0 {
            fell_silent = true;
            let open_us = s.silence.silent_for(end_us, started_us).unwrap_or(0);
            note!(
                "I{} ({}): fell silent {} times; {} re-initialisation attempts, {} put it back in service; longest silent time {} ms",
                k,
                imu::place(&array, k),
                s.silence.episodes(),
                s.silence.attempts(),
                s.silence.reinits(),
                s.silence.longest_us().max(open_us) / 1000
            );
        }
    }
    if i2c_errors != 0 || fell_silent {
        note!(
            "I2C errors or a silent sensor during knocking point to that sensor's connector: seat or solder it. The errors do not fail this test (t03 and t04 judge the bus)"
        );
    }

    // Verdict on the sensors themselves: delivering frames at the end?
    let mut lost = 0u32;
    for (k, s) in sensors.iter().enumerate() {
        if !s.present {
            continue;
        }
        let silent = s.silence.silent_for(end_us, started_us);
        match (s.answering, silent) {
            (true, None) => continue,
            (true, Some(since_us)) => fail!(
                report,
                "I{} ({}): answers but delivered no frames for the last {} ms ({} re-initialisation attempts did not bring it back), see its DIAG line",
                k,
                imu::place(&array, k),
                since_us / 1000,
                s.silence.episode_attempts()
            ),
            // Also within the first second after a readout that hung the bus.
            (false, _) => fail!(
                report,
                "I{} ({}): not answering at the end: check its connector and wires",
                k,
                imu::place(&array, k)
            ),
        }
        lost += 1;
    }
    if lost == 0 {
        pass!(
            report,
            "no sensor silent or not answering at the end ({} re-initialised during the run)",
            sensors.iter().map(|s| s.silence.reinits()).sum::<u32>()
        );
    }

    let verdict = report.finish();
    report::idle_blink(&mut led2, verdict).await
}
