"""A brand stage: the speaker in a large card on the brand's own stage, the room softened behind, and the brand's
designed scenes above, each landing on a spoken word.

A stage kit is a folder with a `stage.json`, the kit's `stage.css` and `stage.js`, and any files its scenes use
(fonts, the brand's real logo). `[stage] kit` in altocue.toml names it. With a kit:

- the plate is framed to the card's shape, not the film's, so the face keeps its pixels (`picture_size`);
- the render lays the plate in the card, over a blurred, darkened copy of itself that fills the frame (`graph`);
- `altocue stage build` turns the project's `stage.html` (scenes, with cues such as `@[s020:million]` for the
  moment a word is said) into one composition that motion.json mounts, and refuses what a phone cannot read.

The kit is the brand's design system. Altocue holds no brand's look: the kit is a project input, like a logo.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .errors import AltocueError
from .project import Project, write_json

KIT_FILE = "stage.json"
SCENES_FILE = "stage.html"
NAME = "stage"
CUE = re.compile(r"@\[([A-Za-z0-9_-]+)(\$)?(?::([^\]#+\-]+?))?(?:#(\d+))?([+-][\d.]+)?\]")
FONT_SIZE = re.compile(r"font-size\s*:\s*([\d.]+)px")
DASHES = (chr(0x2014), chr(0x2013))
EDGE = 0.002  # the renderer hands a page its time cut to the millisecond, so a scene edge allows 2 ms


@dataclass(frozen=True)
class Card:
    x: int
    y: int
    w: int
    h: int
    radius: int = 40
    edge: str = ""
    edge_width: int = 0
    shadow: float = 0.5


@dataclass(frozen=True)
class Stage:
    root: Path
    name: str
    canvas: tuple[int, int]
    card: Card
    room_blur: float = 24.0
    room_dim: float = 0.55
    room_tint: str = "#000000"
    room_saturation: float = 0.8
    min_text_px: int = 36
    caption_min_px: int = 64
    caption_max_words: int = 4
    max_full: float = 10.0
    tail: float = 0.0
    files: list[str] = field(default_factory=list)
    spell: dict[str, str] = field(default_factory=dict)
    forbid: list[str] = field(default_factory=list)
    zone: dict[str, float] = field(default_factory=dict)


def _even(value: float) -> int:
    whole = int(round(value))
    return whole - whole % 2


def read_kit(folder: Path) -> Stage:
    path = folder / KIT_FILE
    if not path.is_file():
        raise AltocueError(f"No {KIT_FILE} in the stage kit {folder}.", fix="Point [stage] kit at a folder with stage.json, stage.css and stage.js. See docs/STAGE.md.")
    raw = json.loads(path.read_text())
    card = raw.get("card") or {}
    try:
        built = Card(
            int(card["x"]),
            int(card["y"]),
            _even(card["w"]),
            _even(card["h"]),
            int(card.get("radius", 40)),
            str(card.get("edge", "")),
            int(card.get("edge_width", 0)),
            float(card.get("shadow", 0.5)),
        )
    except KeyError as missing:
        raise AltocueError(f"The stage card in {path} has no {missing}.", fix='Give "card" an x, y, w and h in pixels of the film\'s canvas.') from None
    room, kind = raw.get("room") or {}, raw.get("type") or {}
    width, height = (int(v) for v in raw.get("canvas", (1080, 1920)))
    if built.x < 0 or built.y < 0 or built.x + built.w > width or built.y + built.h > height:
        raise AltocueError(f"The stage card in {path} leaves the {width}x{height} canvas.", fix="Move or shrink the card.")
    return Stage(
        root=folder,
        name=str(raw.get("name", folder.name)),
        canvas=(width, height),
        card=built,
        room_blur=float(room.get("blur", 24)),
        room_dim=float(room.get("dim", 0.55)),
        room_tint=str(room.get("tint", "#000000")),
        room_saturation=float(room.get("saturation", 0.8)),
        min_text_px=int(kind.get("min_px", 36)),
        caption_min_px=int(kind.get("caption_min_px", 64)),
        caption_max_words=int(kind.get("caption_max_words", 4)),
        max_full=float(raw.get("max_full_seconds", 10)),
        tail=float(raw.get("tail", 0)),
        files=[str(f) for f in raw.get("files", [])],
        spell={str(k): str(v) for k, v in (raw.get("spell") or {}).items()},
        forbid=[str(f) for f in raw.get("forbid", [])],
        zone={k: float(v) for k, v in (raw.get("zone") or {}).items() if k in ("left", "right", "top", "bottom")},
    )


def kit_folder(project: Project) -> Path | None:
    named = str(project.setting("stage", "kit", "") or "").strip()
    if not named:
        return None
    folder = Path(named).expanduser()
    return folder if folder.is_absolute() else (project.root / folder).resolve()


def load(project: Project) -> Stage | None:
    folder = kit_folder(project)
    if folder is None:
        return None
    stage = read_kit(folder)
    if stage.canvas != tuple(project.size):
        raise AltocueError(
            f"The stage kit is drawn for {stage.canvas[0]}x{stage.canvas[1]} and this film is {project.size[0]}x{project.size[1]}.", fix="Use a kit made for this aspect."
        )
    return stage


def picture_size(project: Project) -> tuple[int, int]:
    """The plate's size: the card's, when a stage holds the speaker in a card. The film's otherwise."""
    stage = load(project)
    return (stage.card.w, stage.card.h) if stage else tuple(project.size)  # type: ignore[return-value]


# ---------------------------------------------------------------- the picture: card, room, shadow and edge


def _rgb(value: str) -> tuple[int, int, int]:
    text = value.lstrip("#")
    return (int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16)) if len(text) >= 6 else (0, 0, 0)


def card_art(stage: Stage, scale: float, folder: Path) -> dict[str, Path]:
    """The card's mask, its soft shadow and its edge, as PNGs at the render's scale."""
    from PIL import Image, ImageDraw, ImageFilter

    folder.mkdir(parents=True, exist_ok=True)
    card = stage.card
    w, h, r = _even(card.w * scale), _even(card.h * scale), max(1, round(card.radius * scale))
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, w - 1, h - 1), radius=r, fill=255)
    paths = {"mask": folder / f"card-mask-{w}x{h}.png"}
    mask.save(paths["mask"])
    spread = max(2, round(46 * scale))
    shadow = Image.new("RGBA", (w + 4 * spread, h + 4 * spread), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle(
        (2 * spread, 2 * spread + spread // 2, 2 * spread + w, 2 * spread + h + spread // 2), radius=r, fill=(0, 0, 0, round(255 * card.shadow))
    )
    shadow = shadow.filter(ImageFilter.GaussianBlur(spread * 0.8))
    paths["shadow"] = folder / f"card-shadow-{w}x{h}.png"
    shadow.save(paths["shadow"])
    if card.edge and card.edge_width:
        edge = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        line = max(1, round(card.edge_width * scale))
        ImageDraw.Draw(edge).rounded_rectangle((0, 0, w - 1, h - 1), radius=r, outline=(*_rgb(card.edge), 255), width=line)
        paths["edge"] = folder / f"card-edge-{w}x{h}.png"
        edge.save(paths["edge"])
    return paths


def graph(stage: Stage, base: str, size: tuple[int, int], fps: int, next_input: int, folder: Path) -> tuple[list[str], list[str], str]:
    """Filters that turn the card-sized plate into the stage: the room softened to fill the frame, the card over it.

    Returns the extra inputs, the filter lines and the label of the stage picture.
    """
    width, height = size
    scale = width / stage.canvas[0]
    card = stage.card
    x, y, w, h = _even(card.x * scale), _even(card.y * scale), _even(card.w * scale), _even(card.h * scale)
    art = card_art(stage, scale, folder)
    spread = max(2, round(46 * scale))
    inputs = ["-loop", "1", "-framerate", str(fps), "-i", str(art["mask"]), "-loop", "1", "-framerate", str(fps), "-i", str(art["shadow"])]
    mask_in, shadow_in = next_input, next_input + 1
    tint = "0x{:02X}{:02X}{:02X}".format(*_rgb(stage.room_tint))
    blur = max(stage.room_blur * scale, 0.5)
    lines = [
        f"[{base}]split=2[stroom][stcard]",
        f"[stroom]scale={width}:{height}:force_original_aspect_ratio=increase:flags=bicubic,crop={width}:{height},gblur=sigma={blur:.2f},"
        f"eq=saturation={stage.room_saturation:.3f},format=yuv444p[stblur]",
        f"color=c={tint}:s={width}x{height}:r={fps},format=yuv444p[sttint]",
        f"[stblur][sttint]blend=all_mode=normal:all_opacity={stage.room_dim:.3f}:shortest=1[stroomd]",
        f"[stcard]scale={w}:{h}:flags=lanczos,format=yuva444p[stcardp]",
        f"[{mask_in}:v]scale={w}:{h},format=gray[stmask]",
        "[stcardp][stmask]alphamerge[stcarda]",
        f"[stroomd][{shadow_in}:v]overlay=x={x - 2 * spread}:y={y - 2 * spread}:shortest=1[stshad]",
        f"[stshad][stcarda]overlay=x={x}:y={y}:shortest=1",
    ]
    label = "stage"
    if "edge" in art:
        inputs += ["-loop", "1", "-framerate", str(fps), "-i", str(art["edge"])]
        lines[-1] += "[stcardo]"
        lines.append(f"[stcardo][{next_input + 2}:v]overlay=x={x}:y={y}:shortest=1,format=yuv420p[{label}]")
    else:
        lines[-1] += f",format=yuv420p[{label}]"
    return inputs, lines, label


def plate_box(project: Project, box: list[float]) -> list[float]:
    """A face box read off the plate (0 to 1 of the plate) as a box of the film (0 to 1 of the frame). With a stage the
    plate is the card, so a face found on it sits inside the card on screen. With none, the box is the same."""
    stage = load(project)
    if stage is None:
        return list(box)
    width, height = stage.canvas
    card = stage.card
    x, y, w, h = box
    return [(card.x + x * card.w) / width, (card.y + y * card.h) / height, w * card.w / width, h * card.h / height]


# ---------------------------------------------------------------- the scenes: cues, lint and the composition


def film_clock(project: Project) -> tuple[dict[str, tuple[float, float]], list[dict[str, Any]], float]:
    """Each segment's first and last film second, every kept word on the film's clock, and the cut's length."""
    from . import cut
    from .cut.snap import frame_count

    edl = project.edl()
    spans, frame = {}, 0
    for segment in edl.segments:
        frames = frame_count(segment.start, segment.end, edl.fps)
        spans[segment.id] = (frame / edl.fps, (frame + frames) / edl.fps)
        frame += frames
    words = [w for w in cut.map_words(project, edl) if w.get("kind", "word") == "word"]
    return spans, words, frame / edl.fps


def _plain(word: str) -> str:
    return re.sub(r"[^a-z0-9$%']", "", word.lower())


def resolve_cues(text: str, spans: dict[str, tuple[float, float]], words: list[dict[str, Any]]) -> str:
    """`@[s020:million]` is when "million" is first said in s020, `#1` the second time, `+0.2` a little after.
    `@[s020]` is the segment's first frame and `@[s020$]` the frame after its last."""

    def one(found: re.Match[str]) -> str:
        seg, tail, word, nth, offset = found.group(1), found.group(2), found.group(3), int(found.group(4) or 0), float(found.group(5) or 0)
        if seg not in spans:
            raise AltocueError(f"The cue {found.group(0)} names no segment of this cut.", fix=f"Use one of {', '.join(spans)}.")
        if tail:
            return f"{spans[seg][1] + offset:.3f}"
        if not word:
            return f"{spans[seg][0] + offset:.3f}"
        hits = [w["start"] for w in words if w["segment"] == seg and _plain(w["text"]) == _plain(word)]
        if len(hits) <= nth:
            raise AltocueError(f'The cue {found.group(0)}: "{word}" is said {len(hits)} time(s) in {seg}.', fix="Cue a word that is said, as the transcript spells it.")
        return f"{hits[nth] + offset:.3f}"

    return CUE.sub(one, text)


def visible_text(markup: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", re.sub(r"<(script|style)\b.*?</\1>", "", markup, flags=re.S))).strip()


def lint(stage: Stage, markup: str, css: str, spans: list[tuple[str, float, float, bool]]) -> list[str]:
    """What a phone would not read, or the brand would not sign. Empty when the stage is clean."""
    problems = []
    text = visible_text(markup)
    for dash in DASHES:
        if dash in text:
            problems.append(f"an {'em' if dash == DASHES[0] else 'en'} dash is on screen")
    small = sorted({float(v) for v in FONT_SIZE.findall(css + markup) if float(v) < stage.min_text_px})
    if small:
        problems.append(f"type under {stage.min_text_px} px: {', '.join(f'{v:g}' for v in small)} px. Nothing on a phone may be smaller")
    for wrong, right in stage.spell.items():
        if re.search(rf"\b{re.escape(wrong)}\b", text, re.I):
            problems.append(f'"{wrong}" on screen: it is spelled "{right}"')
    for word in stage.forbid:
        if re.search(rf"(?<![\w$]){re.escape(word)}(?!\w)", text, re.I):
            problems.append(f'"{word}" is on screen and the kit forbids it')
    for scene, start, end, full in spans:
        if full and end - start > stage.max_full + EDGE:
            problems.append(f"the full-screen scene {scene} lasts {end - start:.1f} s, over {stage.max_full:g} s: split it on a spoken word")
    return problems


SCENE = re.compile(r'<(?:div|section)\b[^>]*class="([^"]*\bsc\b[^"]*)"[^>]*\bid="([^"]+)"[^>]*\bdata-in="([\d.]+)"[^>]*\bdata-out="([\d.]+)"')


def scene_spans(markup: str) -> list[tuple[str, float, float, bool]]:
    return [(sid, float(a), float(b), "full" in cls.split()) for cls, sid, a, b in SCENE.findall(markup)]


def build(project: Project) -> dict[str, Any]:
    """Compile stage.html with the kit into motion/stage.html, and mount it in motion.json for the whole film."""
    stage = load(project)
    if stage is None:
        raise AltocueError("This project has no stage kit.", fix='Set [stage] kit = "<folder>" in altocue.toml.')
    source = project.root / SCENES_FILE
    if not source.is_file():
        raise AltocueError(f"No {SCENES_FILE} in the project.", fix="Write the scenes: markup, then one <script> of scene code. See docs/STAGE.md.")
    spans, words, total = film_clock(project)
    end = round(total + stage.tail, 6)
    plain = re.sub(r"<!--(?!sfx).*?-->\n?", "", source.read_text(), flags=re.S)  # notes in comments are not cues
    body = resolve_cues(plain, spans, words).replace("__TOTAL__", f"{total:.4f}").replace("__END__", f"{end:.4f}")
    if "@[" in body:
        raise AltocueError("A cue is not in a form Altocue reads: " + body[body.index("@[") :][:40], fix="Write cues as @[segment:word#n+seconds].")
    sfx = re.search(r"<!--sfx(.*?)-->", body, re.S)
    cues = json.loads(sfx.group(1)) if sfx else []
    body = re.sub(r"<!--sfx.*?-->\n?", "", body, flags=re.S)
    if "<script>" not in body:
        raise AltocueError(f"{SCENES_FILE} has no <script> of scene code.", fix="End the file with one <script> block, even an empty one.")
    cut_at = body.index("<script>")
    markup, scene_js = body[:cut_at], body[cut_at + 8 : body.rindex("</script>")]
    css = (stage.root / "stage.css").read_text()
    engine = (stage.root / "stage.js").read_text()
    problems = lint(stage, markup, css, scene_spans(markup))
    if problems:
        raise AltocueError("The stage is not ready:\n  " + "\n  ".join(problems), fix="Fix each line in stage.html or the kit, then build again.")
    cuts = [round(b, 6) for _, b in spans.values()]
    page = f"""<!doctype html>
<html>
  <body>
    <template>
      <style>
{css}
      </style>
<div id="st-root" data-composition-id="{NAME}" data-width="{stage.canvas[0]}" data-height="{stage.canvas[1]}">
{markup}
</div>
      <script>
{engine}
(function () {{ var ST = window.ST;
ST.cuts = {json.dumps(cuts)}; ST.total = {total:.4f}; ST.end = {end:.4f};
{scene_js}
}})();
window.ST.ready();
      </script>
    </template>
  </body>
</html>
"""
    (project.root / "motion").mkdir(exist_ok=True)
    (project.root / "motion" / f"{NAME}.html").write_text(page)
    assets = project.root / "motion" / NAME
    if assets.exists():
        shutil.rmtree(assets)
    assets.mkdir(parents=True)
    for name in stage.files:
        src = stage.root / name
        if not src.is_file():
            raise AltocueError(f"The stage kit lists {name}, which is not in {stage.root}.", fix="Add the file or take it out of stage.json.")
        shutil.copy(src, assets / Path(name).name)
    art = project.root / "stage"
    if art.is_dir():
        for f in sorted(art.iterdir()):
            if f.is_file():
                shutil.copy(f, assets / f.name)
    for ref in set(re.findall(rf"compositions/{NAME}/([\w.\-]+)", page)):
        if not (assets / ref).exists():
            raise AltocueError(f"The stage names compositions/{NAME}/{ref}, which is not in the kit or the project's stage/ folder.", fix="Add the file.")
    motion_file = project.root / "motion.json"
    motion = json.loads(motion_file.read_text()) if motion_file.exists() else {}
    items = [i for i in motion.get("items", []) if not (i.get("type") == "composition" and i.get("file") == f"motion/{NAME}.html")]
    items.insert(0, {"type": "composition", "file": f"motion/{NAME}.html", "start": 0.0, "end": "film", "tail": stage.tail, "under_captions": True})
    motion["items"] = items
    motion["sfx"] = {"house": False, "cues": cues} if cues or not motion.get("sfx") else motion["sfx"]
    write_json(motion_file, motion)
    report = {
        "kit": str(stage.root),
        "name": stage.name,
        "cut": round(total, 4),
        "film": end,
        "scenes": len(scene_spans(markup)),
        "sound_cues": len(cues),
        "card": stage.card.__dict__,
    }
    write_json(project.work / "stage.json", report)
    return report


def check_captions(project: Project, stage: Stage) -> list[str]:
    """The brand's caption style against the stage's minimums."""
    from . import brand as brands

    style = brands.load(project).caption
    problems = []
    if int(style.get("size", 0)) < stage.caption_min_px:
        problems.append(f"captions are {style.get('size')} px; the stage asks for {stage.caption_min_px} px at least")
    if int(style.get("max_words", 99)) > stage.caption_max_words:
        problems.append(f"caption pages hold {style.get('max_words')} words; the stage asks for {stage.caption_max_words} at most")
    return problems


def add_arguments(name: str, parser: argparse.ArgumentParser) -> None:
    parser.add_argument("action", nargs="?", default="build", choices=("build", "check", "show"), help="build the composition, check it, or show the kit")
    parser.add_argument("--project", "-p", default=".")


def run(args: argparse.Namespace) -> int:
    project = Project.open(args.project)
    stage = load(project)
    if stage is None:
        raise AltocueError("This project has no stage kit.", fix='Set [stage] kit = "<folder>" in altocue.toml.')
    if args.action == "show":
        print(
            json.dumps(
                {"kit": str(stage.root), "name": stage.name, "card": stage.card.__dict__, "min_text_px": stage.min_text_px, "caption_min_px": stage.caption_min_px},
                indent=1,
            )
        )
        return 0
    problems = check_captions(project, stage)
    if args.action == "check":
        source = project.root / SCENES_FILE
        markup = source.read_text() if source.is_file() else ""
        problems += lint(stage, markup.split("<script>")[0], (stage.root / "stage.css").read_text(), scene_spans(markup))
        for line in problems:
            print(f"  fail  {line}")
        print("Stage check: clean." if not problems else f"Stage check: {len(problems)} to fix.")
        return 1 if problems else 0
    if problems:
        raise AltocueError("The captions break the stage's minimums:\n  " + "\n  ".join(problems), fix="Change the brand's caption size or words per page.")
    report = build(project)
    print(
        f"{report['name']}: {report['scenes']} scenes, cut {report['cut']} s, film {report['film']} s, {report['sound_cues']} sound cues."
        f" motion.json mounts motion/{NAME}.html."
    )
    return 0
