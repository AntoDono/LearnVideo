"""`lv` — LLM-friendly CLI for narrated manimgl videos.

Every command accepts the global `--json` flag (or env LV_JSON=1) for machine-readable output:
    {"ok": true, ...}   on success  (exit 0)
    {"ok": false, "error": "..."}   on failure (exit 1)
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Optional

import typer
from rich.console import Console
from rich.table import Table

from . import assemble, render as render_mod, scaffold, voice as voice_mod
from .project import (
    LVError,
    Project,
    list_slugs,
    load_dotenv_files,
    projects_dir,
    resolve_voice,
    slugify,
)

app = typer.Typer(
    help="LearnVideo: build narrated manimgl explainer videos. Add --json before the command for machine output.",
    no_args_is_help=True,
    add_completion=False,
    pretty_exceptions_enable=False,
)
scene_app = typer.Typer(help="Manage scenes (ordered parts of the video).", no_args_is_help=True)
seg_app = typer.Typer(help="Manage narration segments inside a scene.", no_args_is_help=True)
script_app = typer.Typer(help="Bulk import/export the whole narration script.", no_args_is_help=True)
voice_app = typer.Typer(help="Kokoro and ElevenLabs voice-over generation.", no_args_is_help=True)
app.add_typer(scene_app, name="scene")
app.add_typer(seg_app, name="seg")
app.add_typer(script_app, name="script")
app.add_typer(voice_app, name="voice")

console = Console(stderr=False, soft_wrap=True)
err_console = Console(stderr=True, soft_wrap=True)
STATE = {"json": os.environ.get("LV_JSON") == "1"}


# ---------------- output helpers ----------------

def emit(data: dict[str, Any], human: str | None = None) -> None:
    if STATE["json"]:
        print(json.dumps({"ok": True, **data}, ensure_ascii=False, default=str))
    else:
        if human is not None:
            console.print(human)


def fail(msg: str) -> None:
    if STATE["json"]:
        print(json.dumps({"ok": False, "error": msg}, ensure_ascii=False))
    else:
        err_console.print(f"[bold red]error:[/] {msg}", markup=True, highlight=False)
    raise typer.Exit(1)


def progress(msg: str) -> None:
    """Progress lines go to stderr so --json stdout stays parseable."""
    err_console.print(f"[dim]{msg}[/]")


def run(fn):
    """Decorator: convert LVError into clean failure output."""
    import functools

    @functools.wraps(fn)
    def wrapper(*a, **kw):
        try:
            return fn(*a, **kw)
        except LVError as e:
            fail(str(e))

    return wrapper


@app.callback()
def main(
    json_out: bool = typer.Option(False, "--json", help="Machine-readable JSON output on stdout."),
):
    if json_out:
        STATE["json"] = True
    load_dotenv_files()


# ---------------- environment ----------------

@app.command()
@run
def doctor(tex: bool = typer.Option(False, "--tex", help="Also try compiling a Tex formula (180s timeout; first run may install LaTeX packages).")):
    """Check ffmpeg, LaTeX, manimgl and the ElevenLabs API key."""
    checks = {
        "ffmpeg": bool(shutil.which("ffmpeg")),
        "ffprobe": bool(shutil.which("ffprobe")),
        "latex": bool(shutil.which("latex")),
        "elevenlabs_api_key": bool(os.environ.get("ELEVENLABS_API_KEY")),
        "projects_dir": str(projects_dir()),
    }
    import importlib.util

    checks["manimgl"] = importlib.util.find_spec("manimlib") is not None
    if tex:
        code = "from manimlib import Tex; Tex(r'\\int_0^1 x^2\\,dx')"
        try:
            proc = subprocess.run([sys.executable, "-W", "ignore", "-c", code], capture_output=True, text=True, timeout=180, stdin=subprocess.DEVNULL, env=render_mod.manim_env())
            checks["tex_compile"] = proc.returncode == 0 or (proc.stderr.strip().splitlines() or ["failed"])[-1]
        except subprocess.TimeoutExpired:
            checks["tex_compile"] = "timed out (LaTeX hung; MiKTeX may be waiting to install packages)"
    ok = all(v is True for k, v in checks.items() if k != "projects_dir")
    lines = [f"{'✔' if v is True else ('•' if k == 'projects_dir' else '✘')} {k}: {v}" for k, v in checks.items()]
    if not checks["latex"]:
        lines.append("  (Tex/TexText mobjects need LaTeX; Text works without it)")
    emit({"checks": checks, "all_ok": ok}, "\n".join(lines))


# ---------------- projects ----------------

@app.command()
@run
def new(
    slug: str = typer.Argument(..., help="Folder name, e.g. fourier-transform (auto-slugified)."),
    title: Optional[str] = typer.Option(None, "--title", "-t"),
    description: str = typer.Option("", "--description", "-d"),
    voice_id: Optional[str] = typer.Option(None, "--voice", help="bm_fable, bm_george or ElevenLabs voice ID."),
    model_id: Optional[str] = typer.Option(None, "--model", help="kokoro or ElevenLabs model ID."),
    resolution: str = typer.Option("1920x1080", "--resolution"),
    fps: int = typer.Option(30, "--fps"),
):
    """Create a new project folder under projects/."""
    slug = slugify(slug)
    p = Project.create(slug, title or slug.replace("-", " ").title(), voice_id, model_id, resolution, fps, description)
    emit({"slug": slug, "dir": str(p.dir)}, f"Created project [bold]{slug}[/] at {p.dir}")


@app.command("list")
@run
def list_projects():
    """List all projects."""
    rows = []
    for slug in list_slugs():
        p = Project.load(slug)
        n_seg = sum(len(s["segments"]) for s in p.scenes)
        finals = [q for q in render_mod.QUALITIES if p.final_path(q).exists()]
        rows.append({"slug": slug, "title": p.data.get("title"), "scenes": len(p.scenes), "segments": n_seg, "finals": finals})
    if STATE["json"]:
        emit({"projects": rows})
        return
    if not rows:
        console.print("No projects. Create one: lv new <slug> --title '...'")
        return
    t = Table("slug", "title", "scenes", "segments", "built")
    for r in rows:
        t.add_row(r["slug"], r["title"] or "", str(r["scenes"]), str(r["segments"]), ",".join(r["finals"]) or "-")
    console.print(t)


@app.command()
@run
def info(slug: str):
    """Show full project state: manifest, audio and render status per scene."""
    p = Project.load(slug)
    report = scaffold.check_project(p)
    idx = voice_mod.load_index(p)
    scenes = []
    for s, rep in zip(p.scenes, report["scenes"]):
        segs = []
        for g in s["segments"]:
            e = idx.get(s["id"], {}).get(g["id"], {})
            segs.append({**g, "audio": rep["audio"][g["id"]], "duration": e.get("duration")})
        scenes.append({**s, "segments": segs, "file": str(p.scene_file(s["id"])), "render": rep["render"]})
    total = sum(g["duration"] or voice_mod.estimate_duration(g["text"]) for s in scenes for g in s["segments"])
    data = {
        "slug": p.slug,
        "dir": str(p.dir),
        "title": p.data.get("title"),
        "description": p.data.get("description"),
        "voice": p.data["voice"],
        "resolution": p.data.get("resolution"),
        "fps": p.data.get("fps"),
        "narration_seconds": round(total, 1),
        "scenes": scenes,
        "finals": {q: str(p.final_path(q)) for q in render_mod.QUALITIES if p.final_path(q).exists()},
        "errors": report["errors"],
        "warnings": report["warnings"],
    }
    if STATE["json"]:
        emit(data)
        return
    console.print(f"[bold]{data['title']}[/] ({p.slug})  dir={p.dir}")
    console.print(f"voice={p.data['voice']['voice_id']} model={p.data['voice']['model_id']}  {data['resolution']}@{data['fps']}  ~{data['narration_seconds']}s narration")
    for s in scenes:
        console.print(f"\n[cyan]{s['id']}[/] class={s['class']} render={s['render']}")
        for g in s["segments"]:
            d = f"{g['duration']:.1f}s" if g["duration"] else "--"
            console.print(f"  [{g['audio']:>7}] {g['id']} ({d}): {g['text']}", highlight=False, markup=False)
    for e in data["errors"]:
        console.print(f"[red]error:[/] {e}", highlight=False)
    for w in data["warnings"]:
        console.print(f"[yellow]warn:[/] {w}", highlight=False)
    if data["finals"]:
        console.print(f"\nfinal: {data['finals']}")


@app.command()
@run
def config(
    slug: str,
    title: Optional[str] = typer.Option(None, "--title"),
    description: Optional[str] = typer.Option(None, "--description"),
    voice_id: Optional[str] = typer.Option(None, "--voice"),
    model_id: Optional[str] = typer.Option(None, "--model"),
    resolution: Optional[str] = typer.Option(None, "--resolution"),
    fps: Optional[int] = typer.Option(None, "--fps"),
    stability: Optional[float] = typer.Option(None, "--stability", help="Voice setting 0-1."),
    similarity: Optional[float] = typer.Option(None, "--similarity", help="Voice setting similarity_boost 0-1."),
    style: Optional[float] = typer.Option(None, "--style", help="Voice setting style 0-1."),
    speed: Optional[float] = typer.Option(None, "--speed", help="Voice speed, ~0.7-1.2."),
    subtitles: Optional[bool] = typer.Option(None, "--subs/--no-subs", help="Burn captions into a band below the video."),
):
    """Update project settings (title, voice, resolution...). Voice changes mark audio stale."""
    p = Project.load(slug)
    d = p.data
    for k, v in {"title": title, "description": description, "resolution": resolution, "fps": fps}.items():
        if v is not None:
            d[k] = v
    if voice_id or model_id:
        d["voice"].update(resolve_voice(model_id, voice_id, d["voice"]))
    if d["voice"]["model_id"] == "kokoro" and speed is not None and not 0.5 <= speed <= 2:
        raise LVError("Kokoro speed must be between 0.5 and 2")
    if subtitles is not None:
        sub_cfg = d.get("subtitles") if isinstance(d.get("subtitles"), dict) else {}
        sub_cfg["enabled"] = subtitles
        d["subtitles"] = sub_cfg
    st = d["voice"].setdefault("settings", {})
    for k, v in {"stability": stability, "similarity_boost": similarity, "style": style, "speed": speed}.items():
        if v is not None:
            st[k] = v
    p.save()
    emit({"project": {k: v for k, v in d.items() if k != "scenes"}}, json.dumps({k: v for k, v in d.items() if k != "scenes"}, indent=2))


# ---------------- scenes ----------------

@scene_app.command("add")
@run
def scene_add(
    slug: str,
    scene_id: str = typer.Argument(..., help="e.g. 02_chain_rule"),
    cls: Optional[str] = typer.Option(None, "--class", help="Scene class name (default from id)."),
    title: str = typer.Option("", "--title"),
    position: Optional[int] = typer.Option(None, "--pos", help="1-based position (default: end)."),
    text: Optional[list[str]] = typer.Option(None, "--text", help="Narration segment; repeat for several."),
):
    """Add a scene + template scene file."""
    p = Project.load(slug)
    s = p.add_scene(scene_id, cls, title, position)
    for t in text or []:
        p.add_segment(scene_id, t)
    p.save()
    f = scaffold.write_scene_file(p, s)
    emit({"scene": s, "file": str(p.scene_file(scene_id))}, f"Added scene {scene_id} ({s['class']}) -> {f or p.scene_file(scene_id)}")


@scene_app.command("list")
@run
def scene_list(slug: str):
    """List scenes in order."""
    p = Project.load(slug)
    rows = [{"pos": i + 1, "id": s["id"], "class": s["class"], "title": s.get("title", ""), "segments": len(s["segments"])} for i, s in enumerate(p.scenes)]
    emit({"scenes": rows}, "\n".join(f"{r['pos']}. {r['id']} ({r['class']}) segs={r['segments']} {r['title']}" for r in rows) or "(no scenes)")


@scene_app.command("rm")
@run
def scene_rm(slug: str, scene_id: str, keep_file: bool = typer.Option(False, "--keep-file")):
    """Remove a scene (and its scene file unless --keep-file)."""
    p = Project.load(slug)
    p.remove_scene(scene_id)
    p.save()
    f = p.scene_file(scene_id)
    if f.exists() and not keep_file:
        f.unlink()
    emit({"removed": scene_id}, f"Removed {scene_id}")


@scene_app.command("mv")
@run
def scene_mv(slug: str, scene_id: str, position: int = typer.Argument(..., help="New 1-based position.")):
    """Reorder a scene."""
    p = Project.load(slug)
    p.move_scene(scene_id, position)
    p.save()
    emit({"order": p.scene_ids()}, " -> ".join(p.scene_ids()))


@scene_app.command("set")
@run
def scene_set(
    slug: str,
    scene_id: str,
    cls: Optional[str] = typer.Option(None, "--class"),
    title: Optional[str] = typer.Option(None, "--title"),
):
    """Change a scene's class name or title."""
    p = Project.load(slug)
    s = p.get_scene(scene_id)
    if cls:
        s["class"] = cls
    if title is not None:
        s["title"] = title
    p.save()
    emit({"scene": s}, f"Updated {scene_id}")


@scene_app.command("template")
@run
def scene_template(
    slug: str,
    scene_id: str,
    force: bool = typer.Option(False, "--force", help="Overwrite existing scene file."),
    stdout: bool = typer.Option(False, "--stdout", help="Print template instead of writing."),
):
    """(Re)generate a scene file skeleton from its current segments."""
    p = Project.load(slug)
    s = p.get_scene(scene_id)
    if stdout:
        print(scaffold.scene_template(s))
        return
    f = scaffold.write_scene_file(p, s, overwrite=force)
    if f is None:
        raise LVError(f"{p.scene_file(scene_id)} exists; pass --force to overwrite")
    emit({"file": str(f)}, f"Wrote {f}")


# ---------------- segments ----------------

@seg_app.command("add")
@run
def seg_add(
    slug: str,
    scene_id: str,
    text: str = typer.Option(..., "--text", "-t"),
    seg_id: Optional[str] = typer.Option(None, "--id"),
    position: Optional[int] = typer.Option(None, "--pos"),
):
    """Add a narration segment to a scene."""
    p = Project.load(slug)
    g = p.add_segment(scene_id, text, seg_id, position)
    p.save()
    emit({"scene": scene_id, "segment": g}, f"{scene_id}/{g['id']}: {g['text']}")


@seg_app.command("set")
@run
def seg_set(slug: str, scene_id: str, seg_id: str, text: str = typer.Option(..., "--text", "-t")):
    """Replace a segment's text (its audio becomes stale)."""
    p = Project.load(slug)
    g = p.get_segment(scene_id, seg_id)
    g["text"] = text.strip()
    p.save()
    emit({"scene": scene_id, "segment": g}, f"{scene_id}/{seg_id}: {g['text']}")


@seg_app.command("rm")
@run
def seg_rm(slug: str, scene_id: str, seg_id: str):
    """Delete a segment."""
    p = Project.load(slug)
    g = p.get_segment(scene_id, seg_id)
    p.get_scene(scene_id)["segments"].remove(g)
    p.save()
    emit({"removed": f"{scene_id}/{seg_id}"}, f"Removed {scene_id}/{seg_id} (remember to remove it from the scene code)")


@seg_app.command("list")
@run
def seg_list(slug: str, scene_id: Optional[str] = typer.Argument(None)):
    """List segments (optionally for one scene) with audio status/duration."""
    p = Project.load(slug)
    idx = voice_mod.load_index(p)
    rows = []
    for sid in p.resolve_scene_ids(scene_id):
        for g in p.get_scene(sid)["segments"]:
            e = idx.get(sid, {}).get(g["id"], {})
            rows.append({"scene": sid, "id": g["id"], "text": g["text"], "audio": voice_mod.segment_status(p, sid, g, idx), "duration": e.get("duration")})
    if STATE["json"]:
        emit({"segments": rows})
    else:
        for r in rows:
            d = f"{r['duration']:.1f}s" if r["duration"] else "--"
            console.print(f"{r['scene']}/{r['id']} [{r['audio']}] {d}: {r['text']}", markup=False, highlight=False)


# ---------------- script ----------------

@script_app.command("import")
@run
def script_import(
    slug: str,
    file: str = typer.Argument(..., help="Path to .json/.md script, or '-' for stdin."),
    fmt: Optional[str] = typer.Option(None, "--format", help="json|md (auto-detected)."),
    merge: bool = typer.Option(False, "--merge", help="Upsert scenes instead of replacing all scenes."),
):
    """Load a whole narration script at once. Creates scene files for new scenes.

    JSON: {"title": "...", "scenes": [{"id": "01_intro", "class": "Intro", "title": "...",
           "segments": [{"id": "seg_01", "text": "..."}, "or just a string"]}]}

    Markdown:  ## 01_intro: Intro | Optional title
               [seg_01] Paragraph one.            (blank line separates segments; [id] optional)
    """
    p = Project.load(slug)
    text = sys.stdin.read() if file == "-" else Path(file).read_text()
    if fmt is None and file.endswith(".md"):
        fmt = "md"
    data = scaffold.load_script(text, fmt)
    res = scaffold.import_script(p, data, merge=merge)
    emit(res, f"Imported {len(res['scenes'])} scenes. New scene files: {len(res['created_files'])}")


@script_app.command("export")
@run
def script_export(slug: str, fmt: str = typer.Option("md", "--format", help="md|json")):
    """Print the narration script."""
    p = Project.load(slug)
    if fmt == "json":
        data = {"title": p.data.get("title"), "scenes": p.scenes}
        if STATE["json"]:
            emit(data)
        else:
            print(json.dumps(data, indent=2, ensure_ascii=False))
    else:
        md = p.to_markdown()
        emit({"markdown": md}, None) if STATE["json"] else print(md)


# ---------------- voice ----------------

@voice_app.command("setup")
@run
def voice_setup():
    """Download and verify Kokoro v1 model and voices (354 MB)."""
    from . import local_tts

    local_tts.setup()
    emit({"dir": str(local_tts.model_dir())}, f"Kokoro ready in {local_tts.model_dir()}")


@voice_app.command("gen")
@run
def voice_gen(
    slug: str,
    scene: Optional[str] = typer.Option(None, "--scene", "-s", help="Scene id(s), comma-separated."),
    seg: Optional[str] = typer.Option(None, "--seg", help="Only these segment id(s), comma-separated."),
    force: bool = typer.Option(False, "--force", help="Regenerate even if cached."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Show what would be generated + char count."),
):
    """Generate narration for missing/stale segments (cached by text+voice hash)."""
    p = Project.load(slug)
    ids = p.resolve_scene_ids(scene)
    segs = {x.strip() for x in seg.split(",")} if seg else None
    if dry_run:
        todo = [t for t in voice_mod.plan(p, ids, force) if not segs or t["seg"] in segs]
        model = p.data["voice"]["model_id"]
        emit({"model": model, "todo": todo, "chars": sum(t["chars"] for t in todo)}, f"{model}: {len(todo)} segments, {sum(t['chars'] for t in todo)} chars:\n" + "\n".join(f"  {t['scene']}/{t['seg']} ({t['status']})" for t in todo))
        return
    res = voice_mod.generate(p, ids, force, segs, on_progress=lambda s, g: progress(f"tts {s}/{g}"))
    if res["skipped_all"]:
        emit(res, "All audio up to date.")
    else:
        emit(res, f"Generated {len(res['generated'])} segments ({res['chars']} chars).")


@voice_app.command("list")
@run
def voice_list(
    search: Optional[str] = typer.Option(None, "--search"),
    limit: int = typer.Option(30, "--limit"),
    premade: bool = typer.Option(False, "--premade", help="Only premade voices (usable on the free plan)."),
):
    """List ElevenLabs voices available to your key."""
    vs = voice_mod.list_voices(search, limit, "premade" if premade else None)
    emit({"voices": vs}, "\n".join(f"{v['voice_id']}  {v['name']}  [{v['category']}]  {v['labels']}" for v in vs))


@voice_app.command("prune")
@run
def voice_prune(slug: str):
    """Delete audio for segments that no longer exist."""
    p = Project.load(slug)
    removed = voice_mod.prune(p)
    emit({"removed": removed}, f"Removed {len(removed)} orphan audio files")


@voice_app.command("play")
@run
def voice_play(slug: str, scene_id: str, seg_id: str):
    """Play one segment's audio locally (macOS afplay / ffplay)."""
    p = Project.load(slug)
    f = p.seg_audio_path(scene_id, seg_id)
    if not f.exists():
        raise LVError(f"No audio at {f}")
    player = ["afplay", str(f)] if shutil.which("afplay") else ["ffplay", "-nodisp", "-autoexit", str(f)]
    subprocess.run(player)
    emit({"file": str(f)})


# ---------------- render / frames ----------------

QUALITY_HELP = "preview (480p15, fast) | medium (720p) | final (project resolution)"


@app.command()
@run
def render(
    slug: str,
    scene: Optional[str] = typer.Option(None, "--scene", "-s", help="Scene id(s), comma-separated. Default all."),
    quality: str = typer.Option("preview", "--quality", "-q", help=QUALITY_HELP),
    only_stale: bool = typer.Option(False, "--stale", help="Skip scenes whose render is up to date."),
    timeout: Optional[int] = typer.Option(None, "--timeout", help="Per-scene timeout seconds."),
):
    """Render scene videos with manimgl (no audio). Uses real audio durations if generated, else estimates."""
    p = Project.load(slug)
    results = []
    for sid in p.resolve_scene_ids(scene):
        if only_stale and render_mod.is_render_stale(p, sid, quality) == "ok":
            results.append({"scene": sid, "skipped": True})
            continue
        progress(f"render {sid} [{quality}]")
        results.append(render_mod.render_scene(p, sid, quality, timeout))
    if STATE["json"]:
        emit({"renders": results})
        return
    for r in results:
        if r.get("skipped"):
            console.print(f"{r['scene']}: up to date")
            continue
        console.print(f"[green]✔[/] {r['scene']}: {r['video']} ({r['duration']}s)")
        for w in r["warnings"]:
            console.print(f"   [yellow]warn:[/] {w}", highlight=False)
        if r["estimated_audio"]:
            console.print(f"   [dim]estimated timing for: {', '.join(r['estimated_audio'])}[/]")


@app.command()
@run
def frame(
    slug: str,
    scene_id: str,
    at: Optional[list[float]] = typer.Option(None, "--at", help="Timestamp(s) in seconds; repeatable. Omit for last frame."),
    every: Optional[float] = typer.Option(None, "--every", help="Grab a frame every N seconds."),
    quality: str = typer.Option("preview", "--quality", "-q", help="Render to sample from when using --at/--every."),
):
    """Save PNG still(s) of a scene so you can visually inspect the layout.

    No --at: fast last-frame render (animations skipped).
    --at/--every: samples the rendered video (renders it first if missing/stale)."""
    p = Project.load(slug)
    p.get_scene(scene_id)
    if not at and not every:
        f = render_mod.render_last_frame(p, scene_id)
        emit({"frames": [str(f)]}, str(f))
        return
    if render_mod.is_render_stale(p, scene_id, quality) != "ok":
        progress(f"render {scene_id} [{quality}]")
        render_mod.render_scene(p, scene_id, quality)
    video = p.render_path(scene_id, quality)
    times = list(at or [])
    if every:
        dur = assemble.probe_duration(video)
        t = 0.0
        while t < dur:
            times.append(round(t, 2))
            t += every
    dur = assemble.probe_duration(video)
    times = sorted({min(t, max(0.0, dur - 0.05)) for t in times})
    paths = render_mod.extract_frames(video, times, p.frames_dir, f"{scene_id}__{quality}")
    emit({"frames": [str(x) for x in paths], "video_duration": dur}, "\n".join(map(str, paths)))


# ---------------- validate / build ----------------

@app.command()
@run
def check(slug: str, quality: str = typer.Option("final", "--quality", "-q")):
    """Static validation: scene files, classes, segment references, audio + render freshness."""
    p = Project.load(slug)
    rep = scaffold.check_project(p, quality)
    if STATE["json"]:
        print(json.dumps(rep, ensure_ascii=False))
        if not rep["ok"]:
            raise typer.Exit(1)
        return
    for e in rep["errors"]:
        console.print(f"[red]error:[/] {e}", highlight=False)
    for w in rep["warnings"]:
        console.print(f"[yellow]warn:[/] {w}", highlight=False)
    console.print("[green]OK[/]" if rep["ok"] else "[red]FAILED[/]")
    if not rep["ok"]:
        raise typer.Exit(1)


@app.command()
@run
def build(
    slug: str,
    quality: str = typer.Option("final", "--quality", "-q", help=QUALITY_HELP),
    scene: Optional[str] = typer.Option(None, "--scene", "-s", help="Build subset of scenes (comma-separated)."),
    skip_voice: bool = typer.Option(False, "--skip-voice", help="Skip speech generation; use whatever audio exists."),
    rerender: bool = typer.Option(False, "--rerender", help="Re-render even if renders look up to date."),
    open_after: bool = typer.Option(False, "--open", help="Open the final video when done."),
    subtitles: Optional[bool] = typer.Option(
        None, "--subs/--no-subs", help="Override the project's subtitle setting for this build."
    ),
):
    """Full pipeline: voice gen -> render -> mux audio (+ caption band) -> concat -> final/<slug>__<quality>.mp4

    Subtitles are added at mux time, so toggling them never needs a re-render."""
    p = Project.load(slug)
    ids = p.resolve_scene_ids(scene)
    rep = scaffold.check_project(p, quality)
    if not rep["ok"]:
        raise LVError("check failed:\n" + "\n".join(rep["errors"]))
    if not skip_voice:
        res = voice_mod.generate(p, ids, on_progress=lambda s, g: progress(f"tts {s}/{g}"))
        if res["generated"]:
            progress(f"generated {len(res['generated'])} audio segments")
    renders, built = [], []
    for sid in ids:
        if rerender or render_mod.is_render_stale(p, sid, quality) != "ok":
            progress(f"render {sid} [{quality}]")
            renders.append(render_mod.render_scene(p, sid, quality))
        progress(f"mux {sid}")
        built.append(assemble.mux_scene(p, sid, quality, subtitles))
    progress("concat")
    out = assemble.concat(p, ids, quality)
    srt = assemble.write_final_srt(p, built, quality)
    stale_srt = p.final_path(quality).with_suffix(".srt")
    if srt is None and stale_srt.exists():
        stale_srt.unlink()
    dur = assemble.probe_duration(out)
    warnings = [w for r in renders for w in r.get("warnings", [])]
    missing = [f"{b['scene']}/{m}" for b in built for m in b["missing_audio"]]
    if open_after and shutil.which("open"):
        subprocess.run(["open", str(out)])
    emit(
        {
            "final": str(out),
            "srt": str(srt) if srt else None,
            "duration": dur,
            "scenes": [{k: v for k, v in b.items() if k != "captions"} for b in built],
            "warnings": warnings,
            "missing_audio": missing,
        },
        f"[green]✔[/] {out} ({dur}s)" + (f"\n  subtitles: {srt}" if srt else "") + "".join(f"\n  [yellow]warn:[/] {w}" for w in warnings) + (f"\n  [yellow]missing audio:[/] {missing}" if missing else ""),
    )


@app.command()
@run
def clean(
    slug: str,
    renders: bool = typer.Option(False, "--renders"),
    audio: bool = typer.Option(False, "--audio", help="Deletes generated audio (costs credits to regenerate)."),
    frames: bool = typer.Option(False, "--frames"),
    all_: bool = typer.Option(False, "--all", help="renders + build + frames + final (NOT audio)."),
):
    """Delete generated artifacts."""
    p = Project.load(slug)
    targets = []
    if renders or all_:
        targets += [p.renders_dir, p.build_dir]
    if frames or all_:
        targets.append(p.frames_dir)
    if all_:
        targets.append(p.final_dir)
    if audio:
        targets.append(p.audio_dir)
    if not targets:
        raise LVError("Nothing selected. Use --renders, --frames, --audio or --all")
    for d in targets:
        if d.exists():
            shutil.rmtree(d)
        d.mkdir(parents=True, exist_ok=True)
    emit({"cleaned": [str(d) for d in targets]}, "Cleaned: " + ", ".join(d.name for d in targets))


@app.command()
@run
def guide():
    """Print the LLM authoring guide (AGENTS.md)."""
    from .project import find_repo_root

    f = find_repo_root() / "AGENTS.md"
    text = f.read_text() if f.exists() else "AGENTS.md not found"
    emit({"guide": text}, None) if STATE["json"] else print(text)


if __name__ == "__main__":
    app()
