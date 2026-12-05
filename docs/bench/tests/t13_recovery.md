# t13_recovery — T13: soak and recovery

**Proves:** over 30 minutes of normal acquisition, the firmware survives sensors
being unplugged and plugged back: it notices, carries on with the others,
brings the sensor back, and never hangs. It also puts a sensor back in service
that still answers but has stopped giving data.

## You need

The complete assembled set-up; t04 passing. 30 minutes, and someone to pull
wires.

## Wiring

The full array as in [t02](t02_mux_scan.md). Decide beforehand which wires you
will pull, and pull them **at the breadboard end**, so nothing tugs on the plate.

## Steps

1. Smoke run (10 s, no unplugging): add `--features knock-bench/quick`.
2. Full run:

   ```sh
   cargo run --release --bin t13_recovery   # plain test
   cargo run --release --bin t13_recovery | tee ../docs/bench/results/$(date +%F_%H%M%S)_t13.log   # same test, log saved
   ```

   The second line also saves the log; `date` puts the time, to the second, in
   the file name (see [results](../results/README.md)).
   Options for this test go after the binary name, before any `|`:

   - `--features knock-bench/quick` (short run for a first check)
   - `--features knock-bench/i2c-100k` (sensor bus at 100 kHz instead of 400 kHz)
   - Several at once, separated by commas: `--features knock-bench/quick,knock-bench/i2c-100k`

3. Let it run undisturbed for a few minutes. A summary appears regularly.
4. **Pull one sensor's SDA wire.** Wait about 5 s. Plug it back. Watch the log:
   the sensor is reported as stopped, then as back, with the outage time.
5. Repeat with: another sensor's SCL wire; a sensor's power wire (only on a
   module with a soldered CS link, see "Provoking a silent sensor" below); I8
   (on the trunk); and, if you like, the multiplexer's own SDA.
6. Leave a few minutes between pulls so the events are easy to tell apart in the
   log.
7. **Have every wire plugged back in at least a minute before the 30 minutes are
   up.** A sensor still missing at the end fails the test.

## What the firmware does

- A sensor whose readout fails is logged, taken out of the round, and probed
  every 500 ms. The others keep being read every 20 ms.
- When it answers again it is reset and reconfigured, and the outage duration is
  logged.
- A sensor that answers but has given no data for more than 1 s is **silent**.
  The usual cause is that the chip reset itself (a dip on its supply) and is
  back in its power-on state, with the accelerometer and the buffer off. The
  firmware logs its registers once (`DIAG` line), then resets it and sets it up
  again, exactly as at start-up. If that does not work it tries again once per
  second.
- Only one sensor is probed or re-initialised per 20 ms round. A
  re-initialisation takes about 42 ms; the other sensors are read about 46 ms
  after their previous readout that one time. Their buffers hold 425 ms, so
  nothing is lost.
- If a transfer hangs (bus stuck), the firmware clocks the bus free (9 clock
  pulses and a STOP) and carries on. This is counted as a bus recovery.
- A watchdog resets the board if the firmware itself stops for 2 s. The test
  then starts over, says `reset by watchdog`, and fails.

## Log lines for a silent sensor

```text
INFO: I2 (mux ch2, 0x68): DIAG: PMU_STATUS=0x00 ... => chip is back at its reset values
INFO: t = 312 s: I2 (mux ch2, 0x68): silent 1.02 s, re-initialising (attempt 1)
INFO: t = 312 s: I2: back in service after 1.07 s
```

If the attempt fails, a second `DIAG` line shows the registers after it, then:

```text
WARN: t = 312 s: I2: re-initialisation failed (FifoNotFilling(0)); next attempt in 1000 ms
INFO: t = 313 s: I2 (mux ch2, 0x68): silent 2.04 s, re-initialising (attempt 2)
```

Other lines: `I2: delivers frames again after … s, without a re-initialisation`
(the data came back by itself) and `I2 stopped answering during
re-initialisation` (from then on it is an ordinary outage).

The regular summary line ends with `… silent, … re-initialised after falling
silent`. The final table has the columns `re-inits` (re-initialisations that
worked) and `longest silent ms`, and for each sensor that fell silent there is
one line:

```text
INFO: I2 (mux ch2, 0x68): fell silent 1 times; 1 re-initialisation attempts, 1 put it back in service; longest silent time 1070 ms
```

## Pass

- No watchdog reset.
- Every sensor that came back was reconfigured successfully.
- All sensors healthy at the end.
- Every healthy sensor delivered data within the last second. The table has a
  `frames` column; a sensor that is still silent at the end shows `NO FRAMES`
  and fails, with a `DIAG` line (see [STATUS.md](../STATUS.md)).

A silent sensor that was re-initialised successfully does **not** fail the
test. Read the `fell silent` lines all the same: if you did not pull that
module's wire, its chip reset by itself, and that points to its supply.

The final report lists outages and recoveries per sensor, the longest outage, bus
recoveries, the longest gap between two readouts that returned data from a
healthy sensor (20 ms nominal; about 46 ms if a sensor was re-initialised during
the run), and the re-initialisations and longest silent time per sensor.

## Provoking a silent sensor

There is no reliable way to do it by hand. Pulling a module's 3V3 wire and
putting it back resets the chip, but the firmware reads every sensor every
20 ms, so it normally sees the module not answering first. The log then shows
`stopped answering` and `answers again and is re-initialised`: the outage path,
which sets the sensor up again in the same way. Only a dip shorter than the
time between two readouts shows up as `silent`.

Pull a power wire **only on a module whose CS link is soldered** to its own
3V3. With CS wired to the breadboard rail, CS and the chip's supply no longer
rise together when the wire goes back in. A low-to-high step on CS switches
the chip to SPI ([t02](t02_mux_scan.md)); it then ignores I2C, the sensor
stays `DOWN`, and only unplugging USB brings it back. The spare module in the
array (module 9) has its links on the breadboard at the moment: leave its
power wire alone.

## Write down

Time to recover after an SDA pull and after a power pull; number of bus
recoveries; the longest gap; every sensor listed as `fell silent`, and whether
you had pulled its wire.

## If it fails

| Symptom | Likely cause |
|---|---|
| Outages that nobody caused | A loose socket. This is the fault the test exists to find: replace that wire |
| Every sensor reported down after one pull, and they stay down | The pulled sensor's line is holding the bus low and the multiplexer cannot be told to drop it (its RESET pin is not wired). Unplug that sensor fully, or power-cycle. Known limit, see [../STATUS.md](../STATUS.md) |
| A sensor comes back but re-init fails | Plugged back with power but without a data line; reseat all four wires |
| `fell silent` on a sensor nobody touched; re-initialisation worked | The chip reset by itself: a dip on that module's supply. Check its 3V3 and GND wires and sockets. The test passes; fix it anyway |
| `silent …, re-initialising` every second on one sensor, `NO FRAMES` at the end | The chip answers but will not run. Read its two `DIAG` lines (before and after the attempt): see "Reading a DIAG line" in [STATUS.md](../STATUS.md) |
| A sensor stays `DOWN` after its power wire was pulled and put back | Its CS is on the breadboard rail and the chip has switched to SPI. Unplug USB for 5 s; solder the CS link |
| `reset by watchdog` | A firmware hang. Save the whole log and report it |
| Board resets when a power wire is plugged back | Inrush dipping the 3.3 V rail. Note it; plug power back more gently or add 10 µF on the rail |
| Fails when built with `i2c-100k` | Expected: the bus is too slow at 100 kHz |

Do not halt the program with a debugger during this test: the watchdog keeps
counting and resets the board after 2 s.
