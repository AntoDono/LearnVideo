"""Render scenes with manimgl and extract still frames."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from .project import DEFAULT_BACKGROUND, LVError, Project, read_json

QUALITIES = ("preview", "medium", "final")


def quality_args(project: Project, quality: str) -> list[str]:
    """CLI args for manimgl. fps goes through a generated config file because
    manimgl 1.7.2 parses --fps as a string (TypeError on render)."""
    fps = int(project.data.get("fps", 30))
    if quality == "preview":
        res, fps = "854x480", 15
    elif quality == "medium":
        res = "1280x720"
    elif quality == "final":
        res = project.data.get("resolution", "1920x1080")
    else:
        raise LVError(f"Unknown quality '{quality}'. Use one of: {', '.join(QUALITIES)}")
    camera: dict[str, Any] = {"fps": fps, "background_color": project.data.get("background") or DEFAULT_BACKGROUND}
    cfg = project.renders_dir / f".manim.{quality}.yml"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text(json.dumps({"camera": camera}))  # JSON is valid YAML
    return ["-r", res, "--config_file", str(cfg)]


SHIM_DIR = Path(__file__).resolve().parent / "shims"


def manim_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    """Environment for manimgl subprocesses: latex shim first on PATH, learnvideo importable."""
    env = os.environ.copy()
    env["PATH"] = str(SHIM_DIR) + os.pathsep + env.get("PATH", "")
    src = str(Path(__file__).resolve().parents[1])
    env["PYTHONPATH"] = src + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    env.update(extra or {})
    return env


def _env(project: Project, scene_id: str, quality: str) -> dict[str, str]:
    return manim_env({"LV_PROJECT_DIR": str(project.dir), "LV_SCENE_ID": scene_id, "LV_QUALITY": quality})


def _run_manim(project: Project, scene_id: str, quality: str, extra: list[str], timeout: int | None) -> subprocess.CompletedProcess:
    scene = project.get_scene(scene_id)
    f = project.scene_file(scene_id)
    if not f.exists():
        raise LVError(f"Scene file missing: {f}")
    cmd = [sys.executable, "-W", "ignore", "-m", "manimlib", str(f), scene["class"], *extra]
    try:
        return subprocess.run(
            cmd,
            cwd=project.dir,
            env=_env(project, scene_id, quality),
            capture_output=True,
            text=True,
            timeout=timeout,
            stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired as e:
        raise LVError(f"Render of '{scene_id}' timed out after {timeout}s") from e


def _tail(text: str, n: int = 40) -> str:
    return "\n".join(text.strip().splitlines()[-n:])


def render_scene(project: Project, scene_id: str, quality: str = "preview", timeout: int | None = None) -> dict[str, Any]:
    out = project.render_path(scene_id, quality)
    if out.exists():
        out.unlink()
    extra = ["-w", "--video_dir", str(project.renders_dir), "--file_name", out.stem, *quality_args(project, quality)]
    proc = _run_manim(project, scene_id, quality, extra, timeout)
    if proc.returncode != 0 or not out.exists():
        raise LVError(
            f"manimgl failed rendering '{scene_id}' (exit {proc.returncode}).\n"
            f"--- output tail ---\n{_tail(proc.stdout + proc.stderr)}"
        )
    timeline = read_json(project.timeline_path(scene_id, quality), {}) or {}
    return {
        "scene": scene_id,
        "quality": quality,
        "video": str(out),
        "duration": timeline.get("total_time"),
        "warnings": timeline.get("warnings", []),
        "estimated_audio": [c["seg"] for c in timeline.get("cues", []) if c.get("estimated")],
    }


def render_last_frame(project: Project, scene_id: str) -> Path:
    """Fast: skip animations, save final frame PNG."""
    name = f"{scene_id}__last"
    out = project.frames_dir / f"{name}.png"
    if out.exists():
        out.unlink()
    # -s with -w = save last frame to file without opening a window
    extra = ["-s", "-w", "--video_dir", str(project.frames_dir), "--file_name", name, *quality_args(project, "medium")]
    proc = _run_manim(project, scene_id, "frame", extra, None)
    if proc.returncode != 0 or not out.exists():
        raise LVError(f"manimgl failed for '{scene_id}' (exit {proc.returncode}).\n{_tail(proc.stdout + proc.stderr)}")
    return out


def extract_frames(video: Path, times: list[float], out_dir: Path, prefix: str) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for t in times:
        p = out_dir / f"{prefix}__t{t:06.2f}.png"
        proc = subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{t}", "-i", str(video), "-frames:v", "1", str(p)],
            capture_output=True,
            text=True,
        )
        if proc.returncode != 0 or not p.exists():
            raise LVError(f"ffmpeg frame extraction failed at t={t}: {proc.stderr.strip()}")
        paths.append(p)
    return paths


def is_render_stale(project: Project, scene_id: str, quality: str) -> str:
    """'ok' | 'missing' | 'stale' (scene file, manifest or audio newer than render, or render used estimates)."""
    video = project.render_path(scene_id, quality)
    if not video.exists():
        return "missing"
    vt = video.stat().st_mtime
    deps = [project.scene_file(scene_id), project.dir / "project.json", project.audio_index_path]
    if any(d.exists() and d.stat().st_mtime > vt for d in deps):
        return "stale"
    tl = read_json(project.timeline_path(scene_id, quality), {}) or {}
    if any(c.get("estimated") for c in tl.get("cues", [])):
        # rendered before audio existed; fine only if audio still missing
        idx = read_json(project.audio_index_path, {}) or {}
        if any(c["seg"] in idx.get(scene_id, {}) for c in tl.get("cues", []) if c.get("estimated")):
            return "stale"
    return "ok"
