# t02_mux_scan — T2: multiplexer and I8

**Proves:** the multiplexer answers, each of its eight channels reaches exactly one
sensor, and I8 is visible beside it on the trunk.

## You need

- TCA9548A module with its header soldered (pins down, so it plugs into the
  breadboard).
- Modules 0–8, all passed in t01.
- Breadboard, short jumpers, 9 × 4 wires for the modules. The modules may lie
  loose on the table for this test.

## Before powering: multiplexer checks with the meter

With the multiplexer in the breadboard and powered once, DC volts:

| Pin | Must read | Why |
|---|---|---|
| A0, A1, A2 | about 0 V | Address 0x70. If they float (no resistors on your board), wire all three to GND |
| RST (RESET) | about 3.3 V | Low holds the chip in reset. If it floats, wire it to 3V3 |

## Wiring

```
  Discovery            breadboard
  3V3 ───────────────► + rail ──┬── TCA9548A VIN        ┌── module k VIN   (k = 0…8)
  GND ───────────────► − rail ──┼── TCA9548A GND        ├── module k GND
                                │
  D14 (SDA) ───► trunk SDA row ─┼── TCA9548A SDA ───────┼── module 8 SDA   (I8, 0x69)
  D15 (SCL) ───► trunk SCL row ─┴── TCA9548A SCL ───────┴── module 8 SCL

  TCA9548A SD0 / SC0 ──► module 0 SDA / SCL
  TCA9548A SD1 / SC1 ──► module 1 SDA / SCL
     …
  TCA9548A SD7 / SC7 ──► module 7 SDA / SCL
```

- "Trunk row" = one breadboard row for SDA and one for SCL. Each holds three
  things: the wire from the board, the multiplexer's upstream pin, module 8.
- Modules 0–7 connect **only** to their channel pins, never to the trunk rows.
- Every module gets power and ground from the rails.

### CS and SAO on every module

Neither pin may float. If they are soldered on the modules as in
[materials §4.3](../materials.md), nothing more is needed here. If not, wire them
on the breadboard:

| Pin | Modules 0–7 | Module 8 | Why |
|---|---|---|---|
| CS | **+ rail (3V3)** | **+ rail (3V3)** | Any low-to-high step on CS switches the chip to SPI; it then ignores I2C until power is removed |
| SAO | **− rail (GND)** → 0x68 | **+ rail (3V3)** → 0x69 | Address. Module 8 must differ, because it shares the trunk with the multiplexer's channels |

- Module 8 is the only one with SAO high. With its SAO on GND it answers at 0x68
  on every channel, and the test reports `0x68 present with all channels off`
  and `I8 missing`.
- CS is watched all the time, not only at power-up. One low-to-high step on it,
  from a loose contact for example, switches the chip to SPI, and it stays there
  until power is removed. After touching a CS wire, unplug and replug the USB
  cable.
- That is 18 wires more than with soldered straps. Solder the straps before the
  modules go on the plate.

- Use a fixed wire color per signal. Most faults in this test are a wire one hole
  off.

## Steps

1. **First with one module.** Wire the multiplexer, module 8 on the trunk, and
   one known-good module on channel 0. Run:

   ```sh
   cargo run --release --bin t02_mux_scan   # plain test
   cargo run --release --bin t02_mux_scan | tee ../docs/bench/results/$(date +%F_%H%M%S)_t02.log   # same test, log saved
   ```

   The second line also saves the log; `date` puts the time, to the second, in
   the file name (see [results](../results/README.md)).
   Options for this test go after the binary name, before any `|`:

   - `--features knock-bench/i2c-100k` (sensor bus at 100 kHz instead of 400 kHz)

   Channel 0 must be `ok`, channels 1–7 `FAIL` (nothing there yet). Move the
   module to channel 1, 2 … 7 and re-run each time if you want to prove every
   channel separately from every module.
2. **Then all nine.** Wire modules 0–7 to channels 0–7 and run it again.

## What the log shows

```text
=== T02 mux scan ===
INFO: I2C1 at 400000 Hz
PASS: mux answers at 0x70
ch | readback | 0x68 | 0x69 | 0x70 | CHIP_ID | result
 0 |   0x01   |  yes |  yes |  yes |    0xd1 | ok
 1 |   0x02   |  yes |  yes |  yes |    0xd1 | ok
 …
PASS: all channels off: 0x68 absent
PASS: I8: BMI160 at 0x69 on the trunk, CHIP_ID = 0xd1 (expected 0xd1)
INFO: verdict: all 8 mux channels OK
INFO: verdict: I8 (0x69) OK
RESULT: PASS
```

`readback` is the channel mask the multiplexer reports: `1 << k`, so 0x01, 0x02,
0x04 … 0x80.

## Pass

- Multiplexer at `0x70`.
- Every channel: readback correct, `0x68` present with `CHIP_ID 0xd1`, and `0x69`
  and `0x70` visible.
- With all channels off, `0x68` is absent.
- I8 at `0x69` with `CHIP_ID 0xd1`.

## Write down

Failing channels, if any.

## If it fails

| Symptom | Likely cause |
|---|---|
| `no multiplexer` | Its power; SDA/SCL swapped; A0–A2 not low; RST low or floating |
| One channel: nothing at 0x68 | That channel's two wires, that module's power, or its CS / SAO (CS → 3V3, SAO → GND) |
| One channel shows the wrong readback | Multiplexer fault; try the spare |
| `0x68` present with all channels off | A 0x68 module is on the trunk rows by mistake |
| `unexpected devices` | Something else on the bus; a module answering at the wrong address |
| I8 missing | Module 8 not on the trunk, or its SAO is not on 3V3 |
| A module that passed t01 is silent here | Its CS is floating or low: connect it to 3V3, then power-cycle |
| Channels that passed earlier now show nothing at 0x68; the multiplexer and I8 are fine | The modules have switched to SPI after a step on CS. Unplug USB for 5 s and re-run. If it comes back, solder CS to 3V3 on each module (materials §4.3). Seen on the first bench run: seven modules at once |
| Everything fails after adding the ninth module | Supply sagging: measure the rail; or one module shorting the bus: add modules one at a time |

Re-run this test **after gluing** the modules to the plate: it is the quickest
check that every cable survived.
