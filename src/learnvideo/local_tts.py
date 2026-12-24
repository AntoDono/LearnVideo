"""Kokoro v1 British English. Only setup requires network access."""

import hashlib
import os
import subprocess
from tempfile import TemporaryDirectory
from pathlib import Path
from urllib.request import urlopen

from .project import LVError, find_repo_root

BASE = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
FILES = {
    "kokoro-v1.0.onnx": "7d5df8ecf7d4b1878015a32686053fd0eebe2bc377234608764cc0ef3636a6c5",
    "voices-v1.0.bin": "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d",
}


def model_dir():
    return find_repo_root() / ".models" / "kokoro"


def ready():
    return all((model_dir() / name).is_file() for name in FILES)


def setup():
    root = model_dir()
    root.mkdir(parents=True, exist_ok=True)
    for name, digest in FILES.items():
        target = root / name
        if target.exists():
            with target.open("rb") as current:
                if hashlib.file_digest(current, "sha256").hexdigest() == digest:
                    continue
        try:
            with TemporaryDirectory(dir=root) as stage, (Path(stage) / name).open("wb") as tmp:
                checksum = hashlib.sha256()
                with urlopen(BASE + name, timeout=90) as source:
                    while chunk := source.read(1024 * 1024):
                        checksum.update(chunk)
                        tmp.write(chunk)
                if checksum.hexdigest() != digest:
                    raise LVError(f"Checksum failed for {name}")
                tmp.close()
                os.replace(tmp.name, target)
        except OSError as exc:
            raise LVError(f"Cannot install {name}: {exc}") from exc


def synthesizer(voice):
    if not ready():
        raise LVError("Missing Kokoro files. Run uv run lv voice setup first.")
    from kokoro_onnx import Kokoro

    engine = Kokoro(*(str(model_dir() / name) for name in FILES))
    speed = voice.get("settings", {}).get("speed", 1.0)

    def synthesize(text):
        samples, rate = engine.create(text, voice=voice["voice_id"], lang="en-gb", speed=speed)
        if not samples.size:
            raise LVError("Kokoro produced no speech")
        result = subprocess.run(
            ["ffmpeg", "-v", "error", "-f", "f32le", "-ar", str(rate), "-ac", "1",
             "-i", "pipe:0", "-ar", "44100", "-b:a", "128k", "-f", "mp3", "pipe:1"],
            input=samples.astype("<f4", copy=False).tobytes(), capture_output=True,
        )
        if result.returncode:
            raise LVError(result.stderr.decode(errors="replace"))
        return result.stdout

    return synthesize
