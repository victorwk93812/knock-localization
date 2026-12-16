# Assembling the plate

How the acrylic plate, the sensors, the feet and the electronics go together.
The rules come from the proposal (§2 layout, §3.4 mounting); the base and the
feet are the build we chose for the materials at hand.

**Rule:** sensors rigidly on the plate; plate isolated from the table; as
little extra mass on the plate as possible; nothing loose touching the plate.

**Everything hangs under the plate.** The modules, the piezo discs and their
wires are on the underside. The top face stays empty: it is the knocking
surface, every test point can be knocked where it is drawn, and nobody can hit
a part or a wire.

## Before you glue

Gluing is permanent. Do these first:

- [ ] t02 to t06 pass on the breadboard (M1 in [CHECKLIST.md](CHECKLIST.md)).
- [ ] Piezo leads soldered and [t09](tests/t09_piezo_dc.md) run with the discs
      loose. A lead cannot be soldered well once the disc is on the plate.
- [ ] Mounting decided. [T8](tests/t07_capture.md) compares tape with glue
      using the spare module. There is no spare at the moment
      ([STATUS.md](STATUS.md)), so either wait for new modules, or skip T8 and
      use cyanoacrylate as the proposal says. Under the plate a module hangs
      from its joint and is knocked from directly above, which is one more
      reason for glue. Write the choice in the checklist.
- [ ] Every module's back is trimmed flat and its CS and SAO links are
      soldered ([materials.md](materials.md)).
- [ ] Each module is labelled with its number, and each wire bundle with its
      multiplexer channel.
- [ ] The gap is measured: with a connector plugged on a module and its wires
      bent the way they will run, measure from the module's back to the lowest
      point of the wires. The feet must be at least 5 mm taller than that.

## Parts

| Part | Use |
|---|---|
| Acrylic plate, 30 × 20 cm, 2 mm | Sensing surface. Do not drill it |
| Corrugated plastic board, 30 × 50 cm | Base under everything; lies flat on the table |
| Foam sheet, 2 mm | Feet: 2.5 × 2.5 cm squares, stacked to the measured height (about 30 mm, 15 layers). The 2 × 2 cm squares already cut are fine if the stack stands firm |
| Cyanoacrylate glue | Modules and piezo discs to the plate |
| Double-sided tape | Foam layers to each other, feet to the base, plate to the feet, breadboard and board to the base |
| Polyimide tape, 10 mm | Wires to the base; insulation of soldered joints |
| Cable ties | Bundles, on the base only |
| Paper template, 1:1 | Cell lines, part positions and knock points, to copy onto the plate |
| Fine permanent marker | Cell lines, part positions and knock points on the top face |
| Soft cloth | Under the plate while it lies top face down |

## Layout

Seen from above, through the plate:

```
  corrugated base, 30 × 50 cm, flat on the table
┌───────────────────────────────┐  y = +10
│ ▫                           ▫ │
│     I5        I4        I3    │
│  P2                       P1  │  plate, 30 × 20 cm, on 4 feet
│     I6        I8        I2    │  (x to the right, y up)
│  P3                       P0  │
│     I7        I0        I1    │
│ ▫                           ▫ │
├───────────────────────────────┤  y = −10: the wires leave under this long edge
│                               │
│   breadboard + multiplexer    │
│   Discovery board             │
│   (no foam under them)        │
│                               │
└───────────────────────────────┘
```

The drawing has the plate's real orientation: x to the right along the 30 cm
edge, y up. The plate's 30 cm edge lies along the base's 30 cm edge, and the
electronics sit beside the **long** edge at y = −10.

**Numbering.** I0 is the middle of the row nearest the breadboard; I1 to I7
follow counter-clockwise around the edge (seen from above); I8 is the centre.
P0 and P1 are at the right short edge, P2 and P3 at the left one. The numbers
were reassigned on 10 December 2026, before anything was glued (before: I0
top-left, clockwise, and P0 where P2 is now). The positions did not move.
The numbers now follow the order of the multiplexer's channel pins and of
A0–A3 as seen from the breadboard, so the wire bundles run side by side
without crossing.

From the side:

```
 knock here, anywhere on the top face
 ══════════════════════════════════════   plate, 2 mm
   ▀▀        ▀▀   ──        ▀▀      ▒▒     module (glued), disc (glued), foot
   ┃┃        ┃┃             ┃┃      ▒▒     connector, pointing down
    ╰──╮      ╰──╮           ╰──╮   ▒▒     slack arc of wire
 ━━━━━━┷━━━━━━━━━┷━━━━━━━━━━━━━━┷━━━━━━━   base; wires taped here
```

- **Sensors:** I0–I8 at the cell centres, x = −10, 0, +10 cm and
  y = +6.67, 0, −6.67 cm from the plate centre. The module on multiplexer
  channel k goes to position Ik; the module at address 0x69 is I8, in the
  centre.
- **Piezo discs:** P0–P3 at (±13, ±5) cm, brass face against the plate:
  P0 (+13, −5), P1 (+13, +5), P2 (−13, +5), P3 (−13, −5). Each disc's centre
  is 2 cm from a short edge and 5 cm from a long edge, so the disc itself
  (radius 1.35 cm) ends 6.5 mm from the short edge. The nearest module centre
  is 3.4 cm away (I3 from P1), the nearest test point 1.4 cm; the parts are
  under the plate, so no test point has to move. The discs were moved
  outwards to these positions on 10 December 2026, before gluing; the
  proposal gives the reason (§2 and §6, method 2c).
- **Positions are given as seen from above.** Seen from the underside, left
  and right are swapped. Never place a part from memory while the plate lies
  upside down: glue it on its mark, which shows through the plate (step 2).
- **Feet:** 2.5 × 2.5 cm, in the four corners, outer edges about 5 mm inside
  the plate's edges, and at least 5 mm clear of the corner modules and of the
  discs. A 2.5 cm foot placed like this ends 6.5 mm from the nearest disc; a
  3 cm foot would leave 1.5 mm, which is too little.
- **Same orientation for all nine modules:** the printed axis arrows point the
  same way on every module.
- **Discovery board on the base without foam.** Its own accelerometer is the
  table reference that rejects bumps on the table, so it must move with the
  table.

## Steps

1. **Base and feet.** Mark the plate's outline on one end of the corrugated
   board. Cut the feet, stack them to the measured height with double-sided
   tape between the layers, and stick them to the base inside the corners of
   the outline. All four must be equally tall.
2. **Mark the top face.** Lay the plate on the template (drawing up) and
   line up the edges. With the marker, copy to the top face: the cell lines,
   the nine sensor positions with their labels, the four disc positions and
   the 35 test points. Small dots and thin lines are enough. A template
   printed before 10 December 2026 shows the discs at their earlier
   positions: mark the discs by measuring instead, 2 cm from the short edge
   and 5 cm from the long edge to the disc's centre. Such a template also
   carries the earlier numbers: copy the positions, but write the labels
   from the drawing above (I0 in the middle of the row at the exit edge,
   P0 and P1 at the right short edge), not from the template. Then turn the
   plate over onto the soft cloth. You now look at the underside and see the
   marks through the plate, mirrored: that is correct. A module glued on the
   mark labelled I0 is at I0.
3. **Dry fit, no glue.** Lay every module and disc on its position with its
   wires attached, and the breadboard in place beside the base outline. Check
   that each bundle reaches the multiplexer with slack to spare once the
   plate stands on its feet: each one first drops to the base and then runs
   along it. The far row (I3, I4, I5) has the longest way: 30 cm wires may be
   short if the breadboard sits far from the plate's edge. Move the
   breadboard until all nine reach. Check the four disc leads the same way:
   the discs sit near the short edges, about as far from the breadboard as
   the corner modules.
4. **Clean.** Wipe the underside where parts will sit with isopropyl alcohol
   (it also removes marker ink, so keep it off the top face). Do not use
   acetone: it attacks acrylic.
5. **Glue the modules,** USB unplugged. One small drop of cyanoacrylate in
   the middle of the module's back, place it on its mark in the right
   orientation, press for 30 s. A thin layer couples better than a thick one.
   Keep glue away from the pins and the solder joints.
6. **Glue the discs** the same way, brass face against the plate, leads
   pointing toward the exit edge.
7. **Wait** until the glue has set (the tube says how long; at least 10
   minutes before you pull on anything or turn the plate).
8. **Turn the plate over** along the exit edge, like closing a book, so that
   the wires come out under that edge. Hold it above the feet; a second
   person helps.
9. **Wires to the base.** Each bundle drops from its module to the base in a
   slack arc and is taped to the base 3–4 cm from the point below the module,
   on the side toward the breadboard. The disc leads do the same. Rules:
   - an arc is never taut: a taut wire carries the table's vibration to the
     sensor and pulls on the glue joint;
   - no wire touches the plate, another module or a disc;
   - from the tape onward the wires run on the base to the breadboard; cable
     ties on the base only;
   - a pull on the breadboard must end at the tape on the base, not at a
     module.
10. **Plate on its feet,** with a small piece of double-sided tape on each
    foot. Fix the breadboard and the Discovery board to the base.
11. **Check,** looking through the gap from the side and pressing lightly in
    the middle of the plate: no connector and no module touches the base, no
    wire is pinched under a foot, every arc is slack.

## After assembly

Run these in order and record them in the checklist (M2):

1. [t02](tests/t02_mux_scan.md): all sensors still found.
2. [t09](tests/t09_piezo_dc.md), on battery, the part "On the assembled
   plate": every disc and its leads survived the gluing, and it shows how
   close ordinary knocks come to the ADC limits.
3. [t06](tests/t06_noise.md) on the plate: the noise numbers the firmware will
   use. Compare each sensor with its breadboard run.
4. [t05](tests/t05_odr_sat.md), knock part: hardest knock on the top face
   right above each module, no axis at 15.5 g or more. Above a module is the
   worst case, and with the modules underneath it is a place people will hit.
5. [t07](tests/t07_capture.md) as T7, then [t10](tests/t10_piezo_time.md),
   then [t13](tests/t13_recovery.md).

What follows the tests is in the [roadmap](../ROADMAP.md).

## Keep fixed from now on

The calibration and the trained model describe this plate **as built**. If one
of these changes, calibrate again:

- the position or height of a foot;
- where a wire is taped to the base, or the shape of its arc;
- a module or a disc (replaced or re-glued).
