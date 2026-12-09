# Photos for the deck

Put the photos in this folder under exactly these names. The slides look for
them when the deck loads: a photo that is there is shown, a missing one
leaves a grey box with its name (the two optional ones leave nothing).
Nothing in the deck has to be edited.

| File | Shot | Shown on |
|---|---|---|
| `breadboard.jpg` | The breadboard with the multiplexer and the piezo front end | Backup: one piezo channel on the breadboard |
| `module.jpg` | One soldered GY-BMI160 module, close up | 11, Assembly |
| `piezo.jpg` (optional) | One piezo disc with its leads | Backup: one piezo channel on the breadboard |
| `plate-before.jpg` | The plate with modules and discs laid out, before gluing | 11, Assembly |
| `plate-after.jpg` | The plate after gluing, wires routed | 11, Assembly |
| `template.jpg` | The paper template under the plate | 11, Assembly |
| `base-feet.jpg` | The base with the foam feet, side view | 11, Assembly |
| `setup.jpg` | The whole setup from above | 11, Assembly |
| `knock.jpg` (optional) | A knock in progress | 2, Goal and benchmarks |

## Format

- JPEG, landscape, 1920 px wide, metadata removed (phones store the place
  and the device in it).
- The frames are 3 : 2 on slide 11 and on the backup slide, and 4 : 3 on
  slide 2. A photo with another shape is cropped around its centre, so keep
  the subject in the middle.
- No faces, names, screens with private content or addresses in the picture.

## Check

Serve the deck and look at slides 2 and 11 and the last backup slide. To see
every slide as an image: `python3 slides/progress-1/tools/check_deck.py --shots`.

`piezo.jpg` and `knock.jpg` are optional: if one is missing, its place closes
up. To get a grey box for them too, remove `data-optional` from their
`<figure>` in `index.html`.
