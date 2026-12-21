# t09_piezo_dc — T9: piezo front end

**Proves:** each piezo input idles at the expected level (about 1900 counts, a
little below mid-scale) with low noise, each channel answers its own disc, the
sample rate is right, and a hard knock is limited by the clamps without
upsetting the board.

Read the t09 notes in [../STATUS.md](../STATUS.md) first: they explain why a hard
knock is *expected* to hit the ADC limits.

## You need

- 4 piezo discs with leads ([../materials.md](../materials.md) §5). For the
  first run they can lie loose on the table or be taped to the offcut; they need
  not be glued yet. The test is run again after assembly, with the discs glued
  under the plate (see [On the assembled plate](#on-the-assembled-plate)).
- Breadboard parts: 2 × 10 kΩ, 1 × 10 µF, 1 × 100 nF, and per channel 1 × 100 kΩ,
  1 × 10 kΩ, 2 × 1N4148, 1 × 1 nF (so 4 of each, 8 diodes; 6 × 10 kΩ in all).
- 4 wires to A0–A3, multimeter.
- Run the laptop **on battery** for this test (see
  [Why the bias is 100 kΩ](#why-the-bias-is-100-kω)).

## The circuit

Shared bias, built once:

```
  3V3 ──[10 kΩ]───┬───[10 kΩ]── GND
                  │
                 VMID ≈ 1.65 V
                  │
                  ├──┤├── GND     10 µF, + side to VMID, stripe (−) to GND
                  └──┤├── GND     100 nF
```

One channel (build four, j = 0…3):

```
                                        3V3
                                         │
                                        ─┴─  1N4148, band toward 3V3
                                         ▲
  piezo red ───── Pj ──[10 kΩ]────┬──────┼──────┬────► Aj on the board
  (ceramic)        │              │      │      │
               [100 kΩ]           │     ─┴─    ═╧═ 1 nF
                   │              │      ▲      │
  piezo black ─── VMID          ADCj     │     GND
  (brass; or yellow)                    GND
                                    1N4148, band toward ADCj
```

In words, per channel:

- piezo **black** (brass) to VMID; piezo **red** (ceramic) to node Pj. On discs
  whose brass lead is **yellow**, read yellow for black throughout;
- 100 kΩ from Pj to VMID;
- 10 kΩ from Pj to node ADCj;
- upper diode from ADCj to 3V3 with its **band at 3V3**;
- lower diode from GND to ADCj with its **band at ADCj**;
- 1 nF from ADCj to GND;
- a wire from ADCj to A*j*.

Channel j is piezo Pj: A0 = P0, A1 = P1, A2 = P2, A3 = P3.

## Breadboard layout

Every part lies flat and straight, and each channel needs one short jumper. The
layout assumes the **3V3 and GND rails on one side** of the breadboard and the
**VMID rail on the other side** (the `+` rail there). If your rails sit the other
way round, mirror the drawing.

One channel takes four rows; leave the fifth row empty. Seen from above:

```
         3V3  GND                                                VMID
          +    −     a   b   c   d   e     f   g   h   i   j       +
row 1     ○▌─D1──────○   ○   ○   ○   ○─[10 kΩ]─○   ·   ○   ○─100kΩ─○
                         ▬   │
row 2     ·    ·     ·   D2  C   ·   ·     ·   ·   ·   ·   ·       ·
row 3     ·    ·     ·   │   │   ·   ·     ·   ·   ·   ·   ·       ·
row 4     ·    ○─────○   ○   ○   ·   ·     ·   ·   ·   ·   ·       ·
row 5     (empty; the next channel starts at row 6)
```

`○` is a used hole, `▌` and `▬` are the diode bands, `C` is the 1 nF capacitor.

- Row 1, left half (a–e), is the node **ADCj**.
- Row 1, right half (f–j), is the node **Pj**.
- Row 4, left half, is this channel's **ground row**.

| Part | From | To | Note |
|---|---|---|---|
| 10 kΩ | 1e | 1g | Lies across the centre gap |
| 100 kΩ | 1j | VMID rail, same height | If it is too short to lie flat, land one or two holes further along the rail |
| D1 (1N4148) | 1a | 3V3 rail | **Band at the rail.** It passes over the GND rail |
| D2 (1N4148) | 1b | 4b | **Band at row 1** |
| 1 nF | 1c | 4c | Spread the legs to span three rows |
| Ground jumper | 4a | GND rail | Short solid wire, flat |
| Wire to A*j* | 1d | Arduino pin A*j* | The only wire that leaves the breadboard |
| Piezo red (ceramic) | 1i | | |
| Piezo black or yellow (brass) | VMID rail, next to row 1 | | |

ADCj never connects to VMID; only Pj does, through the 100 kΩ.

The two 10 kΩ of the VMID divider go from the 3V3 rail and from the GND rail to
the VMID rail, anywhere along it.

Four channels take rows 1–4, 6–9, 11–14 and 16–19. Build channel 0 completely,
check it, then copy it three times.

Fitting the parts:

- Hold each part over its two holes, bend both leads straight down at that
  spacing, and cut them 6–7 mm below the bend, so the body sits on the board.
- Bend diode leads at least 1.5 mm from the glass body, holding the lead with
  pliers between body and bend. A bend right at the glass can crack it.
- Jumpers: solid 22 AWG wire, cut to the span plus 6–7 mm of bare wire per end.
- Many breadboards split each rail in the middle. Check the 3V3, GND and VMID
  rails end to end with the meter and bridge the gap if there is one.

## Before connecting A0–A3

Do these with the four wires to A0–A3 **not yet plugged in**.

1. **Pin voltage limit (once, on paper).** The clamps let ADCj reach about
   3.95 V. Confirm in the STM32L475 datasheet, absolute maximum ratings, that
   this input voltage and the resulting injected current are allowed on these
   pins. If not, or if in doubt: use **22 kΩ** in place of 10 kΩ and **470 pF**
   in place of 1 nF on every channel. Write down which values you built.
2. **Power on, DC volts:**
   - VMID = 1.65 ± 0.05 V.
   - Each ADCj node reads about **1.63 V**, practically VMID: the meter's own
     10 MΩ loads the 110 kΩ path from VMID (100 kΩ + 10 kΩ) by only about 1 %,
     0.02 V. A reading near 0 V or 3.3 V is a fault.
3. **Power off, diode mode, per channel:** red probe on ADCj, black on 3V3 →
   about 0.6 V; swapped → open. Red on GND, black on ADCj → about 0.6 V; swapped
   → open. (In circuit the "open" direction may show a slowly rising value as the
   capacitors charge; it must not show 0.6 V.)
4. Plug in the wires to A0–A3. Run [t00_board](t00_board.md): each `piezo A*j*`
   line should now read close to 2048 counts / 1650 mV. (t09 itself idles
   lower, at about 1900 counts, because it samples continuously; see
   [Why the bias is 100 kΩ](#why-the-bias-is-100-kω).)

## Steps

1. Optional, to keep the waveforms: terminal 1, from `host/`, **first**:

   ```sh
   uv run bench/capture.py --port /dev/ttyACM0 --out ../data/bench
   ```
2. Terminal 2, from `firmware/`:

   ```sh
   cargo run --release --bin t09_piezo_dc   # plain test
   cargo run --release --bin t09_piezo_dc | tee ../docs/bench/results/$(date +%F_%H%M%S)_t09.log   # same test, log saved
   ```

   The second line also saves the log; `date` puts the time, to the second, in
   the file name (see [results](../results/README.md)).
   Options for this test go after the binary name, before any `|`:

   - `--features knock-bench/quick` (short run for a first check)

3. **Phase 1, 5 s: touch nothing.** Idle level, noise and sample rate are
   measured.
4. **Phase 2 starts when LED2 turns on** (LED2 on = armed). Tap disc 0, wait for
   LED2 to come back on (each knock takes about 0.4 s to send, and knocks during
   that time are ignored), then disc 1, 2, 3.
5. Give the **hardest knock you intend to use** next to one disc.
6. Hold the blue button for about half a second to finish.

### On the assembled plate

After gluing, the discs are on the underside and cannot be tapped directly.
Steps 1 to 3 and 6 are the same. For steps 4 and 5:

- **Step 4:** knock lightly with a fingertip on the **top face, right above
  each disc's mark**, in the order P0, P1, P2, P3, waiting for LED2 after each.
  Seen from above with the breadboard edge toward you: P0 is near right
  (+13, −5), P1 far right (+13, +5), P2 far left (−13, +5), P3 near left
  (−13, −5).
- **Step 5:** give the hardest knock you intend to use at the plate center, not
  above a disc. A knock right above a disc is the largest signal that disc will
  ever see and is expected to reach the ADC limits; the center knock shows what
  an ordinary hard knock does.
- **What differs in the result:** every knock now reaches all four discs through
  the plate, so the other three channels show a signal too. The channel above
  which you knocked must have the largest peak; that is the check that each
  disc is on its own channel.
- Phase 1 also tells you whether a disc or lead was damaged in gluing: an idle
  mean far from 1900 counts or a high RMS on one channel only.

## What the log shows

Phase 1, per channel:

```text
PASS: sample rate 100000 S/s per channel (expected 100000 within 1 %)
INFO: A0: mean 1908.1 counts (1538 mV), RMS 2.31, min 1900, max 1916 over 500000 samples
PASS: A0: idle mean 1908.1 counts (expected 1900 +- 150 ...)
PASS: A0: idle RMS 2.31 counts (limit 8 ...)
```

Then, after the four channels, one line per channel that counts the
**one-sample spikes** (no PASS or FAIL):

```text
INFO: A0: 2103 one-sample spikes over 15 counts (420 per second), largest 64 counts; 0 other samples over 15 counts
```

- A one-sample spike is a sample more than 15 counts from the channel's mean
  whose two neighbours are not. The inputs carry such spikes; they are not
  signal from the discs (see the t09 notes in [../STATUS.md](../STATUS.md)).
  On 10 December 2026: 400–500 per second on A0, A1 and A3, a few tens on A2,
  up to about 65 counts. Write the four counts down and compare them after
  any change to the wiring.
- `min` and `max` in the line above include the spikes, so they show the
  largest spike, not the noise. The RMS hardly notices them.
- `other samples over 15 counts` are samples that far out with a neighbour
  that is too: hum, a touched plate, or a real signal. Expect 0 or a few.

Phase 2, per knock and channel:

```text
--- knock 3 (trigger on A1) ---
INFO: knock 3 A1: min 0 max 4095 peak dev 2187 counts (1762 mV), FLAT-TOP high, AT ADC RAIL
INFO: knock 3 A3: min 1871 max 1957 peak dev 64 counts (52 mV), no response
```

A knock is reported when a channel has been more than 60 counts from its
baseline, on the same side, for **3 samples in a row** (30 µs). A single sample
does not count, however large: that is a spike.

`FLAT-TOP` = at least 5 samples in a row at the extreme: the signal was limited.
`AT ADC RAIL` = a sample was 0 or 4095: the pin went outside 0–3.3 V and the
diodes carried current. Both are warnings.
`no response` = this channel never stayed beyond 60 counts for 3 samples in a
row in this window. `min`, `max` and `peak dev` are taken from every sample, so
on such a channel they can be a spike (about 64 counts), as in the A3 line
above. The same rule decides "responded to at least one knock" at the end.

The script prints a table of baseline and peak per knock (`*` marks a rail hit)
and saves plots of the waveforms.

## Pass

- Sample rate within 1 % of 100 000 per channel.
- Idle mean within 1900 ± 150 counts and idle RMS below 8 counts on all four.
- Every channel responded to at least one knock.
- No samples lost while armed.
- After the hard knock the firmware is still running and the idle level returns
  (run t00 or look at the next knock's baseline).

## Why the bias is 100 kΩ

The first version of this circuit had 1 MΩ per channel and a VMID divider of
100 kΩ + 100 kΩ. On the bench (9 December 2026) it idled at about 1300 counts
and failed.

- **The running ADC loads the input.** Each conversion takes a little charge
  from the pin. At 100 000 conversions per second per channel that adds up to
  an average current, as if a resistor R_adc = 1 / (f × C) hung from the pin to
  ground. C is the ADC's sampling capacitance, 5–6 pF, so R_adc is 1.7–2 MΩ.
  (C is fitted to our measurements, not taken from the datasheet; see the
  last point.)
- **Measured with 1 MΩ** in t09: 1048, 1050, 1010, 1032 mV, about 1.035 V on
  average, instead of 1.65 V. t00, which converts only a few times, read
  1594–1601 mV on the same wiring: the load is there only while sampling.
- **First estimate.** The bias resistor alone against R_adc = 1.75 MΩ
  (5.7 pF): 1.65 V × 1.75 / 2.75 = 1.05 V. This is the estimate from which
  the 5.7 pF was taken. It leaves out two resistances that are also in the
  path from VMID to the pin: the 10 kΩ series resistor, and the source
  resistance of the VMID divider (50 kΩ for 100 kΩ + 100 kΩ), which the four
  channels share, so that it counts four times for each of them.
- **Full model.** Idle level = 1.65 V × R_adc / (R_adc + series resistor +
  bias resistor + 4 × divider source resistance). For the first network that
  is 1.65 V × 1.75 / (1.75 + 0.01 + 1 + 0.2) = 0.98 V with the same 1.75 MΩ:
  6 % below the measured 1.035 V.
- **With 100 kΩ and the 10 kΩ + 10 kΩ divider** the full model gives
  1.65 V × 1.75 / (1.75 + 0.01 + 0.1 + 0.02) = 1.54 V (1907 counts).
  Measured: idle mean 1908.1, 1908.4, 1894.3, 1893.2 counts
  (1538, 1538, 1526, 1525 mV), RMS 2.3–2.6 counts. That level is right for this
  design, so the test's limit is centred on 1900 counts, not on 2048.
- **One capacitance does not fit both networks exactly.** Fitting the full
  model to each measured mean gives R_adc = 2.04 MΩ (4.9 pF) for the first
  network and 1.68 MΩ (5.9 pF) for the present one; 5.7 pF is neither. The
  present network fixes the value poorly, because its level is only 0.12 V
  below 1.65 V. Read the figures as "5 to 6 pF".

What the smaller resistors cost:

- The bias resistor and the disc's capacitance form a high-pass filter. With a
  10–30 nF disc its corner moves from about 5–16 Hz to about 53–160 Hz
  (1 / (2π R C)).
- The divider draws 165 µA instead of 16.5 µA.

**Run t09 on battery for now.** The laptop's charger puts 60 Hz interference on
all four channels. Measured on 9 December 2026 with the charger connected:

| | 1 MΩ bias (old) | 100 kΩ bias (now) |
|---|---|---|
| Idle RMS, counts | about 14 | 6.13, 5.63, 8.74, 5.24 (A2 fails the limit of 8) |
| Pre-trigger level | hops by about ±28 counts (56 peak-to-peak) | hops between about 1897 and 1920 counts (about ±11) |

The idle mean does not change (1908.2, 1908.4, 1894.3, 1893.1 counts). But with
the charger the trigger (60 counts) still fires without any knock: about 22
times in roughly 60 s, mostly on A2, with peak deviations of 50–80 counts. On
battery with the same values: RMS 2.3–2.6 counts and no false triggers.

## Write down

Idle counts and RMS per channel; the peak of the hardest knock; whether it
flat-topped or hit a rail; the resistor and capacitor values built.

## If it fails

| Symptom | Likely cause |
|---|---|
| Sample rate wrong | The ADC clock setting in the firmware is wrong (it is unverified). Report the number; do not continue to t10 |
| One channel idles near 0 or 4095 | A diode is in backwards, or the 100 kΩ is missing or in the wrong row |
| All channels idle at the wrong level | VMID is wrong: check the two 10 kΩ and the 10 µF polarity. All near 1300 counts: the old values (1 MΩ bias, 100 kΩ divider) are still fitted |
| Idle RMS high on one channel | Floating input (wire to A*j* missing), missing 1 nF, long untwisted lead |
| One channel idles about 100 counts below the others, inside the limit, with normal RMS; it passes | A loose jumper wire on that input (A2 on the assembled plate: 1800.5 counts on 16 December, t09 passed; t10 on 18 December showed P2 never first, and the level came back to about 1900 when the wire was reconnected; STATUS.md, notes on t10). Push the wires of that input home and check it with t10, file 1 |
| Idle RMS high on all | Hum on VMID: missing 10 µF / 100 nF. Or mains pickup through the laptop's charger: run on battery |
| Knocks reported while nobody knocks, similar size (50–80 counts) on all channels, idle RMS 5–9 | Laptop charger (60 Hz interference). Run on battery |
| Knocks reported every half second while nobody knocks, each about 60 counts on one channel, on battery, idle RMS normal (below 3) | One-sample spikes on the inputs reaching the trigger threshold (seen on 10 December 2026: 94 "knocks" in 64 s). Firmware from before the 3-samples-in-a-row trigger: rebuild and flash the present one. With the present firmware this must not happen; if it does, the disturbance is wider than two samples: report the spike lines of phase 1 (count, largest, and `other samples`) and keep the CSV |
| The spike count of phase 1 rises or falls after a wiring change | That is what the line is for: the source of the spikes is not known. Note what changed (wire length, routing, ground, supply) with the four counts |
| A channel never responds | Disc open or cracked (re-check with the meter), leads swapped to the wrong rows. If its `peak dev` is above 60 but the line says `no response`, the peak was a spike, not the disc |
| Wrong channel responds | Wires to A0–A3 crossed |
| `inputs never settled` | An input keeps moving: floating, or someone is touching the table |
| Knocks trigger constantly | Trigger (60 counts) too low for this set-up. Report the idle RMS |
| Board resets on a hard knock | Stop. The clamp is not doing its job; re-check the diodes and consider the 22 kΩ option |
