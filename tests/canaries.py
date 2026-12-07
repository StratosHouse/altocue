"""Clips with planted faults, plus clean controls. Everything is generated at test time.

The speech is a synthetic voice-like signal and the transcriber is faked, so no footage
and no model are needed. Each canary names the gate that must fire. `score` reports recall
and false alarms the way a review report would.
"""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from altocue import ffmpeg, platforms
from altocue import frame as _frame  # noqa: F401  QA reaches the face model through frame, which imports cut.hand. Load it before `fakes` stands in for cut.
from altocue.generate import import_asset
from altocue.models import Clip, Edl, GateResult, Segment, Word
from altocue.project import Project, write_json

FPS = 30
WIDTH, HEIGHT = 1080, 1920
SECONDS = 6.0
END_AIR = 0.3  # a clean clip leaves a beat after its last word, as a clean edit does
RATE = 48000
# A tall project that names no platform is held to the vertical zone, so a clean canary keeps its text inside it.
ZONE = platforms.PLATFORMS["vertical"].zone
SAFE_Y = 0.61  # above the foot of the zone, and under the top 60% of the frame, which the text reader also reads on its own with the face in it
HEAD_Y = round(ZONE["top"] + 0.005, 3)  # just inside the top of the zone
TEXT_SIZE = 72
TEXT_FITS = int(2 * min(0.5 - ZONE["left"], ZONE["right"] - 0.5) * WIDTH) - 8  # the widest text that stays in the zone when centred on the frame
FACE_Y = 0.34
SCRIPT = "the first thing you need is a plan and the second thing you need is a reason to keep going".split()
RUSHED = SCRIPT + "when the plan stops working and nobody is watching you do it".split()  # 320 words a minute, past reading
PHRASE_AT = 12
PHRASE = ["you", "need", "is"]
CLAIMING = "i tried this serum for a month and it changed my life so i bought two more and my results keep getting better every day".split()
HOST_PROMPT = "A woman holds the bottle up to the window, handheld, ending on the label."
LABEL = "AI-generated actor"
LABEL_ITEM = {"type": "chip", "text": LABEL, "start": 0.0, "end": SECONDS}
LABEL_BURN = (LABEL, HEAD_Y, 0.0, SECONDS)
MUST_SAY = "## Must say\n\n"


OWED = {
    "file": "music/track.mp3",
    "title": "Night Tide",
    "kind": "audio",
    "licence": "CC-BY-4.0",
    "credit": "Night Tide by Ana, CC BY 4.0, https://example.test/night-tide",
}


def fill(first: int, last: int, color: str = "0x2a6f97") -> str:
    """A plain coloured shot over those frames. An insert with its own picture, as far as any gate can tell."""
    return f"drawbox=color={color}:t=fill:enable='between(n,{first},{last})'"


def strobe(every: int, color: str = "white", box: str = "") -> str:
    """Half of each `every` frames painted over, so two opposing changes every `every` frames."""
    return f"drawbox={box}color={color}:t=fill:enable='lt(mod(n,{every}),{every // 2})'"


def freeze(first: int, last: int) -> str:
    return f"split[fa][fb];[fa][fb]freezeframes=first={first}:last={last}:replace={first}"


def doubled(words: list[str], at: int = PHRASE_AT, phrase: list[str] = PHRASE) -> list[str]:
    return words[:at] + phrase + phrase + words[at + len(phrase) :]


@dataclass
class Recipe:
    """What to plant. Every default produces a clean, correctly mastered clip."""

    vf: str = ""
    seconds: float = SECONDS
    tail: float = 0.0
    tail_color: str = "0x0b1a2b"
    gain_db: float = 0.0
    steps: list[tuple[float, float, float]] = field(default_factory=list)
    gaps: list[tuple[float, float]] = field(default_factory=list)
    expected: list[str] | None = None
    heard: list[str] | None = None
    caption_words: list[str] | None = None
    caption_y: float = SAFE_Y
    burn_captions: bool = True
    labels: list[str] = field(default_factory=list)
    rate: int = FPS
    tags: bool = True
    pix_fmt: str = "yuv420p"
    keep_seconds: float | None = None
    rules: dict[str, Any] | None = None
    items: list[dict[str, Any]] = field(default_factory=list)
    burn_text: list[tuple[str, float, float, float]] = field(default_factory=list)
    face: bool = True
    plate: bool = False
    assets: list[dict[str, Any]] = field(default_factory=list)
    credits_txt: bool = False
    performer: str = ""
    exempt: str = ""
    brief: str = ""
    inserts: list[dict[str, Any]] = field(default_factory=list)
    end_air: float = END_AIR
    shots: list[float] | None = None  # seconds each kept segment lasts, in place of three equal thirds
    pause: tuple[float, float] | None = None  # a kept pause: the voice stops and no word is timed inside it
    burst: tuple[float, float] | None = None  # a cough-like noise at speech level, planted in the pause


@dataclass
class Case:
    name: str
    gate: str
    recipe: Recipe
    also: tuple[str, ...] = ()

    @property
    def clean(self) -> bool:
        return not self.gate


INSERT = {"file": "broll.mp4", "start": 3.0, "end": 5.0}  # frames 90 to 149 at 30 fps, clear of the hook

CANARIES = [
    Case("black flash, two frames", "black_frames", Recipe(vf="drawbox=color=black:t=fill:enable='between(n,90,91)'")),
    Case("black flash, one frame", "black_frames", Recipe(vf="drawbox=color=black:t=fill:enable='eq(n,90)'")),
    Case("doubled phrase in the expected transcript", "doubled_phrase", Recipe(expected=doubled(SCRIPT), heard=doubled(SCRIPT))),
    Case("doubled phrase only in the render", "doubled_phrase", Recipe(heard=doubled(SCRIPT)), also=("words",)),
    Case("6 LU drop, whole file", "loudness", Recipe(gain_db=-6.0)),
    Case("6 LU drop, one section", "loudness", Recipe(steps=[(3.0, 6.0, -6.0)])),
    Case("caption over the face", "face_clear", Recipe(caption_y=FACE_Y, plate=True)),
    Case("frozen section", "frozen_frames", Recipe(vf=freeze(90, 135))),
    Case("dead air in the middle", "silence", Recipe(gaps=[(2.3, 4.0)])),
    Case("cut opens on silence", "cut_sound", Recipe(gaps=[(2.0, 2.7)])),
    Case("a shot too brief to read", "short_shots", Recipe(shots=[2.8, 0.3, 2.9])),
    Case("the film stops on its last word", "ends_cold", Recipe(end_air=0.0)),
    Case("a cough in a kept pause", "stray_sounds", Recipe(pause=(2.6, 3.4), burst=(2.85, 3.1))),
    Case("hot master", "true_peak", Recipe(gain_db=11.0), also=("loudness",)),
    Case("short render", "duration", Recipe(keep_seconds=5.0), also=("silence", "ends_cold")),
    Case("wrong frame rate", "format", Recipe(rate=25), also=("duration",)),
    Case("no colour tags", "format", Recipe(tags=False)),
    Case("words lost in the render", "words", Recipe(heard=SCRIPT[:12]), also=("doubled_phrase",)),
    Case("caption text invented", "captions_match", Recipe(caption_words=["free", "money", "for", "everyone"] + SCRIPT[4:])),
    Case("captions too quick to read", "caption_speed", Recipe(expected=RUSHED, heard=RUSHED)),
    Case("a line the brief requires is never said", "brief_coverage", Recipe(brief=f"# Brief\n\n{MUST_SAY}- the free plan never expires\n")),
    Case("five flashes a second across the picture", "flash_rate", Recipe(vf=strobe(6))),
    Case("five saturated red flashes a second", "flash_rate", Recipe(vf=strobe(6, "0xff0000"))),
    Case("the next shot a frame early at the end of an insert", "stray_frames", Recipe(inserts=[INSERT], vf=fill(90, 148))),
    Case("the last shot a frame late into an insert", "stray_frames", Recipe(inserts=[INSERT], vf=fill(91, 149))),
    Case("a frame of something else at an insert edge", "stray_frames", Recipe(inserts=[INSERT], vf=f"{fill(90, 149)},{fill(89, 89, '0xff3322')}")),
    Case("CC BY music with no credits file", "credits", Recipe(assets=[OWED])),
    Case(
        "banned word in a graphic",
        "rules_strings",
        Recipe(rules={"banned": ["guaranteed"]}, items=[{"type": "chip", "text": "Guaranteed results", "start": 1.0, "end": 2.0}]),
    ),
    Case(
        "banned word in the picture",
        "rules_ocr",
        Recipe(rules={"banned": ["guaranteed"]}, burn_text=[("GUARANTEED RESULTS", 0.2, 3.0, 4.0)]),
    ),
    Case(
        "required line missing",
        "rules_strings",
        Recipe(rules={"required": [{"id": "free-terms", "when_spoken": "plan", "on_screen": "terms apply"}]}),
        also=("rules_ocr",),
    ),
    Case(
        "graphic outside the safe zone",
        "safe_zone",
        Recipe(items=[{"type": "chip", "text": "Follow this plan", "start": 1.0, "end": 3.0}], burn_text=[("Follow this plan", 0.94, 1.0, 3.0)]),
    ),
    Case(
        "labelled synthetic host claims experience in speech and captions",
        "claims",
        Recipe(performer=HOST_PROMPT, expected=CLAIMING, heard=CLAIMING, items=[LABEL_ITEM], burn_text=[LABEL_BURN]),
    ),
    Case(
        "synthetic host told to claim experience in the prompt",
        "claims",
        Recipe(
            performer='She looks at the lens and says: "I bought this and it worked for me." Handheld, ending on her face.',
            items=[LABEL_ITEM],
            burn_text=[LABEL_BURN],
        ),
    ),
    Case(
        "synthetic host captioned as a buyer",
        "claims",
        Recipe(
            performer=HOST_PROMPT,
            items=[LABEL_ITEM, {"type": "chip", "text": "Verified buyer", "start": 2.0, "end": 4.0}],
            burn_text=[LABEL_BURN, ("Verified buyer", 0.2, 2.0, 4.0)],
        ),
    ),
    Case("synthetic performer with no disclosure", "disclosure", Recipe(performer=HOST_PROMPT)),
    Case(
        "disclosure that flashes past",
        "disclosure",
        Recipe(performer=HOST_PROMPT, items=[{**LABEL_ITEM, "end": 0.5}], burn_text=[(LABEL, HEAD_Y, 0.0, 0.5)]),
        also=("text_readable",),
    ),
    Case(
        "graphic gone before it can be read",
        "text_readable",
        Recipe(items=[{"type": "quote", "text": "Twelve whole words sit in this quote and it leaves after one second", "start": 1.0, "end": 2.0}]),
    ),
]

CONTROLS = [
    Case("clean control", "", Recipe(plate=True)),
    Case("clean, dark end card", "", Recipe(tail=1.5)),
    Case("clean, planned silent b-roll", "", Recipe(gaps=[(2.0, 4.0)], labels=["", "broll", ""])),
    Case("clean, a kept pause", "", Recipe(pause=(2.6, 3.4))),
    Case("clean, planned hold", "", Recipe(vf=freeze(62, 118), labels=["", "hold", ""])),
    Case("clean, credited music", "", Recipe(assets=[OWED], credits_txt=True)),
    Case(
        "clean, rules met",
        "",
        Recipe(
            rules={
                "banned": ["guaranteed"],
                "spellings": ["Altocue"],
                "required": [{"id": "plan-card", "when_spoken": "plan", "on_screen": "free plan"}],
            },
            items=[{"type": "chip", "text": "Altocue free plan", "start": 0.0, "end": 6.0}],
            burn_text=[("Altocue free plan", HEAD_Y, 0.0, 6.0)],
        ),
    ),
    Case("clean, labelled synthetic host", "", Recipe(performer=HOST_PROMPT, items=[LABEL_ITEM], burn_text=[LABEL_BURN])),
    Case("clean, recorded exemption", "", Recipe(performer=HOST_PROMPT, exempt="Audio-only ad, the picture is a placeholder.")),
    Case("clean, a real speaker may say what they tried", "", Recipe(expected=CLAIMING, heard=CLAIMING)),
    Case("clean, three flashes a second", "", Recipe(vf=strobe(10))),
    Case("clean, a small corner blinking fast", "", Recipe(vf=strobe(6, box="x=0:y=0:w=150:h=150:"))),
    Case("clean, an insert with hard edges", "", Recipe(inserts=[INSERT], vf=fill(90, 149))),
    Case("clean, an insert that matches its neighbours", "", Recipe(inserts=[INSERT])),
    Case("clean, an insert that arrives by a dissolve", "", Recipe(inserts=[{**INSERT, "in": {"type": "dissolve", "duration": 0.2}}], vf=fill(91, 149))),
    Case("clean, the brief's lines are all said", "", Recipe(brief=f"# Brief\n\n{MUST_SAY}- you need a plan\n- a reason to keep going\n")),
    Case(
        "clean, graphic held long enough to read",
        "",
        Recipe(items=[{"type": "quote", "text": "Twelve whole words sit in this quote and it stays for five seconds", "start": 0.5, "end": 5.5}]),
    ),
]


def font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    return ImageFont.load_default(size=size)


def draw_face(canvas: Image.Image) -> None:
    """A soft cartoon face. Blurred, it is enough for YuNet to find."""
    width, height = canvas.size
    cx, cy, r = width // 2, int(height * FACE_Y), 230
    layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    d.ellipse((cx - r, cy - int(r * 1.3), cx + r, cy + int(r * 1.3)), fill=(205, 145, 110, 255))
    d.pieslice((cx - r - 12, cy - int(r * 1.48), cx + r + 12, cy + int(r * 0.35)), 180, 360, fill=(38, 28, 28, 255))
    for side in (-1, 1):
        ex, ey = cx + side * 96, cy + 8
        d.ellipse((ex - 50, ey - 27, ex + 50, ey + 27), fill=(245, 245, 245, 255))
        d.ellipse((ex - 25, ey - 25, ex + 25, ey + 25), fill=(30, 22, 18, 255))
    d.line((cx - 8, cy + 30, cx - 22, cy + 100, cx + 10, cy + 104), fill=(150, 95, 70, 255), width=8)
    d.arc((cx - 95, cy + 100, cx + 95, cy + 205), 20, 160, fill=(170, 60, 75, 255), width=22)
    canvas.alpha_composite(layer.filter(ImageFilter.GaussianBlur(5)))


def text_plate(text: str, y: float) -> Image.Image:
    """White text on a dark panel, centred at a height, as a full-size overlay. A line too wide for the safe zone is set smaller."""
    plate = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    d = ImageDraw.Draw(plate)
    size = TEXT_SIZE
    while True:
        face = font(size)
        box = d.textbbox((0, 0), text, font=face)
        w, h = box[2] - box[0], box[3] - box[1]
        if w <= TEXT_FITS or size <= 40:
            break
        size -= 2
    x, top = (WIDTH - w) // 2, int(y * HEIGHT)
    d.rectangle((x - 30, top - 26, x + w + 30, top + h + 34), fill=(8, 13, 19, 235))
    d.text((x - box[0], top - box[1]), text, font=face, fill=(255, 255, 255, 255))
    return plate


def voice(seconds: float) -> np.ndarray:
    """Something ebur128 treats like steady speech: voiced harmonics with a syllable rhythm."""
    t = np.arange(int(seconds * RATE)) / RATE
    tone = sum(np.sin(2 * np.pi * f * t) * a for f, a in ((140, 1.0), (280, 0.7), (560, 0.5), (1200, 0.35), (2600, 0.2)))
    return (tone * (0.72 + 0.28 * np.sin(2 * np.pi * 3.7 * t))).astype(np.float32)


def write_audio(path: Path, recipe: Recipe, seconds: float) -> None:
    signal = voice(seconds)
    probe = ffmpeg.write_wav(path, signal * 0.1, RATE)
    gain = 10 ** ((-14.0 - ffmpeg.loudness(probe)["integrated"]) / 20) * 0.1
    signal = signal * gain * 10 ** (recipe.gain_db / 20)
    for start, end, db in recipe.steps:
        signal[int(start * RATE) : int(end * RATE)] *= 10 ** (db / 20)
    for start, end in recipe.gaps:
        signal[int(start * RATE) : int(end * RATE)] = 0
    if recipe.pause:
        level = float(np.sqrt(np.mean(signal**2)))
        signal[int(recipe.pause[0] * RATE) : int(recipe.pause[1] * RATE)] = 0
        if recipe.burst:
            a, b = int(recipe.burst[0] * RATE), int(recipe.burst[1] * RATE)
            noise = np.random.default_rng(7).standard_normal(b - a).astype(np.float32)
            signal[a:b] = np.clip(noise, -2.0, 2.0) * np.hanning(b - a).astype(np.float32) * level
    if recipe.gain_db > 0:
        pcm = (signal * 32767).clip(-32768, 32767).astype("<i2")
        import wave

        with wave.open(str(path), "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(RATE)
            handle.writeframes(pcm.tobytes())
    else:
        ffmpeg.write_wav(path, signal, RATE)


def pages_from(words: list[str], seconds: float) -> list[dict[str, Any]]:
    pages, size = [], 4
    span = seconds / max(1, len(words))
    for i in range(0, len(words), size):
        chunk = words[i : i + size]
        start = round(i * span, 3)
        pages.append(
            {
                "start": start,
                "end": round((i + len(chunk)) * span, 3),
                "segment": f"s{min(2, int(start // 2)) + 1}",
                "words": [{"text": w, "start": round((i + n) * span, 3), "end": round((i + n + 1) * span, 3)} for n, w in enumerate(chunk)],
            }
        )
    return pages


def render(path: Path, recipe: Recipe, work: Path, pages: list[dict[str, Any]]) -> None:
    seconds = recipe.keep_seconds or recipe.seconds
    total = seconds + recipe.tail
    audio = work / "voice.wav"
    write_audio(audio, recipe, total)
    plate = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    if recipe.face:
        draw_face(plate)
    plate.save(work / "face.png")
    inputs = [
        "-f",
        "lavfi",
        "-i",
        f"color=c=0x7f8c99:s={WIDTH // 4}x{HEIGHT // 4}:r={recipe.rate}:d={total},noise=alls=9:allf=t+u,scale={WIDTH}:{HEIGHT}:flags=neighbor",
        "-i",
        str(audio),
        "-loop",
        "1",
        "-r",
        str(recipe.rate),
        "-t",
        str(total),
        "-i",
        str(work / "face.png"),
    ]
    graph = ["[0:v][2:v]overlay=format=auto:shortest=1[v0]"]
    last, next_input, n = "v0", 3, 0
    burn: list[tuple[str, float, float, float]] = list(recipe.burn_text)
    if recipe.burn_captions:
        burn += [(" ".join(w["text"] for w in p["words"]), recipe.caption_y, p["start"], p["end"]) for p in pages]
    for text, y, start, end in burn:
        image = work / f"text{n}.png"
        text_plate(text, y).save(image)
        inputs += ["-loop", "1", "-r", str(recipe.rate), "-t", str(total), "-i", str(image)]
        graph.append(f"[{last}][{next_input}:v]overlay=format=auto:enable='between(t,{start},{end})'[t{n}]")
        last, next_input, n = f"t{n}", next_input + 1, n + 1
    if recipe.vf:
        graph.append(f"[{last}]{recipe.vf}[fx]")
        last = "fx"
    if recipe.tail:
        graph.append(f"[{last}]drawbox=color={recipe.tail_color}:t=fill:enable='gte(t,{seconds})'[end]")
        last = "end"
    if recipe.tags:  # output flags alone are dropped after a filter graph on ffmpeg 8.1
        graph.append(f"[{last}]setparams=range=tv:colorspace=bt709:color_primaries=bt709:color_trc=bt709[tagged]")
        last = "tagged"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", *inputs, "-filter_complex", ";".join(graph), "-map", f"[{last}]", "-map", "1:a", "-t", str(total),
         "-c:v", "libx264", "-preset", "ultrafast", "-crf", "18", "-pix_fmt", recipe.pix_fmt,
         "-c:a", "aac", "-b:a", "256k", "-ar", str(RATE), str(path)],
        check=True,
    )  # fmt: skip


@dataclass
class Built:
    case: Case
    project: Project
    file: Path
    expected: list[str]
    mapped: list[dict[str, Any]]
    heard: list[Word]


def timed(words: list[str], seconds: float, air: float = END_AIR, pause: tuple[float, float] | None = None) -> list[tuple[str, float, float]]:
    if pause:  # the words either side share the time out of the pause, so none is timed inside it
        talk = seconds - air - (pause[1] - pause[0])
        before = round(len(words) * pause[0] / talk)
        head = timed(words[:before], pause[0], 0.0)
        tail = [(w, round(a + pause[1], 3), round(b + pause[1], 3)) for w, a, b in timed(words[before:], seconds - pause[1], air)]
        return head + tail
    span = (seconds - air) / max(1, len(words))
    return [(w, round(i * span, 3), round((i + 1) * span, 3)) for i, w in enumerate(words)]


def build(case: Case, root: Path) -> Built:
    recipe = case.recipe
    root.mkdir(parents=True, exist_ok=True)
    project = Project.create(root / "project", aspect="9:16")
    work = project.work / "canary"
    work.mkdir(parents=True, exist_ok=True)
    expected = recipe.expected or SCRIPT
    heard = recipe.heard or expected
    caption_words = recipe.caption_words or [w for w in expected]
    pages = pages_from(caption_words, recipe.seconds)
    file = project.out / "final.mp4"
    render(file, recipe, work, pages)
    if recipe.plate:
        render(project.work / "plate.mp4", replace(recipe, burn_captions=False, burn_text=[]), work, pages)

    source = file
    if recipe.performer:
        source = import_asset(project, file=file, shot="host", prompt=recipe.performer, model="seedance_2_5", cost=0, synthetic=["person"], out=lambda _: None)
    if recipe.exempt:
        config = project.root / "altocue.toml"
        config.write_text(config.read_text().replace('exempt = ""', f'exempt = "{recipe.exempt}"'))
        project = Project.open(project.root)

    third = recipe.seconds / 3
    labels = recipe.labels or ["", "", ""]
    lengths = recipe.shots or [third] * 3
    edges = [sum(lengths[:i]) for i in range(len(lengths) + 1)]
    labels = labels + [""] * (len(lengths) - len(labels))
    edl = Edl(fps=FPS, segments=[Segment(id=f"s{i + 1}", clip="take", start=edges[i], end=edges[i + 1], label=labels[i]) for i in range(len(lengths))])
    project.save_edl(edl)
    project.save_clips([Clip(id="take", path=str(source), duration=recipe.seconds, fps=FPS, width=WIDTH, height=HEIGHT)])
    write_json(
        project.timeline_path,
        {"width": WIDTH, "height": HEIGHT, "fps": FPS, "duration": recipe.seconds, "tail": recipe.tail,
         "total": recipe.seconds + recipe.tail,
         "captions": pages, "items": recipe.items, "inserts": recipe.inserts,
         "music": {"path": recipe.assets[0]["file"]} if recipe.assets else None},
    )  # fmt: skip
    if recipe.assets:
        write_json(project.root / "credits.json", {"assets": recipe.assets})
    if recipe.credits_txt:
        (project.out / "credits.txt").write_text("\n".join(row["credit"] for row in recipe.assets) + "\n")
    if recipe.rules is not None:
        (project.root / "rules.json").write_text(json.dumps(recipe.rules))
    if recipe.brief:
        (project.root / "brief.md").write_text(recipe.brief)
    spoken = timed(expected, recipe.seconds, recipe.end_air, recipe.pause)
    mapped = [{"text": w, "start": a, "end": b, "segment": f"s{min(2, int(a // third)) + 1}", "kind": "word"} for w, a, b in spoken]
    heard_words = [Word(text=w, start=a, end=b) for w, a, b in timed(heard, recipe.seconds, recipe.end_air, recipe.pause)]
    project.save_words("take", heard_words, engine="canary")  # the take is the render itself, so its words keep their times
    return Built(case, project, file, expected, mapped, heard_words)


@contextmanager
def planted(built: Built) -> Iterator[None]:
    """Stand in for the transcriber and the cut, the stages QA only talks to."""
    with fakes(built.expected, built.mapped, built.heard):
        yield


@contextmanager
def fakes(expected: list[str], mapped: list[dict[str, Any]], heard: list[Word] | None) -> Iterator[None]:
    import altocue.cut as real_cut  # the sound reading stays real: only the words are planted

    cut = SimpleNamespace(
        expected_words=lambda project, edl: list(expected),
        caption_words=lambda project, edl: list(expected),
        map_words=lambda project, edl: list(mapped),
        envelope_of=real_cut.envelope_of,
    )
    transcribe = SimpleNamespace(transcribe_file=lambda path, **_: list(heard or []))
    saved = {name: sys.modules.get(name) for name in ("altocue.cut", "altocue.transcribe")}
    sys.modules["altocue.cut"] = cut  # type: ignore[assignment]
    sys.modules["altocue.transcribe"] = transcribe  # type: ignore[assignment]
    try:
        yield
    finally:
        for name, module in saved.items():
            if module is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = module


def fired(gates: list[GateResult]) -> set[str]:
    return {g.id for g in gates if not g.passed and not g.skipped}


def score(results: dict[str, list[GateResult]]) -> dict[str, Any]:
    """Recall per fault, and every gate that fired on a clean control."""
    caught = {c.name: c.gate in fired(results[c.name]) for c in CANARIES if c.name in results}
    alarms = {c.name: sorted(fired(results[c.name])) for c in CONTROLS if c.name in results and fired(results[c.name])}
    controls = sum(1 for c in CONTROLS if c.name in results)
    return {
        "recall": sum(caught.values()) / max(1, len(caught)),
        "caught": sum(caught.values()),
        "planted": len(caught),
        "missed": [name for name, hit in caught.items() if not hit],
        "controls": controls,
        "false_alarms": alarms,
    }
