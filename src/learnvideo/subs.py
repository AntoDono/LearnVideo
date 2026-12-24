"""Burned-in subtitles in a caption band below the video.

Homebrew ffmpeg ships without libass/freetype (no `subtitles`/`drawtext` filters), so captions are
drawn with Pillow into PNG "band" images, turned into a band video with the concat demuxer, and
stacked under the scene video with `vstack`.

Timing: each narration segment's cue (start + duration from the render timeline) is split into
short chunks (sentence/clause boundaries, max N chars); chunk time is proportional to its length.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .project import Project, read_json

DEFAULTS: dict[str, Any] = {
    "enabled": True,
    "band": 0.14,  # caption band height as a fraction of video height
    "font_scale": 0.30,  # font size as a fraction of band height
    "max_chars": 70,  # max characters per caption chunk
    "color": "#FFFFFF",
    "background": "#000000",
    "font": None,  # path to .ttf/.ttc; None = system default
}

FONT_CANDIDATES = [
    "/System/Library/Fonts/Helvetica.ttc",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
    "/System/Library/Fonts/SFNS.ttf",
    "/Library/Fonts/Arial.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
]


def settings(project: Project) -> dict[str, Any]:
    cfg = dict(DEFAULTS)
    raw = project.data.get("subtitles")
    if isinstance(raw, bool):
        cfg["enabled"] = raw
    elif isinstance(raw, dict):
        cfg.update({k: v for k, v in raw.items() if v is not None or k == "font"})
    return cfg


def band_height(video_h: int, cfg: dict[str, Any]) -> int:
    h = int(round(video_h * float(cfg["band"])))
    return h + (h % 2)  # even for yuv420p


# ---------------- text chunking ----------------

def clean_text(text: str) -> str:
    text = re.sub(r"\[[^\]]*\]", " ", text)  # ElevenLabs audio tags like [excited]
    return re.sub(r"\s+", " ", text).strip()


def split_text(text: str, max_chars: int) -> list[str]:
    text = clean_text(text)
    if not text:
        return []
    # sentences, then clauses, then greedy word packing
    pieces = re.split(r"(?<=[.!?])\s+", text)
    out: list[str] = []
    for sent in pieces:
        if len(sent) <= max_chars:
            out.append(sent)
            continue
        clauses = re.split(r"(?<=[,;:])\s+", sent)
        buf = ""
        for cl in clauses:
            cand = f"{buf} {cl}".strip()
            if len(cand) <= max_chars:
                buf = cand
                continue
            if buf:
                out.append(buf)
            if len(cl) <= max_chars:
                buf = cl
            else:  # long clause: pack words
                words, buf = cl.split(), ""
                for w in words:
                    cand = f"{buf} {w}".strip()
                    if len(cand) > max_chars and buf:
                        out.append(buf)
                        buf = w
                    else:
                        buf = cand
        if buf:
            out.append(buf)
    # merge tiny trailing fragments into previous chunk when it still fits
    merged: list[str] = []
    for c in out:
        if merged and len(c) < 12 and len(merged[-1]) + 1 + len(c) <= max_chars:
            merged[-1] = f"{merged[-1]} {c}"
        else:
            merged.append(c)
    return merged


def scene_captions(project: Project, scene_id: str, quality: str, cfg: dict[str, Any]) -> list[dict[str, Any]]:
    """[{start, end, text}] in scene-local seconds."""
    tl = read_json(project.timeline_path(scene_id, quality), {}) or {}
    segs = {g["id"]: g["text"] for g in project.get_scene(scene_id)["segments"]}
    caps: list[dict[str, Any]] = []
    for cue in tl.get("cues", []):
        text = segs.get(cue["seg"], "")
        chunks = split_text(text, int(cfg["max_chars"]))
        if not chunks:
            continue
        total = sum(len(c) for c in chunks)
        t = float(cue["start"])
        for c in chunks:
            d = float(cue["duration"]) * len(c) / total
            caps.append({"start": round(t, 3), "end": round(t + d, 3), "text": c})
            t += d
    return caps


# ---------------- rendering ----------------

def _font(cfg: dict[str, Any], size: int):
    from PIL import ImageFont

    paths = [cfg["font"]] if cfg.get("font") else []
    for p in paths + FONT_CANDIDATES:
        if p and Path(p).exists():
            try:
                return ImageFont.truetype(p, size)
            except OSError:
                continue
    return ImageFont.load_default(size=size)


def _wrap(draw, text: str, font, max_w: int) -> list[str]:
    words, lines, line = text.split(), [], ""
    for w in words:
        cand = f"{line} {w}".strip()
        if draw.textlength(cand, font=font) <= max_w or not line:
            line = cand
        else:
            lines.append(line)
            line = w
    if line:
        lines.append(line)
    return lines


def render_band(text: str, width: int, height: int, cfg: dict[str, Any], path: Path) -> None:
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (width, height), cfg["background"])
    if text:
        draw = ImageDraw.Draw(img)
        size = max(10, int(height * float(cfg["font_scale"])))
        max_w = int(width * 0.9)
        # shrink until it fits in 2 lines within the band
        while True:
            font = _font(cfg, size)
            lines = _wrap(draw, text, font, max_w)
            line_h = int(size * 1.25)
            if (len(lines) <= 2 and line_h * len(lines) <= height * 0.9) or size <= 12:
                break
            size = int(size * 0.9)
        y = (height - line_h * len(lines)) // 2
        for ln in lines:
            w = draw.textlength(ln, font=font)
            draw.text(((width - w) / 2, y), ln, font=font, fill=cfg["color"])
            y += line_h
    img.save(path)


def build_band(
    project: Project, scene_id: str, quality: str, width: int, video_h: int, duration: float, cfg: dict[str, Any]
) -> tuple[Path, list[dict[str, Any]]]:
    """Write band PNGs + concat list for the scene. Returns (concat list path, captions)."""
    bh = band_height(video_h, cfg)
    caps = scene_captions(project, scene_id, quality, cfg)
    d = project.build_dir / f"subs_{scene_id}__{quality}"
    if d.exists():
        for f in d.iterdir():
            f.unlink()
    d.mkdir(parents=True, exist_ok=True)

    blank = d / "blank.png"
    render_band("", width, bh, cfg, blank)
    entries: list[tuple[Path, float]] = []
    t = 0.0
    for i, c in enumerate(caps):
        start, end = max(c["start"], t), min(c["end"], duration)
        if end <= start:
            continue
        if start > t:
            entries.append((blank, start - t))
        img = d / f"cap_{i:03d}.png"
        render_band(c["text"], width, bh, cfg, img)
        entries.append((img, end - start))
        t = end
    if duration > t:
        entries.append((blank, duration - t))
    lines = []
    for p, dur in entries:
        lines += [f"file '{p.resolve()}'", f"duration {dur:.4f}"]
    lines.append(f"file '{entries[-1][0].resolve()}'")  # concat demuxer needs last file repeated
    lst = d / "band.txt"
    lst.write_text("\n".join(lines) + "\n")
    return lst, caps


# ---------------- SRT export ----------------

def _ts(t: float) -> str:
    ms = int(round(t * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def write_srt(captions: list[dict[str, Any]], path: Path) -> None:
    blocks = [f"{i}\n{_ts(c['start'])} --> {_ts(c['end'])}\n{c['text']}\n" for i, c in enumerate(captions, 1)]
    path.write_text("\n".join(blocks))
