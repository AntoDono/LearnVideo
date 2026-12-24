"""Scene file templates, script import/export parsing, and project validation."""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path
from typing import Any

from .project import LVError, Project, class_name_from_id
from . import voice as voice_mod
from . import render as render_mod

SCENE_TEMPLATE = '''from manimlib import *
from learnvideo.runtime import VoiceScene

# Narration lives in project.json (edit with `lv seg ...`). Segments:
{seg_comments}

class {cls}(VoiceScene):
    def construct(self):
{body}
'''


def scene_template(scene: dict[str, Any]) -> str:
    segs = scene.get("segments", [])
    seg_comments = "\n".join(f"#   {g['id']}: {g['text'][:90]}" for g in segs) or "#   (none yet)"
    title = scene.get("title") or scene["class"]
    lines = [
        f"        title = Text({json.dumps(title)}, font_size=60)",
    ]
    if segs:
        first, *rest = segs
        lines += [
            f'        with self.voice("{first["id"]}") as dur:',
            "            self.play(Write(title), run_time=min(2, dur))",
        ]
        for g in rest:
            lines += [
                f'        with self.voice("{g["id"]}"):',
                "            pass  # TODO: animate this segment",
            ]
    else:
        lines += ["        self.play(Write(title))", "        self.wait()"]
    return SCENE_TEMPLATE.format(seg_comments=seg_comments, cls=scene["class"], body="\n".join(lines))


def write_scene_file(project: Project, scene: dict[str, Any], overwrite: bool = False) -> Path | None:
    f = project.scene_file(scene["id"])
    if f.exists() and not overwrite:
        return None
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(scene_template(scene))
    return f


# ---------------- script import ----------------

def parse_markdown_script(text: str) -> dict[str, Any]:
    """
    # Optional Title
    ## 01_intro: ClassName | Optional scene title
    [seg_01] First narration paragraph.

    Second paragraph becomes seg_02 (ids optional).
    """
    title = None
    scenes: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None
    para: list[str] = []

    def flush():
        nonlocal para
        if cur is not None and para:
            txt = " ".join(l.strip() for l in para).strip()
            m = re.match(r"^\[([A-Za-z0-9_]+)\]\s*(.*)$", txt, re.S)
            seg = {"text": m.group(2).strip()} if m else {"text": txt}
            if m:
                seg["id"] = m.group(1)
            if seg["text"]:
                cur["segments"].append(seg)
        para = []

    for line in text.splitlines():
        if line.startswith("## "):
            flush()
            head = line[3:].strip()
            stitle = ""
            if "|" in head:
                head, stitle = (x.strip() for x in head.split("|", 1))
            if ":" in head:
                sid, cls = (x.strip() for x in head.split(":", 1))
            else:
                sid, cls = head, ""
            cur = {"id": sid, "class": cls or class_name_from_id(sid), "title": stitle, "segments": []}
            scenes.append(cur)
        elif line.startswith("# ") and cur is None:
            title = line[2:].strip()
        elif not line.strip():
            flush()
        elif line.lstrip().startswith("<!--"):
            continue
        else:
            para.append(line)
    flush()
    out: dict[str, Any] = {"scenes": scenes}
    if title:
        out["title"] = title
    return out


def load_script(text: str, fmt: str | None) -> dict[str, Any]:
    fmt = fmt or ("json" if text.lstrip().startswith("{") else "md")
    if fmt == "json":
        try:
            data = json.loads(text)
        except json.JSONDecodeError as e:
            raise LVError(f"Invalid JSON script: {e}") from e
    elif fmt == "md":
        data = parse_markdown_script(text)
    else:
        raise LVError("format must be json or md")
    if not isinstance(data.get("scenes"), list) or not data["scenes"]:
        raise LVError("Script must contain at least one scene")
    return data


def import_script(project: Project, data: dict[str, Any], merge: bool = False) -> dict[str, Any]:
    if data.get("title"):
        project.data["title"] = data["title"]
    if data.get("description"):
        project.data["description"] = data["description"]
    if isinstance(data.get("voice"), dict):
        project.data["voice"].update(data["voice"])

    if not merge:
        project.data["scenes"] = []
    created_files, updated = [], []
    for s in data["scenes"]:
        sid = s["id"]
        if sid in project.scene_ids():
            scene = project.get_scene(sid)
            scene["segments"] = []
            if s.get("class"):
                scene["class"] = s["class"]
            if "title" in s:
                scene["title"] = s["title"]
            updated.append(sid)
        else:
            scene = project.add_scene(sid, s.get("class") or None, s.get("title", ""))
        for g in s.get("segments", []):
            if isinstance(g, str):
                g = {"text": g}
            project.add_segment(sid, g["text"], g.get("id"))
    project.save()
    for s in project.scenes:
        f = write_scene_file(project, s)
        if f:
            created_files.append(str(f))
    return {"scenes": project.scene_ids(), "updated": updated, "created_files": created_files}


# ---------------- validation ----------------

def _scene_file_info(path: Path) -> dict[str, Any]:
    src = path.read_text()
    try:
        tree = ast.parse(src)
    except SyntaxError as e:
        return {"syntax_error": f"{e.msg} (line {e.lineno})"}
    classes = [n.name for n in tree.body if isinstance(n, ast.ClassDef)]
    voiced: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in ("voice", "say"):
            if node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                voiced.append(node.args[0].value)
    return {"classes": classes, "voiced": voiced}


def check_project(project: Project, quality: str = "final") -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    scenes_report = []
    index = voice_mod.load_index(project)
    if not project.scenes:
        errors.append("project has no scenes")
    for s in project.scenes:
        sid = s["id"]
        rep: dict[str, Any] = {"id": sid, "class": s["class"]}
        f = project.scene_file(sid)
        if not f.exists():
            errors.append(f"{sid}: scene file missing ({f})")
        else:
            info = _scene_file_info(f)
            if "syntax_error" in info:
                errors.append(f"{sid}: syntax error: {info['syntax_error']}")
            else:
                if s["class"] not in info["classes"]:
                    errors.append(f"{sid}: class '{s['class']}' not defined in {f.name} (found: {info['classes']})")
                seg_ids = [g["id"] for g in s["segments"]]
                for v in info["voiced"]:
                    if v not in seg_ids:
                        errors.append(f"{sid}: code voices '{v}' which is not a segment in project.json")
                for g in seg_ids:
                    if g not in info["voiced"]:
                        warnings.append(f"{sid}: segment '{g}' is never voiced in scene code")
                dupes = {v for v in info["voiced"] if info["voiced"].count(v) > 1}
                if dupes:
                    warnings.append(f"{sid}: segments voiced more than once: {sorted(dupes)}")
        audio = {g["id"]: voice_mod.segment_status(project, sid, g, index) for g in s["segments"]}
        bad_audio = [k for k, v in audio.items() if v != "ok"]
        if bad_audio:
            warnings.append(f"{sid}: audio not ready for {bad_audio} (run: lv voice gen {project.slug} --scene {sid})")
        rep["audio"] = audio
        rep["render"] = {q: render_mod.is_render_stale(project, sid, q) for q in render_mod.QUALITIES}
        tl = project.timeline_path(sid, quality)
        if tl.exists():
            for w in json.loads(tl.read_text()).get("warnings", []):
                warnings.append(f"{sid} ({quality} render): {w}")
        scenes_report.append(rep)
    return {"ok": not errors, "errors": errors, "warnings": warnings, "scenes": scenes_report}
