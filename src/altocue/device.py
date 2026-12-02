"""The film inside a real device: a phone bezel you supply, its screen found from the image, and three files that
show the film the way a page or an email would: the frame with its screen measured, a poster, and a video.

Altocue ships no bezel. Device makers publish their own (Apple: Design Resources, Product Bezels) under their own
terms, which you accept when you download them. Never draw a phone or generate one: `--device` takes the real file.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from . import ffmpeg
from .errors import AltocueError
from .project import write_json

OPAQUE = 10  # alpha under this is screen


def measure(bezel: Path) -> dict[str, Any]:
    """The screen of a bezel PNG: the transparent hole that holds the centre, its box and its corner radius."""
    import cv2
    import numpy as np
    from PIL import Image

    image = Image.open(bezel)
    if image.mode != "RGBA":
        raise AltocueError(f"{bezel.name} has no transparency, so its screen cannot be found.", fix="Use the maker's PNG with a transparent screen.")
    alpha = np.asarray(image)[:, :, 3]
    clear = alpha < OPAQUE
    _, labels = cv2.connectedComponents(clear.astype(np.uint8), connectivity=4)
    h, w = alpha.shape
    centre = labels[h // 2, w // 2]
    if not centre:
        raise AltocueError(f"The centre of {bezel.name} is not transparent.", fix="Use a bezel PNG whose screen is transparent.")
    hole = labels == centre
    if hole[0].any() or hole[-1].any() or hole[:, 0].any() or hole[:, -1].any():
        raise AltocueError(
            f"The transparent centre of {bezel.name} reaches the edge of the image, so it is not a screen.", fix="Use a portrait bezel PNG with a closed frame."
        )
    rows, cols = np.where(hole)
    top, bottom, left, right = int(rows.min()), int(rows.max()), int(cols.min()), int(cols.max())
    radius = corner_radius(hole, top, left, bottom - top + 1)
    return {"size": [w, h], "screen": {"x": left, "y": top, "w": right - left + 1, "h": bottom - top + 1, "radius": radius}, "hole": hole}


def screen_mask(hole: Any, grow: int = 6) -> Any:
    """The screen's own shape, a few pixels wider so it meets the frame's inner rim with no gap. What lies under the
    screen is cut to it, so nothing shows past the rounded corners where the frame ends."""
    import cv2
    import numpy as np
    from PIL import Image

    kernel = np.ones((2 * grow + 1, 2 * grow + 1), np.uint8)
    return Image.fromarray(cv2.dilate(hole.astype(np.uint8) * 255, kernel))


def room(image: Any, size: tuple[int, int], background: str) -> Any:
    """What fills the screen above and below a film of another shape: the film's own picture, blurred and darkened,
    so the device shows one continuous screen instead of bars."""
    from PIL import Image, ImageFilter

    w, h = size
    picture = image.convert("RGB")
    scale = max(w / picture.width, h / picture.height)
    big = picture.resize((round(picture.width * scale) + 1, round(picture.height * scale) + 1), Image.LANCZOS)
    left, top = (big.width - w) // 2, (big.height - h) // 2
    soft = big.crop((left, top, left + w, top + h)).filter(ImageFilter.GaussianBlur(max(w / 30, 4)))
    return Image.blend(soft, Image.new("RGB", (w, h), background), 0.35).convert("RGBA")


def corner_radius(hole: Any, top: int, left: int, tall: int) -> int:
    """The circle that best follows the hole's top left corner. Phone corners are smoothed squircles, so a circle is
    the closest a page's border-radius can come: it is fitted to the edge rather than read off one row."""
    import numpy as np

    rows = range(top, top + min(tall // 4, 600))
    edge = [(y - top, int(np.argmax(hole[y])) - left) for y in rows if hole[y].any()]
    best, err = 0, float("inf")
    for r in range(4, min(tall // 4, 600)):
        miss = [(dx - (r - (r * r - (r - dy) ** 2) ** 0.5)) ** 2 for dy, dx in edge if dy < r]
        tail = [dx**2 for dy, dx in edge if dy >= r]
        score = (sum(miss) + sum(tail)) / max(len(edge), 1)
        if score < err:
            best, err = r, score
    return best


def fit(screen: dict[str, int], film: tuple[int, int]) -> dict[str, int]:
    """The film's box inside the screen: whole, centred, never cropped, so no text near an edge is lost."""
    scale = min(screen["w"] / film[0], screen["h"] / film[1])
    w, h = int(film[0] * scale) // 2 * 2, int(film[1] * scale) // 2 * 2
    return {"x": screen["x"] + (screen["w"] - w) // 2, "y": screen["y"] + (screen["h"] - h) // 2, "w": w, "h": h}


def present(
    final: Path, bezel: Path, folder: Path, *, name: str, cover: Path | None = None, canvas: tuple[int, int] = (1080, 1350), background: str = "#111111", margin: int = 40
) -> dict[str, Any]:
    """Write NAME-frame.png and .json, NAME-poster.png (with a cover) and NAME-WxH.mp4."""
    from PIL import Image

    folder.mkdir(parents=True, exist_ok=True)
    found = measure(bezel)
    mask = screen_mask(found.pop("hole"))
    mask_png = folder / f"{name}-screen-mask.png"
    mask.save(mask_png)
    clip = ffmpeg.probe_clip(final)
    film = clip.display_size
    frame_png = folder / f"{name}-frame.png"
    Image.open(bezel).save(frame_png)
    screen = found["screen"]
    box = fit(screen, film)
    report: dict[str, Any] = {
        "bezel": str(bezel),
        "size": found["size"],
        "screen": screen,
        "film_box": box,
        "film": list(film),
        "fill": background,
        "note": "Lay the video in film_box, fill the rest of the screen with the film blurred (or fill), and draw the frame over it.",
    }
    write_json(folder / f"{name}-frame.json", report)
    bw, bh = found["size"]
    if cover is not None:
        poster = Image.new("RGBA", (bw, bh), (0, 0, 0, 0))
        poster.alpha_composite(room(Image.open(cover), (screen["w"], screen["h"]), background), (screen["x"], screen["y"]))
        still = Image.open(cover).convert("RGBA").resize((box["w"], box["h"]), Image.LANCZOS)
        poster.alpha_composite(still, (box["x"], box["y"]))
        cut = Image.new("RGBA", (bw, bh), (0, 0, 0, 0))
        cut.paste(poster, (0, 0), mask)
        poster = cut
        poster.alpha_composite(Image.open(bezel).convert("RGBA"))
        poster.save(folder / f"{name}-poster.png")
        report["poster"] = f"{name}-poster.png"
    cw, ch = canvas
    scale = min((ch - 2 * margin) / bh, (cw - 2 * margin) / bw)
    pw, ph = int(bw * scale) // 2 * 2, int(bh * scale) // 2 * 2
    px, py = (cw - pw) // 2, (ch - ph) // 2
    fx, fy, fw, fh = (round(v * scale) for v in (box["x"], box["y"], box["w"], box["h"]))
    fw, fh = fw // 2 * 2, fh // 2 * 2
    sx, sy, sw, sh = (round(v * scale) for v in (screen["x"], screen["y"], screen["w"], screen["h"]))
    sw, sh = sw // 2 * 2 + 2, sh // 2 * 2 + 2  # whole chroma pairs, and never short of the screen
    colour = "0x" + background.lstrip("#")
    video = folder / f"{name}-{cw}x{ch}.mp4"
    graph = ";".join(
        [
            f"color=c={colour}:s={cw}x{ch}:r={round(clip.fps) or 30}[bg]",
            "[0:v]split=2[fa][fb]",
            f"[fa]scale={sw}:{sh}:force_original_aspect_ratio=increase,crop={sw}:{sh},"
            f"gblur=sigma={max(sw / 30, 4):.1f},eq=brightness=-0.18:saturation=0.8,setsar=1[room]",
            f"[fb]scale={fw}:{fh}:flags=lanczos,setsar=1[film]",
            f"[1:v]scale={pw}:{ph}:flags=lanczos,format=rgba[bezel]",
            f"[room][film]overlay=x={fx - sx}:y={fy - sy}:shortest=1,format=rgba[scr]",
            f"[2:v]scale={pw}:{ph},crop={sw}:{sh}:{sx}:{sy},format=gray[smask]",
            "[scr][smask]alphamerge[scrm]",
            f"[bg][scrm]overlay=x={px + sx}:y={py + sy}:shortest=1[on]",
            f"[on][bezel]overlay=x={px}:y={py},format=yuv420p[v]",
        ]
    )
    ffmpeg.run(
        [
            "-i",
            str(final),
            "-loop",
            "1",
            "-i",
            str(bezel),
            "-loop",
            "1",
            "-i",
            str(mask_png),
            "-filter_complex",
            graph,
            "-map",
            "[v]",
            "-map",
            "0:a?",
            "-c:v",
            "libx264",
            "-crf",
            "18",
            "-preset",
            "slow",
            "-pix_fmt",
            "yuv420p",
            "-colorspace",
            "bt709",
            "-color_primaries",
            "bt709",
            "-color_trc",
            "bt709",
            "-c:a",
            "copy",
            "-movflags",
            "+faststart",
            "-shortest",
            str(video),
        ]
    )
    report["video"] = {"file": video.name, "canvas": [cw, ch], "phone": {"x": px, "y": py, "w": pw, "h": ph}, "screen": {"x": px + sx, "y": py + sy, "w": sw, "h": sh}}
    write_json(folder / f"{name}-frame.json", report)
    return report
