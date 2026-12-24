"""Runtime imported by project scene files.

Usage inside projects/<slug>/scenes/<scene_id>.py:

    from manimlib import *
    from learnvideo.runtime import VoiceScene

    class Intro(VoiceScene):
        def construct(self):
            with self.voice("seg_01") as dur:   # dur = narration length in seconds
                self.play(Write(Text("Hello")), run_time=min(2, dur))
            # block exit waits until the narration for seg_01 finished

VoiceScene records when each segment starts (a "timeline") and writes it next to
the rendered video. `lv build` mixes the mp3s onto the video at those offsets.
"""

from __future__ import annotations

import inspect
import json
import os
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from manimlib import Scene

from .project import Project

from .voice import estimate_duration


def _project_dir_for(cls: type) -> Path:
    env = os.environ.get("LV_PROJECT_DIR")
    if env:
        return Path(env)
    # scenes/<file>.py -> project dir
    return Path(inspect.getfile(cls)).resolve().parent.parent


class VoiceScene(Scene):
    # Extra silence (s) appended after every voice block unless overridden per call.
    default_pad: float = 0.25

    def setup(self) -> None:
        super().setup()
        cls = type(self)
        self.lv_project_dir = _project_dir_for(cls)
        self.lv_scene_id = os.environ.get("LV_SCENE_ID") or Path(inspect.getfile(cls)).stem
        self.lv_quality = os.environ.get("LV_QUALITY", "adhoc")
        manifest = json.loads((self.lv_project_dir / "project.json").read_text())
        self.lv_manifest = manifest
        scene = next((s for s in manifest["scenes"] if s["id"] == self.lv_scene_id), None)
        self.lv_segments = {g["id"]: g for g in (scene or {}).get("segments", [])}
        idx_path = Project(self.lv_project_dir.name, self.lv_project_dir, manifest).audio_index_path
        index = json.loads(idx_path.read_text()) if idx_path.exists() else {}
        self.lv_audio = index.get(self.lv_scene_id, {})
        self.lv_cues: list[dict[str, Any]] = []
        self.lv_warnings: list[str] = []

    # ---------- narration helpers ----------
    def seg_duration(self, seg_id: str) -> float:
        """Real audio duration if generated, otherwise an estimate from word count."""
        if seg_id in self.lv_audio:
            return float(self.lv_audio[seg_id]["duration"])
        seg = self.lv_segments.get(seg_id)
        if seg is None:
            self.lv_warnings.append(f"unknown segment '{seg_id}' (not in project.json)")
            return 1.0
        return estimate_duration(seg["text"])

    def seg_text(self, seg_id: str) -> str:
        return self.lv_segments.get(seg_id, {}).get("text", "")

    @contextmanager
    def voice(self, seg_id: str, pad: float | None = None, offset: float = 0.0) -> Iterator[float]:
        """Play narration `seg_id` starting now (+offset). Animations inside the block run
        while it is spoken; on exit, waits for whatever narration (+pad) remains.
        Yields the segment duration so animations can size run_time to it."""
        pad = self.default_pad if pad is None else pad
        start = self.get_time()
        dur = self.seg_duration(seg_id)
        estimated = seg_id not in self.lv_audio
        self.lv_cues.append(
            {
                "seg": seg_id,
                "start": round(start + offset, 4),
                "duration": dur,
                "estimated": estimated,
                "file": self.lv_audio.get(seg_id, {}).get("file"),
            }
        )
        yield dur
        elapsed = self.get_time() - start
        remaining = offset + dur + pad - elapsed
        if remaining > 1e-3:
            self.wait(remaining)
        elif remaining < -0.5:
            self.lv_warnings.append(
                f"'{seg_id}': animations ran {-remaining:.2f}s longer than narration (+pad); "
                "consider shorter run_times or splitting the segment"
            )

    def say(self, seg_id: str, pad: float | None = None) -> None:
        """Speak a segment over a static frame."""
        with self.voice(seg_id, pad=pad):
            pass

    # ---------- lifecycle ----------
    def tear_down(self) -> None:
        try:
            out_dir = self.lv_project_dir / "renders"
            out_dir.mkdir(parents=True, exist_ok=True)
            used = {c["seg"] for c in self.lv_cues}
            unused = [g for g in self.lv_segments if g not in used]
            if unused:
                self.lv_warnings.append(f"segments never voiced in scene: {', '.join(unused)}")
            data = {
                "scene": self.lv_scene_id,
                "quality": self.lv_quality,
                "total_time": round(self.get_time(), 4),
                "cues": self.lv_cues,
                "warnings": self.lv_warnings,
            }
            (out_dir / f"{self.lv_scene_id}__{self.lv_quality}.timeline.json").write_text(json.dumps(data, indent=2))
        finally:
            super().tear_down()
