"""Brand stages: the kit is read and checked, cues land on spoken words, the lint refuses what a phone cannot read,
the card graph is built at the film's size, and a device bezel's screen is measured from its pixels."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

from altocue import device, stage
from altocue.errors import AltocueError


def kit(root: Path, **extra) -> Path:
    folder = root / "kit"
    folder.mkdir(exist_ok=True)
    raw = {
        "name": "Test stage",
        "canvas": [1080, 1920],
        "card": {"x": 40, "y": 780, "w": 1000, "h": 1020, "edge": "#B29135", "edge_width": 3},
        "type": {"min_px": 36},
        "spell": {"Stephens": "Stevens"},
        "forbid": ["49%"],
        "zone": {"top": 0.115, "bottom": 0.79, "left": 0.06, "right": 0.94},
    }
    raw.update(extra)
    (folder / "stage.json").write_text(json.dumps(raw))
    (folder / "stage.css").write_text(".a{font-size:40px}\n")
    (folder / "stage.js").write_text("window.ST={on(){},ready(){}};\n")
    return folder


def test_a_kit_is_read_with_its_card_and_zone(tmp_path):
    found = stage.read_kit(kit(tmp_path))
    assert (found.card.w, found.card.h) == (1000, 1020)
    assert found.zone["bottom"] == 0.79 and found.min_text_px == 36


def test_a_card_off_the_canvas_is_refused(tmp_path):
    with pytest.raises(AltocueError, match="leaves"):
        stage.read_kit(kit(tmp_path, card={"x": 200, "y": 1000, "w": 1000, "h": 1020}))


def test_cues_land_on_the_spoken_word_and_its_repeats():
    spans = {"s001": (0.0, 4.0), "s002": (4.0, 9.0)}
    words = [{"segment": "s002", "text": "$10", "start": 5.2}, {"segment": "s002", "text": "million", "start": 5.4}, {"segment": "s002", "text": "$10", "start": 7.1}]
    out = stage.resolve_cues('a="@[s002:$10]" b="@[s002:$10#1-0.1]" c="@[s002]" d="@[s001$]" e="@[s002:million+0.2]"', spans, words)
    assert out == 'a="5.200" b="7.000" c="4.000" d="4.000" e="5.600"'


def test_a_word_that_is_not_said_is_refused():
    with pytest.raises(AltocueError, match="said 0 time"):
        stage.resolve_cues("@[s001:billion]", {"s001": (0.0, 3.0)}, [])


def test_the_lint_refuses_small_type_dashes_misspellings_forbidden_figures_and_long_full_scenes(tmp_path):
    found = stage.read_kit(kit(tmp_path))
    markup = f'<div style="font-size:24px">Stephens says 49% {chr(0x2014)} more</div>'
    problems = stage.lint(found, markup, ".x{font-size:30px}", [("big", 0.0, 12.0, True), ("small", 0.0, 12.0, False)])
    text = "\n".join(problems)
    assert "type under 36 px: 24, 30 px" in text
    assert "em dash" in text and '"Stephens"' in text and '"49%"' in text
    assert "big lasts 12.0 s" in text and "small" not in text.split("full-screen")[-1].split("lasts")[0]


def test_a_clean_stage_passes_the_lint(tmp_path):
    found = stage.read_kit(kit(tmp_path))
    assert stage.lint(found, '<div class="a">John M. Stevens, 51%</div>', ".a{font-size:40px}", [("s", 0.0, 9.9, True)]) == []


def test_scenes_are_found_with_their_times_and_kind():
    markup = '<div class="sc full" id="carrot" data-in="18.487" data-out="22.467"></div><div class="sc" id="h" data-in="0" data-out="4.1">'
    assert stage.scene_spans(markup) == [("carrot", 18.487, 22.467, True), ("h", 0.0, 4.1, False)]


def test_the_card_graph_scales_with_a_draft(tmp_path):
    found = stage.read_kit(kit(tmp_path))
    inputs, lines, label = stage.graph(found, "base", (540, 960), 30, 2, tmp_path / "art")
    assert label == "stage" and inputs.count("-i") == 3
    assert any("overlay=x=20:y=390" in line for line in lines)  # the card at half size
    assert (tmp_path / "art" / "card-mask-500x510.png").is_file()


def bezel(path: Path) -> Path:
    image = Image.new("RGBA", (400, 800), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((10, 10, 389, 789), radius=60, fill=(30, 30, 30, 255))
    draw.rounded_rectangle((30, 30, 369, 769), radius=40, fill=(0, 0, 0, 0))
    image.save(path)
    return path


def test_a_bezel_screen_is_measured_from_its_pixels(tmp_path):
    found = device.measure(bezel(tmp_path / "phone.png"))
    screen = found["screen"]
    assert (screen["x"], screen["y"], screen["w"], screen["h"]) == (30, 30, 340, 740)
    assert 34 <= screen["radius"] <= 46


def test_a_bezel_without_a_closed_screen_is_refused(tmp_path):
    Image.new("RGBA", (100, 200), (0, 0, 0, 0)).save(tmp_path / "empty.png")
    with pytest.raises(AltocueError, match="reaches the edge"):
        device.measure(tmp_path / "empty.png")


def test_the_film_fits_the_screen_whole():
    box = device.fit({"x": 72, "y": 69, "w": 1206, "h": 2622, "radius": 193}, (1080, 1920))
    assert box["w"] == 1206 and box["h"] <= 2622 and box["y"] > 69
    assert np.isclose(box["w"] / box["h"], 1080 / 1920, atol=0.01)
