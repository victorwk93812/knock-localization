//! T13: soak with unplug / replug recovery.
//!
//! Wiring: the full array. Acquisition runs as in T4 (all FIFOs drained every
//! 20 ms) for 30 minutes. **During the run, unplug one sensor's cable for a
//! few seconds and plug it back in; repeat with other sensors (and, if you
//! like, the multiplexer's own SDA/SCL). Have every sensor plugged in again
//! before the end.**
//!
//! What the firmware does:
//!
//! - A sensor whose readout fails is logged ("I3 stopped answering"), taken
//!   out of the round-robin and probed every 500 ms (CHIP_ID through its
//!   channel; every 2 s after a probe that hung the bus). The other sensors
//!   keep being read.
//! - When it answers again it is re-initialised (soft reset + configuration)
//!   and put back; the outage duration is logged.
//! - A sensor that still answers but has delivered no frames for more than
//!   1 s (`SILENT_LIMIT`) is "silent": typically the chip has reset itself
//!   after a supply dip and is back in its power-on state (accelerometer
//!   suspended, FIFO off). Its registers are logged once per episode (`DIAG`
//!   line), then it is re-initialised the same way as at start-up
//!   (`ImuArray::init_sensor`: soft reset, configuration with read-back,
//!   FIFO-fill check). If that fails while the sensor still answers, it is
//!   not read (its configuration is not the one the frames are decoded with)
//!   and the re-initialisation is tried again once per second
//!   (`REINIT_BACKOFF`) until it works or the sensor stops answering, which
//!   turns the episode into an ordinary outage.
//! - At most one sensor is probed or re-initialised per 20 ms round. One
//!   re-initialisation keeps the loop busy for about 42 ms (10 ms after the
//!   soft reset, 5 ms accelerometer start-up, 25 ms FIFO-fill wait, 14 short
//!   transfers), so the other sensors are next read about 46 ms after their
//!   previous readout instead of 20 ms: about 19 frames in a FIFO that holds
//!   170 (425 ms at 400 Hz). That round shows up in "longest gap". If a
//!   transfer of the re-initialisation hangs, the HAL gives up after
//!   `board::I2C1_TIMEOUT` (100 ms; 250 ms at 100 kHz) and the attempt ends
//!   there: at most about 150 ms (300 ms at 100 kHz), still inside the FIFO
//!   and far inside the watchdog time.
//! - A transfer that times out means the bus is stuck: the round stops there
//!   (one time limit, not one per sensor), the bus is dropped,
//!   `port.recover()` sends 9 SCL pulses + STOP, a new bus is built and the
//!   acquisition continues. The sensor whose transfer hung is treated like
//!   one that stopped answering.
//! - The independent watchdog (IWDG, 2 s) is fed once per round, before a
//!   re-initialisation and after a bus recovery; `WORST_ROUND` is the
//!   longest time between two feeds. If the firmware ever hangs, the MCU
//!   resets, the test starts again and its banner is followed by "reset by
//!   watchdog", which fails the test.
//!
//! Reported: outages and recoveries per sensor, longest outage, re-init
//! failures, bus recoveries, the longest gap between two successful
//! readouts of any sensor while it was healthy (20 ms nominal), and per
//! sensor the number of re-initialisations after falling silent and the
//! longest silent time.
//!
//! Pass: not reset by the watchdog; every sensor that answered again was
//! re-initialised successfully; all sensors healthy at the end, and every
//! healthy sensor delivered frames within the last second of the run.
//! A sensor that is still silent at the end (no re-initialisation brought it
//! back) fails the test, with a `DIAG` line showing its registers. A silent
//! sensor that was re-initialised successfully does not fail the test, but it
//! is reported: if nobody pulled a wire, it points to that module's supply.
//!
//! Limits (the multiplexer's RESET pin is not wired):
//!
//! - Recovery pulses only reach the trunk and the multiplexer channel that is
//!   selected at that moment. That is the channel of the sensor being read
//!   when the bus hung (see the mux policy in `knock_bench::imu`), so the
//!   sensor that caused the hang is the one that gets the pulses. A sensor on
//!   another channel cannot hold the trunk, as it is disconnected from it.
//! - If a channel sensor keeps SDA low even after the pulses, the trunk stays
//!   blocked, because the multiplexer cannot be told to drop the channel over
//!   a blocked bus. Every sensor is then reported down until the line is
//!   released (unplug that sensor) or the array is power-cycled.
//! - If the multiplexer itself locks up, only a power cycle helps.
//! - The watchdog keeps running when a debugger halts the core; a breakpoint
//!   longer than 2 s resets the MCU.
//!
//! Build with `--features knock-bench/quick` for a 10 s smoke run. Ends with
//! the RESULT line, then LED2 blinks slowly on PASS and fast on FAIL.

#![no_std]
#![no_main]

use embassy_executor::Spawner;
use embassy_time::{Duration, Instant, Ticker, Timer};
use knock_bench::board::{self, Board};
use knock_bench::bus::{self, TimeoutI2c};
use knock_bench::drivers::health::{ErrorCounters, GapTracker, OutageTracker};
use knock_bench::imu::{self, Fault, REINIT_BACKOFF, ROUND_PERIOD, SENSORS, Secs, Silence};
use knock_bench::report::{self, Report};
use knock_bench::{check, fail, note, row};

/// Length of the run.
const DURATION: Duration = if cfg!(feature = "quick") {
    Duration::from_secs(10)
} else {
    Duration::from_secs(30 * 60)
};
/// Interval between summary lines.
const SUMMARY_EVERY: Duration = if cfg!(feature = "quick") {
    Duration::from_secs(5)
} else {
    Duration::from_secs(60)
};
/// Watchdog timeout. Must exceed [`WORST_ROUND`]; checked below.
const WATCHDOG_TIMEOUT: Duration = Duration::from_secs(2);
/// Upper bound of the time between two `watchdog.pet()` calls, with
/// T = `board::I2C1_TIMEOUT`:
///
/// ```text
///   9 x T/2    a round in which all nine FIFOs are full and none hangs
///              (a transfer that works takes at most T/2: `imu.rs` checks
///              that for the nominal burst; expected 28 of 50 ms at 400 kHz
///              and 97 of 125 ms at 100 kHz)
/// + 50 ms      probe and re-initialisation of one sensor (about 43 ms), bus
///              recovery (2.3 ms)
/// + 2 x T      the re-initialisation's last transfer hangs; twice, for a
///              NACK that the HAL reports only after the whole time limit
///              followed by the timeout itself
/// = 6.5 T + 50 ms = 700 ms at 400 kHz, 1675 ms at 100 kHz
/// ```
///
/// A round that hangs is shorter: it stops at the first timeout (at most
/// 8 x T/2 + 2 T). The IWDG runs from the LSI oscillator, which may be
/// several percent fast; 1675 ms leaves 16 % for that.
const WORST_ROUND: Duration =
    Duration::from_micros(13 * board::I2C1_TIMEOUT.as_micros() / 2 + 50_000);
const _: () = assert!(WORST_ROUND.as_micros() * 100 <= WATCHDOG_TIMEOUT.as_micros() * 85);
/// How often a sensor that is down is probed.
const PROBE_INTERVAL: Duration = Duration::from_millis(500);
/// Probe interval after a probe that hung the bus.
const PROBE_BACKOFF: Duration = Duration::from_secs(2);
/// Transfer timeout while probing a sensor that is down, so a dead branch
/// costs the healthy sensors as little time as possible.
///
/// Only effective on a bus whose transfers wait (DMA). With I2C1's blocking
/// transfers the wrapper's timer cannot fire and a probe that hangs costs
/// `board::I2C1_TIMEOUT` like any other transfer; [`PROBE_BACKOFF`] is what
/// keeps a dead branch cheap then.
const PROBE_TIMEOUT: Duration = Duration::from_millis(20);

/// What is tracked per sensor.
#[derive(Clone, Copy)]
struct SensorState {
    errors: ErrorCounters,
    outage: OutageTracker,
    gap: GapTracker,
    next_probe: Instant,
    /// Frames received over the whole run.
    frames: u64,
    /// Silent episodes ("answers but delivers no frames": `imu::SILENT_LIMIT`,
    /// `imu::REINIT_BACKOFF`) and the re-initialisations that answer them.
    silence: Silence,
}

impl SensorState {
    const fn new() -> Self {
        Self {
            errors: ErrorCounters::new(),
            outage: OutageTracker::new(),
            gap: GapTracker::new(),
            next_probe: Instant::MIN,
            frames: 0,
            silence: Silence::new(),
        }
    }
}

#[embassy_executor::main]
async fn main(_spawner: Spawner) {
    let Board {
        i2c1: mut port,
        mut led2,
        iwdg,
        ..
    } = Board::init();
    let watchdog_reset = imu::take_watchdog_reset_flag();

    let mut report = Report::begin("T13", "soak and recovery");
    if watchdog_reset {
        fail!(
            report,
            "reset by watchdog: the previous run hung for more than {} ms; the test has restarted",
            WATCHDOG_TIMEOUT.as_millis()
        );
    } else {
        note!("normal start (not a watchdog reset)");
    }
    note!(
        "I2C1 at {} Hz; {} s run; unplug and replug sensor cables now and then; watchdog {} ms",
        board::I2C1_HZ,
        DURATION.as_secs(),
        WATCHDOG_TIMEOUT.as_millis()
    );

    let mut array = imu::bring_up(&mut port).await;
    check!(
        report,
        array.ready_count() == SENSORS,
        "{} of {} sensors configured at the start",
        array.ready_count(),
        SENSORS
    );

    // From here on the firmware must feed the watchdog, also while idling.
    let mut watchdog = imu::start_watchdog(iwdg, WATCHDOG_TIMEOUT);

    let started = Instant::now();
    let started_us = started.as_micros();
    let mut sensors = [SensorState::new(); SENSORS];
    // Sensors missing at the start are in an outage from the beginning, so
    // plugging one in later is handled like any other recovery.
    for (k, s) in sensors.iter_mut().enumerate() {
        if !array.is_ready(k) {
            s.outage.fail(started.as_micros());
        }
    }
    let mut reinit_failures = 0u32;
    let mut bus_recoveries = 0u32;
    let mut bus_still_stuck = 0u32;
    let mut next_summary = SUMMARY_EVERY;
    let mut probe_cursor = 0usize;
    let mut reinit_cursor = 0usize;

    'run: loop {
        {
            let mut i2c = TimeoutI2c::new(port.bus());
            let mut ticker = Ticker::every(ROUND_PERIOD);
            loop {
                ticker.next().await;
                watchdog.pet();
                let elapsed = started.elapsed();
                if elapsed >= DURATION {
                    array.park(&mut i2c).await;
                    break 'run;
                }

                // 1. Read every healthy sensor.
                let mut failed: [Option<Fault>; SENSORS] = [None; SENSORS];
                let round = array
                    .drain_round(&mut i2c, |k, result| match result {
                        Ok(drain) => {
                            sensors[k].errors.record_ok();
                            // An answer with an empty FIFO is not data.
                            let n = drain.frames.len() as u64;
                            if n != 0 {
                                let at_us = drain.at.as_micros();
                                sensors[k].frames += n;
                                sensors[k].silence.frames(at_us);
                                sensors[k].gap.data(at_us);
                            }
                        }
                        Err(fault) => {
                            sensors[k].errors.record(fault.class());
                            failed[k] = Some(fault);
                        }
                    })
                    .await;
                let now = Instant::now();
                // A silent sensor that delivers frames again without having
                // been re-initialised: the episode is over.
                for (k, s) in sensors.iter_mut().enumerate() {
                    if let Some(silent_us) = s.silence.resumed() {
                        note!(
                            "t = {} s: I{}: delivers frames again after {} s, without a re-initialisation",
                            elapsed.as_secs(),
                            k,
                            Secs(silent_us)
                        );
                    }
                }
                for (k, fault) in failed.iter().enumerate() {
                    let Some(fault) = fault else { continue };
                    array.set_ready(k, false);
                    sensors[k].gap.reset();
                    // No longer "answers but silent": from here on an outage.
                    sensors[k].silence.end(now.as_micros());
                    sensors[k].next_probe = now + PROBE_INTERVAL;
                    if sensors[k].outage.fail(now.as_micros()) {
                        defmt::warn!(
                            "t = {=u64} s: I{=usize} stopped answering ({}); the others keep running",
                            elapsed.as_secs(),
                            k,
                            defmt::Debug2Format(fault)
                        );
                    }
                }
                let mut hung = round.aborted.is_some();

                // 2. Probe at most one sensor that is down.
                let mut serviced = false;
                if !hung {
                    let due = (0..SENSORS)
                        .map(|i| (probe_cursor + i) % SENSORS)
                        .find(|&k| sensors[k].outage.is_down() && now >= sensors[k].next_probe);
                    if let Some(k) = due {
                        serviced = true;
                        probe_cursor = (k + 1) % SENSORS;
                        sensors[k].next_probe = now + PROBE_INTERVAL;
                        i2c.set_timeout(PROBE_TIMEOUT);
                        let probed = array.probe(&mut i2c, k).await;
                        i2c.set_timeout(bus::DEFAULT_TIMEOUT);
                        match probed {
                            Ok(()) => match array.init_sensor(&mut i2c, k).await {
                                Ok(()) => {
                                    let back = Instant::now().as_micros();
                                    let outage_us = sensors[k].outage.recover(back).unwrap_or(0);
                                    // `init_sensor` has just seen the FIFO fill.
                                    sensors[k].silence.frames(back);
                                    note!(
                                        "t = {} s: I{} answers again and is re-initialised; outage lasted {} ms",
                                        elapsed.as_secs(),
                                        k,
                                        outage_us / 1000
                                    );
                                }
                                Err(fault) => {
                                    reinit_failures += 1;
                                    hung = fault.is_timeout();
                                    if hung {
                                        sensors[k].next_probe = now + PROBE_BACKOFF;
                                    }
                                    defmt::warn!(
                                        "t = {=u64} s: I{=usize} answers but re-initialisation failed: {}",
                                        elapsed.as_secs(),
                                        k,
                                        defmt::Debug2Format(&fault)
                                    );
                                }
                            },
                            // Still unplugged: stay quiet.
                            Err(fault) => {
                                if fault.is_timeout() {
                                    hung = true;
                                    sensors[k].next_probe = now + PROBE_BACKOFF;
                                }
                            }
                        }
                    }
                }

                // 3. Re-initialise at most one sensor that answers but is
                //    silent, and only in a round without a probe, so one round
                //    never pays for both.
                if !hung && !serviced {
                    let now_us = now.as_micros();
                    let due = (0..SENSORS)
                        .map(|i| (reinit_cursor + i) % SENSORS)
                        .find(|&k| {
                            let s = &sensors[k];
                            // Being read, or waiting for another attempt.
                            (array.is_ready(k) || s.silence.is_open())
                                && !s.outage.is_down()
                                && s.silence.due(now, started_us)
                        });
                    if let Some(k) = due {
                        reinit_cursor = (k + 1) % SENSORS;
                        let s = &mut sensors[k];
                        if s.silence.schedule(now, started_us) {
                            // The silence is not a gap in a healthy sensor's data.
                            s.gap.reset();
                            // Once per episode: what the chip says before it
                            // is reset. A failure to read shows up below.
                            if let Err(fault) = array.log_diagnostics(&mut i2c, k).await {
                                hung = fault.is_timeout();
                            }
                        }
                        if !hung {
                            let (silent_us, attempt) = s.silence.attempt(now_us);
                            note!(
                                "t = {} s: I{} ({}): silent {} s, re-initialising (attempt {})",
                                elapsed.as_secs(),
                                k,
                                imu::place(&array, k),
                                Secs(silent_us),
                                attempt
                            );
                            // The attempt takes about 42 ms, or up to about
                            // 42 ms + 2 x `I2C1_TIMEOUT` if a transfer hangs;
                            // start it with a full watchdog period.
                            watchdog.pet();
                            match array.init_sensor(&mut i2c, k).await {
                                Ok(()) => {
                                    let back = Instant::now().as_micros();
                                    // `init_sensor` has just seen the FIFO fill.
                                    let silent_us = s.silence.reinitialised(back);
                                    note!(
                                        "t = {} s: I{}: back in service after {} s",
                                        elapsed.as_secs(),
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
                                        "t = {=u64} s: I{=usize}: re-initialisation failed ({}); next attempt in {=u64} ms",
                                        elapsed.as_secs(),
                                        k,
                                        defmt::Debug2Format(&fault),
                                        REINIT_BACKOFF.as_millis()
                                    );
                                }
                                // It no longer answers: an outage from here
                                // on, handled by the probe above.
                                Err(fault) => {
                                    hung = fault.is_timeout();
                                    s.errors.record(fault.class());
                                    s.silence.end(now_us);
                                    s.next_probe = now + PROBE_INTERVAL;
                                    if s.outage.fail(now_us) {
                                        defmt::warn!(
                                            "t = {=u64} s: I{=usize} stopped answering during re-initialisation ({}); the others keep running",
                                            elapsed.as_secs(),
                                            k,
                                            defmt::Debug2Format(&fault)
                                        );
                                    }
                                }
                            }
                        }
                    }
                }

                if elapsed >= next_summary {
                    next_summary += SUMMARY_EVERY;
                    led2.toggle();
                    let down = sensors.iter().filter(|s| s.outage.is_down()).count();
                    let silent = sensors.iter().filter(|s| s.silence.is_open()).count();
                    note!(
                        "t = {} s: {} sensors down, {} outages, {} recovered, {} bus recoveries; {} silent, {} re-initialised after falling silent",
                        elapsed.as_secs(),
                        down,
                        sensors.iter().map(|s| s.outage.outages()).sum::<u32>(),
                        sensors.iter().map(|s| s.outage.recoveries()).sum::<u32>(),
                        bus_recoveries,
                        silent,
                        sensors.iter().map(|s| s.silence.reinits()).sum::<u32>()
                    );
                }
                if hung {
                    break;
                }
            }
        } // the bus is dropped here

        bus_recoveries += 1;
        let state = port.recover().await;
        if !state.is_idle() {
            bus_still_stuck += 1;
        }
        // Log the first few in full; a permanently stuck bus would flood the log.
        if bus_recoveries <= 20 {
            note!(
                "t = {} s: bus hung; recovery {}: {:?}",
                started.elapsed().as_secs(),
                bus_recoveries,
                state
            );
        }
        watchdog.pet();
    }
    led2.set_low();
    watchdog.pet();

    let end_us = Instant::now().as_micros();
    // For a sensor that is not in an outage: how long it has been delivering
    // no frames, if that is longer than `SILENT_LIMIT`.
    let silent_us = |s: &SensorState| {
        if s.outage.is_down() {
            return None;
        }
        s.silence.silent_for(end_us, started_us)
    };
    // Longest silent time of a sensor, the silence still open included.
    let longest_silent_us = |s: &SensorState| s.silence.longest_us().max(silent_us(s).unwrap_or(0));
    row!(
        "sensor | outages | recovered | longest outage ms | longest gap ms | read errors |   frames | re-inits | longest silent ms | state"
    );
    for (k, s) in sensors.iter().enumerate() {
        row!(
            "   I{}  | {:>7} | {:>9} | {:>17} | {:>14} | {:>11} | {:>8} | {:>8} | {:>17} | {}",
            k,
            s.outage.outages(),
            s.outage.recoveries(),
            s.outage.longest_outage_us() / 1000,
            s.gap.longest_us() / 1000,
            s.errors.errors(),
            s.frames,
            s.silence.reinits(),
            longest_silent_us(s) / 1000,
            match (s.outage.open_outage_us(end_us), silent_us(s)) {
                (Some(_), _) => "DOWN",
                (None, Some(_)) => "NO FRAMES",
                (None, None) => "ok",
            }
        );
    }
    // A sensor that answers but delivers nothing: ask the chip why.
    if sensors.iter().any(|s| silent_us(s).is_some()) {
        let mut i2c = TimeoutI2c::new(port.bus());
        for (k, s) in sensors.iter().enumerate() {
            if silent_us(s).is_some() {
                watchdog.pet();
                if let Err(fault) = array.log_diagnostics(&mut i2c, k).await
                    && fault.is_timeout()
                {
                    break;
                }
            }
        }
        array.park(&mut i2c).await;
        watchdog.pet();
    }
    let outages: u32 = sensors.iter().map(|s| s.outage.outages()).sum();
    let recovered: u32 = sensors.iter().map(|s| s.outage.recoveries()).sum();
    let longest_gap_us = sensors
        .iter()
        .map(|s| s.gap.longest_us())
        .max()
        .unwrap_or(0);
    let longest_outage_us = sensors
        .iter()
        .map(|s| s.outage.longest_outage_us())
        .max()
        .unwrap_or(0);
    note!(
        "{} outages, {} recovered, longest finished outage {} ms",
        outages,
        recovered,
        longest_outage_us / 1000
    );
    note!(
        "longest gap in a healthy sensor's data: {} ms (nominal {} ms)",
        longest_gap_us / 1000,
        ROUND_PERIOD.as_millis()
    );
    note!(
        "{} bus recoveries, {} of them left the bus stuck",
        bus_recoveries,
        bus_still_stuck
    );
    if outages == 0 {
        note!("no outage was seen: unplug and replug a sensor during the run to exercise recovery");
    }
    // Sensors that answered but fell silent. Printed even when every
    // re-initialisation worked, because that alone does not fail the test.
    for (k, s) in sensors.iter().enumerate() {
        if s.silence.episodes() != 0 {
            note!(
                "I{} ({}): fell silent {} times; {} re-initialisation attempts, {} put it back in service; longest silent time {} ms",
                k,
                imu::place(&array, k),
                s.silence.episodes(),
                s.silence.attempts(),
                s.silence.reinits(),
                longest_silent_us(s) / 1000
            );
        }
    }
    if sensors.iter().any(|s| s.silence.episodes() != 0) {
        note!(
            "a sensor that answers but stops delivering frames has usually reset itself: if no wire was pulled, check that module's supply (3V3 and GND wires, sockets)"
        );
    }

    check!(
        report,
        reinit_failures == 0,
        "{} re-initialisations failed after a sensor answered again",
        reinit_failures
    );
    for (k, s) in sensors.iter().enumerate() {
        if let Some(open_us) = s.outage.open_outage_us(end_us) {
            fail!(
                report,
                "I{} still down at the end (for {} ms): not plugged back in, or recovery did not work",
                k,
                open_us / 1000
            );
        } else if let Some(since_us) = silent_us(s) {
            fail!(
                report,
                "I{}: answers but delivered no frames for the last {} ms ({} frames in the whole run; {} re-initialisation attempts did not bring it back), see its DIAG line",
                k,
                since_us / 1000,
                s.frames,
                s.silence.episode_attempts()
            );
        }
    }
    let verdict = report.finish();
    // Like `report::idle_blink`, but the watchdog cannot be stopped and must
    // still be fed.
    let half_period = if verdict.is_pass() {
        report::BLINK_PASS
    } else {
        report::BLINK_FAIL
    };
    loop {
        led2.toggle();
        watchdog.pet();
        Timer::after(half_period).await;
    }
}
