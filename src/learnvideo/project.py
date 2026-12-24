"""Project discovery, manifest (project.json) loading/saving, and path helpers."""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DEFAULT_VOICE_ID = "kLhAstPcnnPxqzk6gS5i"
DEFAULT_MODEL_ID = "eleven_v4_turbo"
DEFAULT_RESOLUTION = "1920x1080"
DEFAULT_FPS = 30
DEFAULT_BACKGROUND = "#000000"

LOCAL_VOICES = ("bm_fable", "bm_george")


def resolve_voice(model=None, voice=None, current=None):
    current = current or {}
    if voice is None and model is None and not current:
        voice = os.getenv("LV_VOICE_ID")
    if voice in LOCAL_VOICES and not model:
        model = "kokoro"
    model = model or current.get("model_id") or os.getenv("LV_MODEL_ID") or DEFAULT_MODEL_ID
    local = model == "kokoro"
    if local == (current.get("model_id") == "kokoro"):
        voice = voice or current.get("voice_id")
    if local:
        default = os.getenv("LV_VOICE_ID")
        voice = voice or (default if default in LOCAL_VOICES else LOCAL_VOICES[0])
        if voice not in LOCAL_VOICES:
            raise LVError("Kokoro voice must be bm_fable or bm_george")
    else:
        voice = voice or os.getenv("LV_VOICE_ID") or DEFAULT_VOICE_ID
        if voice in LOCAL_VOICES or model.lower().startswith("kokoro"):
            raise LVError("Use --model kokoro with bm_fable or bm_george")
    return {"model_id": model, "voice_id": voice}


SCENE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_]*$")
SEG_ID_RE = re.compile(r"^[A-Za-z0-9_]+$")


class LVError(Exception):
    """User-facing error. CLI prints it and exits non-zero."""


def find_repo_root(start: Path | None = None) -> Path:
    """Walk up from cwd looking for the LearnVideo repo (pyproject.toml + projects/ or src/learnvideo)."""
    env = os.environ.get("LV_ROOT")
    if env:
        return Path(env).resolve()
    cur = (start or Path.cwd()).resolve()
    for p in [cur, *cur.parents]:
        if (p / "pyproject.toml").exists() and ((p / "src" / "learnvideo").exists() or (p / "projects").exists()):
            return p
    # Fallback: the repo this package lives in (editable install)
    pkg_root = Path(__file__).resolve().parents[2]
    if (pkg_root / "pyproject.toml").exists():
        return pkg_root
    return cur


def projects_dir() -> Path:
    env = os.environ.get("LV_PROJECTS_DIR")
    d = Path(env).resolve() if env else find_repo_root() / "projects"
    d.mkdir(parents=True, exist_ok=True)
    return d


def slugify(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return s or "untitled"


def class_name_from_id(scene_id: str) -> str:
    parts = [p for p in re.split(r"[_\-\s]+", scene_id) if p]
    parts = [p for p in parts if not p.isdigit()] or ["Scene"]
    name = "".join(p[:1].upper() + p[1:] for p in parts)
    if name[0].isdigit():
        name = "S" + name
    return name


def load_dotenv_files() -> None:
    from dotenv import load_dotenv

    f = find_repo_root() / ".env"
    if f.exists():
        load_dotenv(f, override=False)


@dataclass
class Project:
    slug: str
    dir: Path
    data: dict[str, Any]

    # ---------- construction ----------
    @classmethod
    def path_for(cls, slug: str) -> Path:
        return projects_dir() / slug

    @classmethod
    def load(cls, slug: str) -> "Project":
        d = cls.path_for(slug)
        mf = d / "project.json"
        if not mf.exists():
            existing = ", ".join(list_slugs()) or "(none)"
            raise LVError(f"Project '{slug}' not found at {d}. Existing: {existing}")
        try:
            data = json.loads(mf.read_text())
        except json.JSONDecodeError as e:
            raise LVError(f"Invalid JSON in {mf}: {e}") from e
        data.setdefault("scenes", [])
        return cls(slug=slug, dir=d, data=data)

    @classmethod
    def create(
        cls,
        slug: str,
        title: str,
        voice_id: str | None = None,
        model_id: str | None = None,
        resolution: str = DEFAULT_RESOLUTION,
        fps: int = DEFAULT_FPS,
        description: str = "",
    ) -> "Project":
        d = cls.path_for(slug)
        if (d / "project.json").exists():
            raise LVError(f"Project '{slug}' already exists at {d}")
        data = {
            "title": title,
            "description": description,
            "voice": {
                **resolve_voice(model_id, voice_id),
                "settings": {},
            },
            "resolution": resolution,
            "fps": fps,
            "background": DEFAULT_BACKGROUND,
            "subtitles": {"enabled": True},
            "scenes": [],
        }
        p = cls(slug=slug, dir=d, data=data)
        for sub in ("scenes", "audio", "renders", "build", "frames", "final", "assets"):
            (d / sub).mkdir(parents=True, exist_ok=True)
        p.save()
        return p

    def save(self) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / "project.json").write_text(json.dumps(self.data, indent=2, ensure_ascii=False) + "\n")
        self.write_script_md()

    # ---------- paths ----------
    @property
    def scenes_dir(self) -> Path:
        return self.dir / "scenes"

    @property
    def audio_dir(self) -> Path:
        if self.data["voice"]["model_id"] == "kokoro":
            return self.dir / "audio" / "kokoro-cache"
        return self.dir / "audio"

    @property
    def renders_dir(self) -> Path:
        return self.dir / "renders"

    @property
    def build_dir(self) -> Path:
        return self.dir / "build"

    @property
    def frames_dir(self) -> Path:
        return self.dir / "frames"

    @property
    def final_dir(self) -> Path:
        return self.dir / "final"

    @property
    def audio_index_path(self) -> Path:
        return self.audio_dir / "index.json"

    def scene_file(self, scene_id: str) -> Path:
        return self.scenes_dir / f"{scene_id}.py"

    def seg_audio_path(self, scene_id: str, seg_id: str) -> Path:
        return self.audio_dir / scene_id / f"{seg_id}.mp3"

    def render_path(self, scene_id: str, quality: str) -> Path:
        return self.renders_dir / f"{scene_id}__{quality}.mp4"

    def timeline_path(self, scene_id: str, quality: str) -> Path:
        return self.renders_dir / f"{scene_id}__{quality}.timeline.json"

    def build_path(self, scene_id: str, quality: str) -> Path:
        return self.build_dir / f"{scene_id}__{quality}.mp4"

    def final_path(self, quality: str) -> Path:
        return self.final_dir / f"{self.slug}__{quality}.mp4"

    # ---------- scenes ----------
    @property
    def scenes(self) -> list[dict[str, Any]]:
        return self.data["scenes"]

    def scene_ids(self) -> list[str]:
        return [s["id"] for s in self.scenes]

    def get_scene(self, scene_id: str) -> dict[str, Any]:
        for s in self.scenes:
            if s["id"] == scene_id:
                return s
        raise LVError(f"Scene '{scene_id}' not in project '{self.slug}'. Scenes: {', '.join(self.scene_ids()) or '(none)'}")

    def resolve_scene_ids(self, scene: str | None) -> list[str]:
        if scene is None:
            return self.scene_ids()
        ids = [s.strip() for s in scene.split(",") if s.strip()]
        for sid in ids:
            self.get_scene(sid)
        return ids

    def add_scene(
        self, scene_id: str, class_name: str | None = None, title: str = "", position: int | None = None
    ) -> dict[str, Any]:
        if not SCENE_ID_RE.match(scene_id):
            raise LVError(f"Invalid scene id '{scene_id}': use lowercase letters, digits, underscores (e.g. 01_intro)")
        if scene_id in self.scene_ids():
            raise LVError(f"Scene '{scene_id}' already exists")
        scene = {"id": scene_id, "class": class_name or class_name_from_id(scene_id), "title": title, "segments": []}
        if position is None:
            self.scenes.append(scene)
        else:
            self.scenes.insert(max(0, position - 1), scene)
        return scene

    def remove_scene(self, scene_id: str) -> dict[str, Any]:
        s = self.get_scene(scene_id)
        self.scenes.remove(s)
        return s

    def move_scene(self, scene_id: str, position: int) -> None:
        s = self.get_scene(scene_id)
        self.scenes.remove(s)
        self.scenes.insert(max(0, position - 1), s)

    # ---------- segments ----------
    def get_segment(self, scene_id: str, seg_id: str) -> dict[str, Any]:
        for seg in self.get_scene(scene_id)["segments"]:
            if seg["id"] == seg_id:
                return seg
        ids = [g["id"] for g in self.get_scene(scene_id)["segments"]]
        raise LVError(f"Segment '{seg_id}' not in scene '{scene_id}'. Segments: {', '.join(ids) or '(none)'}")

    def next_seg_id(self, scene_id: str) -> str:
        existing = {g["id"] for g in self.get_scene(scene_id)["segments"]}
        n = 1
        while f"seg_{n:02d}" in existing:
            n += 1
        return f"seg_{n:02d}"

    def add_segment(
        self, scene_id: str, text: str, seg_id: str | None = None, position: int | None = None
    ) -> dict[str, Any]:
        scene = self.get_scene(scene_id)
        seg_id = seg_id or self.next_seg_id(scene_id)
        if not SEG_ID_RE.match(seg_id):
            raise LVError(f"Invalid segment id '{seg_id}'")
        if any(g["id"] == seg_id for g in scene["segments"]):
            raise LVError(f"Segment '{seg_id}' already exists in scene '{scene_id}'")
        seg = {"id": seg_id, "text": text.strip()}
        if position is None:
            scene["segments"].append(seg)
        else:
            scene["segments"].insert(max(0, position - 1), seg)
        return seg

    # ---------- script.md (human readable mirror of narration) ----------
    def write_script_md(self) -> None:
        (self.dir / "script.md").write_text(self.to_markdown())

    def to_markdown(self) -> str:
        lines = [f"# {self.data.get('title', self.slug)}", ""]
        if self.data.get("description"):
            lines += [self.data["description"], ""]
        for s in self.scenes:
            head = f"## {s['id']}: {s['class']}"
            if s.get("title"):
                head += f" | {s['title']}"
            lines += [head, ""]
            for g in s["segments"]:
                lines += [f"[{g['id']}] {g['text']}", ""]
        return "\n".join(lines).rstrip() + "\n"


def list_slugs() -> list[str]:
    d = projects_dir()
    return sorted(p.name for p in d.iterdir() if (p / "project.json").exists())


def read_json(path: Path, default: Any = None) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text())
    except json.JSONDecodeError:
        return default


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
