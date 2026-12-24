"""Kokoro and ElevenLabs text-to-speech with content-hash caching.

audio/index.json layout:
{
  "<scene_id>": {
    "<seg_id>": {"file": "audio/<scene>/<seg>.mp3", "hash": "...", "duration": 2.81, "chars": 42}
  }
}
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any, Callable

from .project import LVError, Project, load_dotenv_files, read_json, write_json

WORDS_PER_SECOND = 2.6  # used to estimate duration when audio is not generated yet


def seg_hash(text: str, voice: dict[str, Any]) -> str:
    payload = json.dumps(
        {"t": text, "v": voice.get("voice_id"), "m": voice.get("model_id"), "s": voice.get("settings") or {}},
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode()).hexdigest()[:16]


def estimate_duration(text: str) -> float:
    # strip ElevenLabs audio tags like [excited] before counting words
    words = len(re.sub(r"\[[^\]]*\]", " ", text).split())
    return round(max(0.8, words / WORDS_PER_SECOND), 2)


def mp3_duration(path: Path) -> float:
    from mutagen.mp3 import MP3

    return round(float(MP3(str(path)).info.length), 3)


def _api_error(e: Exception) -> str:
    """Compact message from an ElevenLabs ApiError (drops the noisy headers dump)."""
    status = getattr(e, "status_code", None)
    body = getattr(e, "body", None)
    if status is None:
        return str(e)
    detail = body.get("detail", body) if isinstance(body, dict) else body
    if isinstance(detail, dict):
        msg = detail.get("message") or detail
        code = detail.get("code") or detail.get("status")
        hint = ""
        if code == "paid_plan_required":
            hint = " Hint: pick a premade voice (`lv voice list --premade`) and `lv config <slug> --voice <id>`."
        return f"HTTP {status} {code}: {msg}{hint}"
    return f"HTTP {status}: {detail}"


def get_client():
    load_dotenv_files()
    key = os.environ.get("ELEVENLABS_API_KEY")
    if not key:
        raise LVError("ELEVENLABS_API_KEY not set. Copy .env.example to .env and fill it in.")
    from elevenlabs.client import ElevenLabs

    return ElevenLabs(api_key=key)


def load_index(project: Project) -> dict[str, Any]:
    return read_json(project.audio_index_path, {}) or {}


def save_index(project: Project, index: dict[str, Any]) -> None:
    write_json(project.audio_index_path, index)


def segment_status(project: Project, scene_id: str, seg: dict[str, Any], index: dict[str, Any] | None = None) -> str:
    """'ok' | 'missing' | 'stale'"""
    index = index if index is not None else load_index(project)
    entry = index.get(scene_id, {}).get(seg["id"])
    if not entry or not (project.dir / entry["file"]).exists():
        return "missing"
    if entry.get("hash") != seg_hash(seg["text"], project.data["voice"]):
        return "stale"
    return "ok"


def plan(project: Project, scene_ids: list[str], force: bool = False) -> list[dict[str, Any]]:
    """Which segments need generation."""
    index = load_index(project)
    todo = []
    for sid in scene_ids:
        scene = project.get_scene(sid)
        for seg in scene["segments"]:
            st = segment_status(project, sid, seg, index)
            if force or st != "ok":
                todo.append({"scene": sid, "seg": seg["id"], "status": st, "chars": len(seg["text"])})
    return todo


def generate(
    project: Project,
    scene_ids: list[str],
    force: bool = False,
    seg_filter: set[str] | None = None,
    on_progress: Callable[[str, str], None] | None = None,
) -> dict[str, Any]:
    voice = project.data["voice"]
    index = load_index(project)
    todo = [t for t in plan(project, scene_ids, force) if not seg_filter or t["seg"] in seg_filter]
    generated, chars = [], 0
    if not todo:
        return {"generated": [], "skipped_all": True, "chars": 0}

    if voice["model_id"] == "kokoro":
        from .local_tts import synthesizer

        try:
            speak = synthesizer(voice)
        except Exception as exc:
            raise LVError(f"Kokoro initialization failed: {exc}") from exc
    else:
        speak = None
        client = get_client()
        settings = None
        if voice.get("settings"):
            from elevenlabs.types import VoiceSettings

            settings = VoiceSettings(**voice["settings"])

    for t in todo:
        sid, gid = t["scene"], t["seg"]
        segs = project.get_scene(sid)["segments"]
        i = next(k for k, g in enumerate(segs) if g["id"] == gid)
        seg = segs[i]
        if on_progress:
            on_progress(sid, gid)
        if speak:
            try:
                audio = speak(seg["text"])
            except Exception as exc:
                raise LVError(f"Kokoro failed for {sid}/{gid}: {exc}") from exc
        else:
            kwargs: dict[str, Any] = {
                "voice_id": voice["voice_id"],
                "text": seg["text"],
                "model_id": voice["model_id"],
                "output_format": "mp3_44100_128",
            }
            if settings is not None:
                kwargs["voice_settings"] = settings
            # Context for natural prosody across segment boundaries (not all models support it)
            if voice.get("use_context", True):
                if i > 0:
                    kwargs["previous_text"] = segs[i - 1]["text"]
                if i + 1 < len(segs):
                    kwargs["next_text"] = segs[i + 1]["text"]
            try:
                audio = b"".join(client.text_to_speech.convert(**kwargs))
            except Exception as e:
                # Some models reject previous_text/next_text (400/422): retry once without them.
                if getattr(e, "status_code", None) in (400, 422) and ("previous_text" in kwargs or "next_text" in kwargs):
                    kwargs.pop("previous_text", None)
                    kwargs.pop("next_text", None)
                    try:
                        audio = b"".join(client.text_to_speech.convert(**kwargs))
                    except Exception as e2:
                        raise LVError(f"ElevenLabs failed for {sid}/{gid}: {_api_error(e2)}") from e2
                else:
                    raise LVError(f"ElevenLabs failed for {sid}/{gid}: {_api_error(e)}") from e
        out = project.seg_audio_path(sid, gid)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(audio)
        dur = mp3_duration(out)
        index.setdefault(sid, {})[gid] = {
            "file": str(out.relative_to(project.dir)),
            "hash": seg_hash(seg["text"], voice),
            "duration": dur,
            "chars": len(seg["text"]),
        }
        save_index(project, index)  # save after each so partial progress survives errors
        generated.append({"scene": sid, "seg": gid, "duration": dur, "file": str(out)})
        chars += len(seg["text"])
    return {"generated": generated, "skipped_all": False, "chars": chars}


def prune(project: Project) -> list[str]:
    """Remove audio files/index entries for segments no longer in the manifest."""
    index = load_index(project)
    valid = {s["id"]: {g["id"] for g in s["segments"]} for s in project.scenes}
    removed = []
    for sid in list(index):
        for gid in list(index[sid]):
            if sid not in valid or gid not in valid[sid]:
                f = project.dir / index[sid][gid]["file"]
                if f.exists():
                    f.unlink()
                del index[sid][gid]
                removed.append(f"{sid}/{gid}")
        if not index[sid]:
            del index[sid]
    save_index(project, index)
    return removed


def list_voices(search: str | None = None, limit: int = 30, category: str | None = None) -> list[dict[str, Any]]:
    client = get_client()
    try:
        resp = client.voices.search(search=search, page_size=limit, category=category)
    except Exception as e:
        raise LVError(f"ElevenLabs voice list failed: {_api_error(e)}") from e
    out = []
    for v in resp.voices:
        labels = getattr(v, "labels", None) or {}
        out.append(
            {
                "voice_id": v.voice_id,
                "name": v.name,
                "category": getattr(v, "category", None),
                "labels": dict(labels) if labels else {},
            }
        )
    return out
