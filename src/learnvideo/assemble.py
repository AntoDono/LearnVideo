"""Mux narration onto rendered scene videos and concatenate into the final video."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

from . import subs as subs_mod
from .project import LVError, Project, read_json


def _ffmpeg(args: list[str]) -> None:
    proc = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *args], capture_output=True, text=True)
    if proc.returncode != 0:
        raise LVError(f"ffmpeg failed: {proc.stderr.strip()[-2000:]}")


def probe_duration(path: Path) -> float:
    proc = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(path)],
        capture_output=True,
        text=True,
    )
    try:
        return round(float(proc.stdout.strip()), 3)
    except ValueError:
        return 0.0


def probe_video(path: Path) -> tuple[int, int, str]:
    """(width, height, r_frame_rate) of the first video stream."""
    proc = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height,r_frame_rate",
         "-of", "csv=p=0", str(path)],
        capture_output=True,
        text=True,
    )
    try:
        w, h, r = proc.stdout.strip().split(",")[:3]
        return int(w), int(h), r
    except ValueError as e:
        raise LVError(f"ffprobe could not read {path}: {proc.stderr.strip()}") from e


def mux_scene(project: Project, scene_id: str, quality: str, subtitles: bool | None = None) -> dict[str, Any]:
    """Render video + narration (+ optional caption band) -> build/<scene>__<quality>.mp4.
    subtitles=None uses the project's setting."""
    video = project.render_path(scene_id, quality)
    if not video.exists():
        raise LVError(f"No render for '{scene_id}' ({quality}). Run: lv render {project.slug} --scene {scene_id} -q {quality}")
    tl = read_json(project.timeline_path(scene_id, quality))
    if tl is None:
        raise LVError(f"No timeline for '{scene_id}'. Is the scene class a VoiceScene?")
    out = project.build_path(scene_id, quality)
    out.parent.mkdir(parents=True, exist_ok=True)

    cues = [c for c in tl.get("cues", []) if c.get("file") and (project.dir / c["file"]).exists()]
    missing = [c["seg"] for c in tl.get("cues", []) if c not in cues]

    inputs = ["-i", str(video)]
    if cues:
        parts, labels = [], []
        for i, c in enumerate(cues, start=1):
            inputs += ["-i", str(project.dir / c["file"])]
            ms = max(0, int(round(c["start"] * 1000)))
            parts.append(
                f"[{i}:a]aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo,adelay={ms}:all=1[a{i}]"
            )
            labels.append(f"[a{i}]")
        mix = f"{''.join(labels)}amix=inputs={len(cues)}:normalize=0:dropout_transition=0,apad[aout]"
        filt = ";".join(parts + [mix])
    else:
        inputs += ["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100"]
        filt = "[1:a]anull[aout]"

    cfg = subs_mod.settings(project)
    use_subs = cfg["enabled"] if subtitles is None else subtitles
    captions: list[dict[str, Any]] = []
    if use_subs:
        w, h, fps = probe_video(video)
        lst, captions = subs_mod.build_band(project, scene_id, quality, w, h, probe_duration(video), cfg)
        band_idx = inputs.count("-i")
        inputs += ["-f", "concat", "-safe", "0", "-i", str(lst)]
        filt += (
            f";[0:v]format=yuv420p[v0]"
            f";[{band_idx}:v]fps={fps},scale={w}:-2,format=yuv420p,setsar=1[band]"
            f";[v0][band]vstack=inputs=2:shortest=1[vout]"
        )
        vmap = ["-map", "[vout]", "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p"]
    else:
        vmap = ["-map", "0:v", "-c:v", "copy"]

    _ffmpeg(
        [
            *inputs,
            "-filter_complex", filt,
            *vmap,
            "-map", "[aout]",
            "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-ac", "2",
            "-shortest",
            str(out),
        ]
    )
    return {
        "scene": scene_id,
        "file": str(out),
        "cues": len(cues),
        "missing_audio": missing,
        "duration": probe_duration(out),
        "subtitles": use_subs,
        "captions": captions,
    }


def write_final_srt(project: Project, built: list[dict[str, Any]], quality: str) -> Path | None:
    """Merge per-scene captions (scene-local times) into final/<slug>__<quality>.srt."""
    if not any(b.get("subtitles") for b in built):
        return None
    offset, caps = 0.0, []
    for b in built:
        for c in b.get("captions", []):
            caps.append({"start": c["start"] + offset, "end": c["end"] + offset, "text": c["text"]})
        offset += b["duration"]
    path = project.final_path(quality).with_suffix(".srt")
    subs_mod.write_srt(caps, path)
    return path


def concat(project: Project, scene_ids: list[str], quality: str) -> Path:
    files = [project.build_path(s, quality) for s in scene_ids]
    for f in files:
        if not f.exists():
            raise LVError(f"Missing built scene {f}")
    out = project.final_path(quality)
    out.parent.mkdir(parents=True, exist_ok=True)
    lst = project.build_dir / f"concat.{quality}.txt"
    lst.write_text("".join(f"file '{f.resolve()}'\n" for f in files))
    # Re-encode audio only; video streams share codec/params so copying is safe.
    _ffmpeg(["-f", "concat", "-safe", "0", "-i", str(lst), "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(out)])
    return out
