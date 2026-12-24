# Firmware

Rust firmware for the knock-localization plate on the B-L475E-IOT01A Discovery
kit (STM32L475VG), built on [Embassy](https://embassy.dev).

| Crate | What it is |
|---|---|
| `knock-drivers` | `#![no_std]` sensor drivers and signal helpers. No HAL dependency; unit-tested on the host. |
| `knock-bench` | Board support, test-report helpers and the bench-test binaries (`src/bin/tNN_*.rs`). |
| `knock-app` | The application firmware, two binaries. `knock_live`: Benchmark 1 live (zone of each knock as `HIT` / `FEAT` lines on the virtual COM port), see [`docs/app/benchmark1.md`](../docs/app/benchmark1.md). `knock_collect`: collection mode (per knock the raw accelerometer windows of all nine sensors and the raw piezo window of all four discs, as `K` / `I` / `P` / `E` lines), see [`docs/app/collect.md`](../docs/app/collect.md). Both use the `knock-bench` library. |

Status: everything here compiles and the `knock-drivers` tests pass on the host.
**On hardware,** `t00` to `t06` and `t09` have run on the breadboard before
the plate was assembled, and `t02`, `t05`, `t06`, `t07`, `t09` and
`knock_live` on the assembled plate on 16 December 2026; the saved logs and what each is worth are listed in
[`docs/bench/results/README.md`](../docs/bench/results/README.md), the notes
in [`docs/bench/STATUS.md`](../docs/bench/STATUS.md). The early-RMS build of
`knock_live` ran on the plate on 17 December 2026, and the first version of
`knock_collect` on 18 December 2026: it triggered without a knock, because
reading the accelerometers disturbs the piezo samples (`t09` and `t10`, which
use the ADC alone, were clean on the plate the same evening). `t10` ran on
the plate on 18 December 2026, and `knock_collect` as it is now (the sensor
bus silent while it waits for a knock) in two short check sessions on 21
December 2026, without a knock that nobody made; see the notes on
`knock_collect` in `docs/bench/STATUS.md`. **Not run on hardware yet:**
`t13`, and T11 (`t10` with its long window).

## Build and test

Run from `firmware/`. The toolchain is pinned by `../rust-toolchain.toml`; the
default target (`thumbv7em-none-eabihf`) is set in `.cargo/config.toml`.

```sh
cargo build --release --bins                                    # all firmware binaries
cargo test -p knock-drivers --target x86_64-unknown-linux-gnu   # host unit tests
cargo clippy --release --bins -- -D warnings
cargo clippy -p knock-drivers --target x86_64-unknown-linux-gnu --all-targets -- -D warnings
cargo fmt --check
```

To see what the piezo trigger does with a recording (a t09 or t10 CSV saved
by `host/bench/capture.py`), replay it on the host. The test prints, per
window, where the trigger fires, and how many windows fire with the earlier
single-sample rule and with the present one:

```sh
PIEZO_REPLAY_CSV=../data/bench/<file>.csv cargo test -p knock-drivers \
    --target x86_64-unknown-linux-gnu replay_a_recording -- --ignored --nocapture
```

I2C1 runs at 400 kHz. To build for 100 kHz (the T3 fallback):

```sh
cargo build --release --bins --features knock-bench/i2c-100k
```

Other `knock-bench` features: `quick` shortens the long tests to about 10 s for
a first smoke run; `long-window` switches `t10_piezo_time` to the 500 ms
ring-down capture (T11); `verbose` makes `t05_odr_sat` print each I2C error
when it happens (time, sensor, phase, kind; at most 10 lines per second, the
rest summed up in one line).

Flashing uses the runner in `.cargo/config.toml`
(`cargo run --release --bin t00_board` → `probe-rs run --chip STM32L475VG`).
Logs come back over RTT through defmt at `info` level (`DEFMT_LOG` in the same
file).

## Application: `knock_live`

```sh
cargo run --release -p knock-app --bin knock_live                        # peak (default, the demo)
cargo run --release -p knock-app --bin knock_live --features early-rms   # early RMS
```

Benchmark 1 on the board: per knock, `HIT:<zone>` and a `FEAT` line on the
virtual COM port (921600 8N1); the log goes to RTT as for the tests. The
settings (trigger, guard ratio, gains, refractory time) are in
`knock-app/src/config.rs`; the line protocol, the latency budget and what to
check on the first run are in
[`docs/app/benchmark1.md`](../docs/app/benchmark1.md).

The zone feature is chosen when building, not by editing a file: the Cargo
feature `early-rms` of `knock-app` (off by default) takes the early RMS in
place of the peak, with its own guard ratio and gains. The start-up line
says which build is on the board (`feature=peak` or
`feature=early_rms samples=4`). To build both without flashing:

```sh
cargo build --release -p knock-app --bins
cargo build --release -p knock-app --bins --features early-rms
```

The other cargo features (`knock-bench/i2c-100k`, …) belong to `knock-bench`;
`knock_live` builds with them, but only `i2c-100k` changes it, and at 100 kHz
the bus is too slow for it.

## Application: `knock_collect`

```sh
cargo run --release -p knock-app --bin knock_collect
```

Collection mode for the Benchmark 2 dataset: per knock, `K:<n>,<src>,<t_ms>`,
the raw accelerometer rows `I:…` (20 per sensor), the raw piezo rows `P:…`
(1100) and `E:<n>,<imu_rows>,<piezo_rows>,<flags>` on the virtual COM port
(921600 8N1); `# ready` when it is armed (LED2 on). Run it on battery. The
piezo trigger is the master, and the sensor bus is silent while the firmware
waits for a knock: the accelerometer windows are read from the sensors'
FIFOs (header mode, overflowed) after the piezo window is complete; the
settings are in
`knock-app/src/collect/config.rs`, the line format, the timing budget and
what to check on the first run in
[`docs/app/collect.md`](../docs/app/collect.md). Code shared with
`knock_live` is in `knock-app/src/common.rs`.

## Bench tests

| Binary | Test | Wiring | Checks |
|---|---|---|---|
| `t00_board` | board bring-up | Discovery kit only | LED2, VCP banner + echo (921600 8N1), LSM6DSL WHO_AM_I and gravity; I2C1 scan and A0..A3 levels (informational) |
| `t01_chip_id` | T1 | one BMI160 module directly on I2C1 | address (SAO strap), CHIP_ID = 0xD1, configuration, 1 s of samples: mean, gravity 0.9–1.1 g, RMS noise. User button = next module (0–9); hold 2 s to finish |
| `t02_mux_scan` | T2 | TCA9548A + I0..I7 + I8 | mux at 0x70, per-channel readback / scan / CHIP_ID, 0x68 absent with all channels off, I8 at 0x69 |
| `t03_bus_soak` | T3 | full array | 1 000 000 transfers round-robin (mux select, CHIP_ID, 6 data bytes); per-sensor NACK / timeout / wrong-ID / other counters; pass = 0 errors. Also with `--features knock-bench/i2c-100k` |
| `t04_throughput` | T4 (load for T14) | full array; logic analyzer on Arduino D2 (PD14) optional | drain all FIFOs every 20 ms for 10 min: loop time min/avg/max, max FIFO level, overflows, I2C errors; frames per sensor within ±4 % of 400 Hz × time (0 frames fails), `DIAG` line for each sensor outside |
| `t05_odr_sat` | T5 | full array on the plate | 10 s still: frames/s per sensor within 400 ± 4 % (`DIAG` line for each sensor outside); then knock hard until the user button: peak \|a\| per sensor in g (`--` = no data in that knock's window), any axis ≥ 15.5 g flagged; a sensor that gives no frames for 1 s is re-initialised as in `t13`, and fails the test if it is still silent or not answering at the end; I2C errors per sensor at the end (reported, not a failure). With `--features knock-bench/verbose`: one line per I2C error as it happens |
| `t06_noise` | T6 | full array on the plate + onboard LSM6DSL | 60 s still: samples, mean / RMS per sensor and axis in mg; suggested trigger threshold = 5 × the median dynamic RMS, with the noisiest sensor's figure for comparison; sensors > 3× median flagged; CSV summary |
| `t07_capture` | T7, T8 | full array, or any subset (no mux: 0x68 and 0x69 on the trunk) | knock capture at 300 mg: −4…+15 samples per sensor as CSV (header repeated before every knock), peak A_i per sensor (`nan` = absent); user button ends the run. Absent sensors are skipped; a sensor that answers but is not usable, or is configured and delivers no frames, fails |
| `t13_recovery` | T13 | full array | 30 min acquisition while sensors are unplugged / replugged: outage log, re-init, bus recovery, IWDG watchdog; frames per sensor, a sensor that answers but gives no frames for 1 s is re-initialised, and fails the test if it is still silent at the end |

`t03`–`t07` and `t13` take `--features knock-bench/quick`, which shortens them
to about 10 s for a smoke run. They share `knock_bench::imu` (array bring-up
and round-robin FIFO readout).
| `t09_piezo_dc` | T9 | piezo front end on A0..A3 | 5 s idle: mean 1900 ± 150 counts (the running ADC loads the 100 kΩ bias), RMS < 8 counts, sample rate 100 kS/s ± 1 %; count and size of the one-sample spikes per channel (no verdict). Then knocks until the button (trigger: 60 counts for 3 samples in a row): min / max / peak, flat-top (clamp) and ADC-rail flags per channel, CSV of −1…+10 ms; all four channels must respond |
| `t10_piezo_time` | T10, T11 | piezo front end on A0..A3 | per knock (trigger: 60 counts for 3 samples in a row; time zero is the first of them): onset time per channel (8 σ for 3 samples in a row, skew-corrected), arrival order, Δt to the earliest, peaks; CSV of −1…+10 ms + `# knock <n> onsets_us,…`. With `--features knock-bench/long-window`: 500 ms peak-hold window and ring-down time per channel (`# knock <n> ringdown_us,…`) |

Every test prints the same report over defmt and then idles blinking LED2:
slowly (1 Hz) on PASS, fast (5 Hz) on FAIL.

```text
=== T02 mux scan ===
PASS: mux answers at 0x70
FAIL: ch3: nothing at 0x68: check this channel's SDA/SCL/power ...
INFO: verdict: failing channels: 3
RESULT: FAIL (1 failed)
```

## `knock-drivers`

The drivers do not own the bus. Each one is a small `Copy` handle holding the
I2C address, and every method takes `&mut impl embedded_hal_async::i2c::I2c`.
That is what lets nine BMI160s and the multiplexer share one bus without a
mutex.

| Module | Contents |
|---|---|
| `Accel` (crate root) | One raw sample `{ x, y, z: i16 }`; `from_le_bytes`, `to_array`, `magnitude`. |
| `bmi160` | `Bmi160::new(addr)`; `chip_id`, `check_chip_id`, `soft_reset`, `init_accel_fifo(i2c, delay)`, `check_fifo_fills(i2c, delay)`, `read_diagnostics` → `Diagnostics` (`Display` = one log line, `finding()`), `read_accel`, `fifo_len`, `read_fifo`, `read_fifo_frames`, `set_fifo_header_mode` (FIFO_CONFIG_1 ← 0x50, for `knock_collect`), `sensortime`, `flush_fifo`, `error_status`, `pmu_status`, `suspend_accel`; register constants in `bmi160::reg` / `bmi160::cmd`; `raw_to_mg_16g`, `sensortime_to_us`. |
| `tca9548a` | `Tca9548a::new(addr)`; `select(mask)`, `select_channel(k)`, `readback`, `disable_all`. |
| `lsm6dsl` | `Lsm6dsl::new(addr)`; `who_am_i`, `init_accel` (416 Hz, ±16 g), `read_accel`; `raw_to_mg_16g`. |
| `fifo` | `frames(&bytes)` iterates headerless 6-byte frames as `Accel`; `.remainder()` is the trailing partial frame. |
| `fifo_header` | `scan(&bytes)` looks through a header-mode FIFO readout (7-byte frames `0x84` + sample, skip frame `0x40`, over-read marker `0x80`) and returns the newest run of frames with nothing between them, for a FIFO that has overflowed: `Scan::frames()`, `continues()`, `follows_on()`, `is_plain()`, and the counts of skip frames, resyncs and dropped frames. |
| `repair` | `RepairTracker::new(limit, retry_us)`: when to set up a sensor again that answers but whose FIFO data are unusable. `readout(usable)` after every readout, `due(now_us)`, `set_up(now_us)`, `is_unusable()`; used by `knock_collect`. |
| `stats` | `mean`, `rms`, `std_dev`, `peak_abs`, `peak_abs_dev`, `magnitude`, `onset_index(samples, baseline_len, k_sigma)`; generic over `i16` and `f32` slices. |
| `scan` | `probe(i2c, addr)`, `scan(i2c)` (0x08–0x77), `scan_range`; result type `AddressSet`. |
| `recovery` | `recover_bus(scl, sda, delay, half_period_us)`: 9 SCL pulses + STOP on two open-drain pins; returns `BusState`. |
| `health` | `ErrorClass`, `ErrorCounters` (per-sensor NACK / timeout / wrong-ID / other), `OutageTracker` (healthy ↔ down state machine), `GapTracker`. |
| `rate` | `RateMeter` (frames/s from FIFO bursts), `expected_frames`, `within_percent`, `OverflowDetector` (FIFO level ≥ 1000 bytes or a readout gap longer than the FIFO holds). |
| `running` | Streaming statistics: `Accum`, `AccelAccum` (mean, RMS, dynamic RMS without storing samples), `MinMaxMean`, `median`. |
| `knock` | Knock capture: `SampleRing` (ring buffer with sample numbers and time anchor), `Baseline`, `Earliest`, `Refractory`, `extract_window`, `peak_dynamic`, `argmax`. |
| `zone` | Benchmark 1 decision: `apply_gains`, `classify(scaled, ratio)` → `Decision` (`Zone(k)` / `Uncertain { first, second }` / `NoSignal`), `saturated(window)` (an axis ≥ 15.5 g); the lines of the live protocol as `Display` types `Banner`, `Hit`, `Feat`, `SaturatedNote`, with their maximum lengths. |
| `collect` | Collection mode: the lines of the raw-window protocol as `Display` types (`Banner`, `Ready`, `Knock`, `ImuRow`, `PiezoRow`, `End` with `Flags`, the status lines `Status`, `Acquisition`, `Fifos`, `Timing`) with their maximum lengths; `StreamClock` (MCU time of a piezo frame, lateness of a read); `RateEstimate` (a sensor's sample period from frames counted between two readouts); `imu_window` (cut a window around a trigger time out of a `SampleRing`, with that sensor's period); `raw_to_mg`. |
| `piezo` | Four interleaved 12-bit channels: `frames`, `channel`, `deinterleave`, `IdleStats`, `SpikeCounter` (one-sample spikes), `Trigger` (per-channel baseline + threshold; fires on `TRIGGER_RUN` = 3 consecutive samples beyond it and reports the first, so one-sample spikes do not fire it; `scan` = `find` + `track` in one cheap pass), `Recorder` / `Window` (pre/post-trigger capture, optional peak-hold decimation after a 3-point median; `extend_waiting` takes a whole quiet buffer), `first_run`, `onset` + `onset_time_us` (k·σ for 3 samples in a row, interpolated, scan-skew corrected), `arrival_order`, `extremes` (flat-top / rail), `envelope`, `ring_down`. |

`init_accel_fifo` sets the project configuration: soft reset, accelerometer
normal mode (gyroscope stays suspended), 400 Hz normal filter, ±16 g,
accelerometer-only headerless FIFO, FIFO flushed. It reads ACC_CONF, ACC_RANGE
and FIFO_CONFIG_1 back (defined bits only) and returns
`Error::ConfigMismatch(ConfigMismatch { reg, wrote, read })` if one differs.

`check_fifo_fills` is the second half of bring-up: it waits
`FIFO_FILL_WAIT_US` (25 ms = 10 output periods) and returns
`Error::FifoNotFilling(level)` unless FIFO_LENGTH shows at least one frame.
Call it right after `init_accel_fifo`; it neither flushes nor reads the FIFO.

`read_diagnostics` (six read transfers) returns a `Diagnostics` snapshot:
PMU_STATUS, ERR_REG, STATUS, ACC_CONF, ACC_RANGE, FIFO_DOWNS, FIFO_CONFIG_0/1,
FIFO_LENGTH and one sample. It clears ERR_REG and `drdy_acc`. Printed with
`{}` it is one line, see [Sensor diagnostics](#sensor-diagnostics).

Typical readout:

```rust
let n = imu.read_fifo_frames(&mut i2c, &mut buf).await?; // bounded by FIFO_LENGTH
for sample in fifo::frames(&buf[..n]) {
    let z_mg = bmi160::raw_to_mg_16g(sample.z);
}
```

## `knock-bench` library

| Module | Contents |
|---|---|
| `board` | `Board::init()` → `Board { i2c1, i2c2, vcp, led2, button, piezo, probe, iwdg }`; `Irqs`; `wait_for_press`; constants `I2C1_HZ`, `I2C1_TIMEOUT`, `VCP_BAUD`, `SYSCLK_HZ`. Pin map, DMA channels and clock set-up are documented at the top of `board.rs`. |
| `bus` | `TimeoutI2c::new(bus)`: wraps a bus so a hung transfer returns `BusError::Timeout`, whether its own timer (200 ms by default; I2C2) or the HAL's transfer timeout (I2C1) noticed. `transfer_time(bytes, hz)`. |
| `recovery` | `recover_pins(scl, sda)`; normally reached through `I2c1Port::recover()`. |
| `report` | `Report` (`begin`, `check`, `pass`, `fail`, `finish`), macros `check!` `pass!` `fail!` `note!` `row!`, `Verdict`, `idle_blink`, `CsvWriter`. |
| `scan`, `drivers` | Re-exports of `knock_drivers::scan` and `knock_drivers`. |
| `imu` | The nine-sensor array: `bring_up(&mut port)` → `ImuArray`; `drain_round`, `drain`, `drain_up_to` (bounded), `flush`, `init_sensor` (configure, read back, check the FIFO fills; about 42 ms), `log_diagnostics`, `probe`, `flush_all`, `park`; `Fault` (`answered()` = present but not usable); `probe_pin(board.probe)` (Arduino D2 = PD14), `start_watchdog(board.iwdg, timeout)`, `take_watchdog_reset_flag`. The mux policy is documented at the top of `imu.rs`. |
| `piezo` | `Piezo::new(board.piezo)`: ADC1 scanning A0..A3 into a circular DMA buffer at exactly 100 kS/s per channel (2.5 µs scan skew); `read_chunk`, `idle`, `settle`, `capture`, `write_window`; `read_levels` for a one-off blocking readout; `PiezoIrqs`. Rate, sampling-time and idle-level derivation at the top of `piezo.rs`. |

### Sensor diagnostics

A sensor is *ready* only if it answers with CHIP_ID 0xD1, reaches normal mode,
reads its configuration back as written, has a clean ERR_REG and shows at
least one frame in its FIFO 25 ms after the flush. `bring_up` logs one line
per sensor:

```text
INFO: I1 (mux ch1, 0x68): ready
INFO: I2 (mux ch2, 0x68): DIAG: PMU_STATUS=0x10 (acc normal) ERR_REG=0x00 (no error) STATUS=0x80 (drdy_acc=1) ACC_CONF=0x2a (400 Hz, as written) ACC_RANGE=0x0c (+-16 g, as written) FIFO_DOWNS=0x88 (acc filtered, downs 2^0) FIFO_CONFIG_0=0x80 FIFO_CONFIG_1=0x40 (fifo_acc_en=1 fifo_header_en=0, as written) FIFO_LENGTH=0 bytes; sample x=11 y=-2 z=1000 mg => FIFO_LENGTH reads 0 although the FIFO is enabled and the accelerometer has data
INFO: I2 (mux ch2, 0x68): NOT READY: FifoNotFilling(0) (answers, but is not usable; see its DIAG line)
INFO: I3 (mux ch3, 0x68): MISSING: Bus(Nack)
```

`MISSING` = no answer (or not a BMI160); `NOT READY` = it answers but failed a
check (`Fault::answered()`), and the `DIAG` line before it shows the chip's
registers. The faults: `NotNormalMode(pmu)`, `ConfigMismatch(reg 0x47: wrote
0x40, read 0x10)`, `Device(err_reg)`, `FifoNotFilling(bytes)`.

The `DIAG` line gives each register in hex with the decoded bits, anything
unexpected in capitals, and after `=>` the conclusion, the most fundamental
cause first:

| Conclusion | Meaning |
|---|---|
| chip is back at its reset values … | accelerometer not in normal mode, ACC_CONF = 0x28, FIFO_CONFIG_1 = 0x10: the chip was reset or lost power after it was configured |
| accelerometer is not in normal mode | PMU_STATUS `acc_pmu_status` ≠ 0b01 |
| FIFO enable bit did not stick | FIFO_CONFIG_1 `fifo_acc_en` (bit 6) = 0 |
| FIFO_CONFIG_1 is not the value written | enabled, but e.g. still in header mode |
| ACC_CONF / ACC_RANGE are not the values written | |
| the chip reports an error in ERR_REG | `fatal_err`, `error_code` or `drop_cmd_err` |
| accelerometer produces no data | STATUS `drdy_acc` = 0 although nothing has read the data registers |
| FIFO down-sampling is on | FIFO_DOWNS `acc_fifo_downs` ≠ 0 and the FIFO is still empty |
| FIFO_LENGTH reads 0 although … | everything as configured, data ready, FIFO empty |
| registers are as configured and the FIFO holds data now | nothing wrong in this snapshot |

The same line is printed by `ImuArray::log_diagnostics(i2c, k)`, which the
acquisition tests call at the end of a run for a sensor that was ready but did
not deliver its frames (`t04`, `t05`, `t07`, `t13`), and by `t01_chip_id` as
`module <n>: DIAG: …`.

### I2C1 and bus recovery

`Board::i2c1` is an `I2c1Port`, not a bus. The port owns the I2C1 peripheral,
its pins and DMA channels, and lends them out:

- `port.bus()` returns a freshly initialised `BlockingI2c1<'_>` borrowing the
  port. It implements the async `I2c` trait over blocking transfers (no DMA, no
  interrupts), clocked from HSI16; see the notes in `board.rs`;
- `port.recover().await` runs bus recovery on PB8/PB9 as GPIOs and reports a
  `BusState`. It needs `&mut port`, so the bus must be dropped first.

```rust
let mut port = board.i2c1;
let outcome = {
    let mut i2c = TimeoutI2c::new(port.bus());
    run(&mut i2c).await
}; // the bus is dropped here
if outcome.is_err() {
    let state = port.recover().await;
}
```

A stuck bus on I2C1 ends a transfer after `board::I2C1_TIMEOUT`: 100 ms at
400 kHz, 250 ms with `i2c-100k` (the longest transfer, a full FIFO burst, takes
about 28 ms and 97 ms). The HAL reports it as its own `Error::Timeout`;
`TimeoutI2c` turns that into `BusError::Timeout`, so `Fault::is_timeout()` is
true, `drain_round` stops the round (`Round::aborted`) and the test runs
`port.recover()`. `TimeoutI2c::set_timeout` does not change this limit: a
blocking transfer cannot be interrupted. `t13_recovery` checks at compile time
that its watchdog period covers its worst round (`WORST_ROUND`).

`Board::i2c2` (onboard sensors) is a plain `I2c<'static>`.

### Piezo resources

`Board::piezo` hands out, unconfigured: `adc` (ADC1), `adc_dma` (DMA1_CH1) and
the pins `a0..a3` = PC5, PC4, PC3, PC2 = ADC1_IN14, IN13, IN4, IN3. The ADC
kernel clock is already set to SYSCLK (80 MHz). `Irqs` does not bind `ADC1_2` or
`DMA1_CHANNEL1`; declare a second `bind_interrupts!` struct for those where they
are used. The embassy time driver (`time-driver-any`) takes TIM15 on this chip,
so use a different timer for ADC triggering.

### CSV output on the virtual COM port

```rust
let (tx, _rx) = board.vcp.split();
let mut csv = CsvWriter::new(tx);
csv.header("t05", &["t_ms", "sensor", "x", "y", "z"]).await?;
csv.row(format_args!("{},{},{},{},{}", t, k, a.x, a.y, a.z)).await?;
csv.end().await?;
```

produces `# t05,t_ms,sensor,x,y,z`, the data rows, then `# end`. Lines end in
`\n` and are limited to 192 bytes.

The knock tests (`t07`, `t09`, `t10`) send their header again before every
knock, so a capture script attached in mid-run still records the knocks that
follow. A repeated header continues the same run; it does not start a new one.
In per-knock comment lines (`# knock <n> peaks,…`, `onsets_us`, `ringdown_us`)
a value that does not exist is written as `nan`.

## Adding a test binary

Create `knock-bench/src/bin/tNN_name.rs`; Cargo picks it up automatically.

```rust
//! TNN: what this test proves, the wiring it needs, the pass criteria.

#![no_std]
#![no_main]

use embassy_executor::Spawner;
use knock_bench::board::Board;
use knock_bench::bus::TimeoutI2c;
use knock_bench::report::{self, Report};
use knock_bench::{check, note};

#[embassy_executor::main]
async fn main(_spawner: Spawner) {
    let Board { i2c1: mut port, mut led2, .. } = Board::init();
    let mut report = Report::begin("TNN", "short name");

    {
        let mut i2c = TimeoutI2c::new(port.bus());
        // ... run the checks ...
        check!(report, true, "what was checked: {}", 42);
        note!("extra detail, not a check");
    }

    let verdict = report.finish();
    report::idle_blink(&mut led2, verdict).await
}
```

Linking `knock_bench` brings in the defmt RTT logger and the panic handler.
Sensor-level logic that does not need the HAL belongs in `knock-drivers`, where
it can be tested on the host with `embedded-hal-mock`.

## Not verified yet

- The LSM6DSL register values were checked against ST's driver header, not the
  datasheet; its ±16 g sensitivity (0.488 mg/LSB) is from memory.
- The Arduino-header pin nets were checked against the Zephyr board files, not
  UM2153.
- The BMI160 soft-reset wait (10 ms) is a conservative choice; the datasheet
  gives no figure.
- "Arduino D2 = PD14" (the logic-analyzer pin of `t04`) is from the Zephyr board
  files as remembered, not UM2153.
- The ADC prescaler field (`ADC_CCR.PRESC`, set through the PAC) and the ADC
  input figures behind the piezo sampling time are from memory of RM0351 and
  the STM32L475 datasheet. `t09_piezo_dc` measures the delivered sample rate
  and fails if the prescaler did not take effect.
- The 25 ms wait of the "FIFO fills" check (`FIFO_FILL_WAIT_US`) is a margin of
  10 output periods; the datasheet gives no time to the first FIFO frame.
- The reset value of FIFO_DOWNS is taken as 0x88 (register map and bit table);
  the "RESET" line of datasheet §2.11.16 says 0x00. It is only printed, never
  checked.
- Search the sources for `UNVERIFIED` for the exact places.
