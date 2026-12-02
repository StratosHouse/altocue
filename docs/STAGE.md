# Brand stages: the speaker in a card, on your brand's own stage

A podcast or interview clip shot wide (16:9) loses its speaker when it is cropped to 9:16, and graphics laid over the
raw footage look like a template. A brand stage keeps the speaker large, in a card, with the room softened behind
them to fill the frame, and puts the brand's own designed scenes above, each landing on a spoken word.

Everything runs through Altocue's own stages. Nothing lives in a side script.

## 1. A stage kit

A folder with:

- `stage.json`: the card, the room, the safe zone, the type floor, the tail after the last word, and the words the
  brand must never show or must spell one way.
- `stage.css` and `stage.js`: the brand's look and a time-driven engine. Start from `examples/stage-kits/plain/`.
- The files its scenes use: the brand's font and real logo, listed in `"files"`.

```json
{
  "name": "Plain stage",
  "canvas": [1080, 1920],
  "card": {"x": 40, "y": 780, "w": 1000, "h": 1020, "radius": 44, "edge": "#FFFFFF", "edge_width": 2, "shadow": 0.6},
  "room": {"blur": 30, "dim": 0.58, "tint": "#101114", "saturation": 0.75},
  "zone": {"left": 0.06, "right": 0.94, "top": 0.115, "bottom": 0.79},
  "type": {"min_px": 36, "caption_min_px": 64, "caption_max_words": 4},
  "max_full_seconds": 10,
  "tail": 3.0,
  "files": ["fonts/Brand.ttf", "logos/brand-white.png"],
  "spell": {"Stephens": "Stevens"},
  "forbid": ["49%"]
}
```

The kit is your brand's design system and a project input, like a logo: it does not belong in Altocue.

## 2. Point a project at it

```toml
[stage]
kit = "/path/to/kit"
```

With a kit:

- `altocue frame` solves each shot's crop for the card's shape (1000 x 1020 above), not the film's, so a face in a
  wide shot keeps its pixels. A shot change inside one line can get its own crop: split the segment where the camera
  cuts, end to start in the same clip. That join is a seam, a change of picture with no cut in the sound, so a word
  may run across it and a caption may hold across it.
- `altocue plate` builds the picture at the card's size.
- `altocue render` lays the plate in the card over a blurred, darkened copy of itself that fills the frame, with the
  card's shadow and edge, then the graphics and captions over it at the film's size.
- Captions keep to the kit's safe zone, so they sit under the chin, not under the app's buttons.

## 3. The scenes: `stage.html`

Markup, then one `<script>` of scene code. A scene is `<div class="sc" id="x" data-in="..." data-out="...">`; a
`full` scene covers the card. Times are cues on what was said:

| Cue | Means |
| --- | --- |
| `@[s002:million]` | when "million" is first said in segment s002 |
| `@[s002:$10#1]` | the second "$10" in s002 |
| `@[s002:sell#1+0.2]` | 0.2 s after the second "sell" |
| `@[s002]`, `@[s002$]` | the segment's first frame, the frame after its last |
| `__TOTAL__`, `__END__` | the cut's length, and the film's with the tail |

Sound effects go in a comment, with the same cues: `<!--sfx [{"file": "sfx/pop.wav", "at": @[s002:$10], "under_db": 10}]-->`.

`altocue stage build` resolves the cues, writes `motion/stage.html` and mounts it in motion.json for the whole film.
It refuses, before anything renders:

- type under the kit's floor (36 px by default): nothing a phone cannot read;
- an em or en dash on screen;
- a misspelled name from `spell`, or a word from `forbid` (a figure nobody said, a date that changed);
- a full scene longer than `max_full_seconds`: split it on a spoken word.

`altocue stage check` lists the same problems without building, and checks the brand's captions against the kit's
minimums (64 px, four words a page). `altocue stage show` prints the kit in use.

## 4. The film inside a real device

`altocue deliver --device BEZEL.png --device-cover cover.jpg --device-name reel-iphone` adds, in `deliver/device/`:

- `reel-iphone-frame.png` and `.json`: the bezel, with its screen measured from its pixels (the transparent hole that
  holds the centre: its box and the corner radius of the circle that best follows its edge), and the box the film
  fills inside it, whole and centred, never cropped;
- `reel-iphone-poster.png`: the cover inside the device, on a transparent background;
- `reel-iphone-1080x1350.mp4`: the film playing inside the device, centred on the stage colour.

Altocue ships no bezel. Use the maker's own file (Apple: Design Resources, Product Bezels) and read its terms: Apple's
bezel licences are written for marketing apps, and their guidelines ask for the device as is, with nothing laid over it.
Never draw a phone or generate one.
