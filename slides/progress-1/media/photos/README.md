# Photos for the deck

The slides look for these files, under exactly these names, when the deck
loads. A photo that is there is shown; a missing one leaves a grey box with
its name, and the optional one leaves nothing. Nothing in the deck has to be
edited when a photo is added.

All photos but two show the state **before assembly**: nothing is glued, the
parts lie on top of the plate, and the paper template is the first one, with
the piezo circles at the inner grid crossings. The captions on the slides
say so. The plate was assembled on 16 December 2026; `plate-after.jpg` and
`wiring.jpg` show it finished.

| File | What it shows | Shown on | State |
|---|---|---|---|
| `module-forward.jpg` | One GY-BMI160 module held over the paper template, component side, with its four-wire connector standing upright and the red CS link wire | 10, Assembly | there |
| `module-backward.jpg` | The same module from the other side, with the yellow SAO link wire | 10, Assembly | there |
| `piezo.jpg` | One piezo disc: red lead on the ceramic, yellow lead on the brass rim (1760 × 1152) | 10, Assembly | there |
| `plate-before.jpg` | Top view of the acrylic plate on the hand-drawn paper template (3 × 3 grid, labels I0–I8, circles at the four first piezo positions), nothing glued. It also serves as the template photo; there is no `template.jpg` | 10, Assembly, turned by 180° so that the labels read upright | there |
| `base-feet.jpg` | Side view: the plate on its foam feet above the corrugated base, before assembly | 10, Assembly | there |
| `plate-after.jpg` | The finished plate from above, 24 December 2026: modules, discs and wires seen through the acrylic, with the numbered knock points | 10, Assembly; slide 12 of the final deck | there |
| `plate-underside.jpg` | Not taken: the finished plate is not to be moved, and `plate-after.jpg` shows the parts through it. The final deck has no place for it | 10, Assembly | not taken: grey box |
| `wiring.jpg` | The wires from the edge of the plate over the breadboards to the Discovery board, 24 December 2026, from above, with the bag of 乖乖 (the snack put beside machines so that they behave); the label on the USB hub is blurred | 10, Assembly; slide 12 of the final deck | there |
| `avatar.jpg` | The laptop screen with the avatar answering a knock, the plate in the same picture if possible. Nothing else on the screen | 14, Live demo | **to take**: grey box |
| `breadboard.jpg` | The two breadboards with the multiplexer, the piezo front end and the wiring, seen at an angle | 21, backup: one piezo channel on the breadboard | there |
| `knock.jpg` (optional) | A knock in progress | 2, Goal and benchmarks | not taken: the slide closes the gap |
| `setup.jpg` | The whole setup from above before gluing | no slide since 17 December | there, unused |
| `base-feet-single.jpg` | Close-up of one foot, five stacked foam squares | no slide since 17 December | there, unused |

## Format

- JPEG, landscape, 2048 × 1152 (16 : 9), metadata removed (phones store the
  place and the device in it).
- The frames on the slides are 16 : 9. A photo with another shape, such as
  `piezo.jpg`, is cropped around its centre, so keep the subject in the
  middle.
- No faces, names, screens with private content or addresses in the picture.

## Adding or changing a photo

Copy the file here under its name and reload the deck. To see every slide as
an image: `python3 slides/progress-1/tools/check_deck.py --shots`, then look
at slides 2, 10, 14 and 21 in `slides/progress-1/out/shots/`. Export the PDF
again afterwards (`tools/export_pdf.py`).

In `index.html` a photo is one line:

```html
<figure class="photo" data-photo="setup.jpg" data-what="whole setup"><figcaption>…</figcaption></figure>
```

`data-what` is the text of the grey box. `data-optional` makes a missing
photo disappear instead of leaving a box. `data-rotate="180"` shows the photo
turned upside down.
