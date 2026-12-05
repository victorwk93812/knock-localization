# Assembling the plate

How the acrylic plate, the sensors, the feet and the electronics go together.
The rules come from the proposal (§2 layout, §3.4 mounting); the base and the
feet are the build we chose for the materials at hand.

**Rule:** sensors rigidly on the plate; plate isolated from the table; as
little extra mass on the plate as possible; nothing loose touching the plate.

## Before you glue

Gluing is permanent. Do these first:

- [ ] t02 to t06 pass on the breadboard (M1 in [CHECKLIST.md](CHECKLIST.md)).
- [ ] Piezo leads soldered and [t09](tests/t09_piezo_dc.md) run with the discs
      loose. A lead cannot be soldered well once the disc is on the plate.
- [ ] Mounting decided. [T8](tests/t07_capture.md) compares tape with glue
      using the spare module. There is no spare at the moment
      ([STATUS.md](STATUS.md)), so either wait for new modules, or skip T8 and
      use cyanoacrylate as the proposal says. Write the choice in the checklist.
- [ ] Every module's back is trimmed flat and its CS and SAO links are
      soldered ([materials.md](materials.md)).
- [ ] Each module is labelled with its number, and each wire bundle with its
      multiplexer channel.

## Parts

| Part | Use |
|---|---|
| Acrylic plate, 30 × 20 cm, 2 mm | Sensing surface. Do not drill it |
| Corrugated plastic board, 30 × 50 cm | Base under everything; lies flat on the table |
| Foam sheet, 2 mm | Feet: 2 × 2 cm squares, 5 or 6 stacked per foot (10–12 mm) |
| Cyanoacrylate glue | Modules and piezo discs to the plate |
| Double-sided tape | Feet to the base, plate to the feet, breadboard and board to the base |
| Polyimide tape, 10 mm | Wires flat on the plate; insulation of soldered joints |
| Cable ties | Bundles, **off** the plate only |
| Paper template, printed 1:1 | Cell lines and knock points, taped under the plate |

## Layout

```
        corrugated base, 30 × 50 cm, flat on the table
┌───────────────────────────────┬─────────────────────────────────┐
│ ▫                           ▫ │                                 │
│   I0        I1        I2      │                                 │
│      P0          P1           │   breadboard + multiplexer      │
│   I7        I8        I3      │   Discovery board               │
│      P3          P2           │   (no foam under them)          │
│   I6        I5        I4      │                                 │
│ ▫                           ▫ │                                 │
└───────────────────────────────┴─────────────────────────────────┘
  plate, 30 × 20 cm, on 4 feet      wires leave over this long edge
```

(The drawing is turned: the plate's 30 cm edge lies along the base's 30 cm
edge, so the electronics sit beside one **long** edge of the plate.)

- **Sensors:** I0–I8 at the cell centres, x = −10, 0, +10 cm and
  y = +6.67, 0, −6.67 cm from the plate centre. The module on multiplexer
  channel k goes to position Ik; the module at address 0x69 is I8, in the
  centre.
- **Piezo discs:** P0–P3 at (±5, ±3.33) cm, brass face down.
- **Feet:** 2 cm in from each corner.
- **Same orientation for all nine modules:** the printed axis arrows point the
  same way on every module.
- **Discovery board on the base without foam.** Its own accelerometer is the
  table reference that rejects bumps on the table, so it must move with the
  table.

## Steps

1. **Base.** Mark the plate's outline on one end of the corrugated board. Cut
   the feet, stack them, and stick them to the base 2 cm inside each corner of
   the outline.
2. **Template.** Tape the paper template under the plate, printed side up.
3. **Dry fit, no glue.** Lay every module and disc on its position with its
   wires attached, the plate on its feet and the breadboard in place. Check
   that each bundle reaches the multiplexer with a slack arc of a few cm. The
   far row (I0, I1, I2) has the longest way: 30 cm wires may be short if the
   breadboard sits far from the plate's edge. Move the breadboard until all
   nine reach.
4. **Clean.** Wipe the plate where parts will sit with isopropyl alcohol. Do
   not use acetone: it attacks acrylic.
5. **Glue the modules,** USB unplugged, plate lying flat on the table (not on
   its feet, so you can press). One small drop of cyanoacrylate in the middle
   of the module's back, place it on its mark in the right orientation, press
   for 30 s. A thin layer couples better than a thick one. Keep glue away from
   the pins and the solder joints.
6. **Glue the discs** the same way, brass face down, leads pointing toward the
   exit edge.
7. **Wait** until the glue has set (the tube says how long; at least 10 minutes
   before you pull on anything).
8. **Wires on the plate.** Lead each bundle by the shortest way to the long
   edge beside the electronics and tape it flat with polyimide tape every few
   cm. No cable ties on the plate, and no wire may bridge over a module or lie
   loose: a wire that slaps the plate is a false knock.
9. **Wires off the plate.** Past the edge, leave a slack arc of a few cm, then
   tape the bundle to the base and tie it. A pull on the breadboard must end at
   that tape, not at the plate.
10. **Plate on its feet,** with a small piece of double-sided tape on each foot.
    Fix the breadboard and the Discovery board to the base.
11. **Check:** press lightly in the middle of the plate. It must not touch the
    base, and no wire may be under it.

## After assembly

Run these in order and record them in the checklist (M2):

1. [t02](tests/t02_mux_scan.md): all sensors still found.
2. [t06](tests/t06_noise.md) on the plate: the noise numbers the firmware will
   use. Compare each sensor with its breadboard run.
3. [t05](tests/t05_odr_sat.md), knock part: hardest knock next to each module,
   no axis at 15.5 g or more.
4. [t07](tests/t07_capture.md) as T7, then [t10](tests/t10_piezo_time.md),
   then [t13](tests/t13_recovery.md).

## Keep fixed from now on

The calibration and the trained model describe this plate **as built**. If one
of these changes, calibrate again:

- the position or height of a foot;
- the routing of a wire on the plate;
- a module (replaced or re-glued).
