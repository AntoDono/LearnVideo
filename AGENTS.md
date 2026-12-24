# LearnVideo — agent guide

CLI (`lv`) for building narrated explainer videos: **manimgl** animation + **Kokoro or ElevenLabs** voice-over.
Run everything from the repo root with `uv run lv ...`. Put `--json` right after `lv` for machine output
(`{"ok": true, ...}` / `{"ok": false, "error": "..."}`, exit 1 on failure). Progress logs go to stderr.

## Start here

1. Run `uv sync --locked` on a fresh clone, then `uv run lv --json doctor` and `uv run lv --json list`.
   Check individual doctor results. A missing API key or LaTeX is fine for silent previews using `Text`.
2. For existing work, inspect `uv run lv --json info <slug>` and the scene files before editing.
   Script import replaces the scene list by default. Use `--merge` for upserts and keep input scripts separate from the generated mirror.
3. Check, preview, and inspect actual frames before generating voice. Run the voice dry run first.
   If the user only wants a preview, stop before voice generation or build. Both can spend credits.
4. Report output paths, checks performed and any remaining warnings. See the [README](README.md#first-preview) for a runnable example.

Keep all project material under `projects/` or the configured `LV_PROJECTS_DIR` outside the repo.
Never force-add ignored files, print credentials, or clean local workspaces as part of repository maintenance.
Before publishing, verify `git ls-files -- projects/` returns nothing and inspect `git diff --cached --name-status`.

## Mental model

- A **project** = one video = `projects/<slug>/`.
- A project is an ordered list of **scenes**; each scene = one manimgl `Scene` class in `scenes/<scene_id>.py`.
- Each scene has ordered **narration segments** (`seg_01`, `seg_02`, ...) stored in `project.json`.
- Scene code wraps animations in `with self.voice("seg_01"):` — the narration plays from that moment, and the block
  waits until the narration finishes. Timing always follows the real audio length.
- Narration text lives ONLY in `project.json` (edit via `lv seg ...` / `lv script import`). Never hardcode it in scene code.

```
projects/<slug>/
  project.json        # source of truth: title, voice, resolution, fps, scenes[] -> segments[]
  script.md           # auto-generated readable mirror of narration (do not edit; edit via CLI)
  scenes/<id>.py      # manimgl code, one VoiceScene subclass per file
  assets/             # images/svgs you want to use in scenes (cwd during render = project dir)
  audio/<id>/<seg>.mp3, audio/index.json   # TTS output + durations (cached by text+voice hash)
  renders/<id>__<quality>.mp4 + .timeline.json   # silent manim renders + voice cue times
  build/<id>__<quality>.mp4                        # render + muxed narration
  frames/*.png                                     # stills for visual inspection
  final/<slug>__<quality>.mp4 (+ .srt)            # finished video (+ subtitles file when captions are on)
```

Qualities: `preview` (854x480 @15fps, fast), `medium` (1280x720), `final` (project resolution, default 1080p30).

## Workflow (recommended order)

```bash
uv run lv doctor                                   # env check (add --tex to test LaTeX)
uv run lv new fourier-series --title "Fourier Series"
uv run lv script import fourier-series script.md   # whole narration at once (or JSON, or '-' for stdin)
# -> creates scenes/<id>.py skeletons. Now write the animation code in each scene file.
uv run lv check fourier-series                     # static validation (classes, segment ids, audio status)
uv run lv render fourier-series -q preview         # fast silent render; uses estimated timing if no audio yet
uv run lv frame fourier-series 01_intro --every 2  # PNG stills -> LOOK at them, fix layout/overlap
uv run lv voice gen fourier-series --dry-run       # what will be sent to ElevenLabs (costs credits)
uv run lv voice gen fourier-series                 # generate audio (cached; only missing/stale)
uv run lv build fourier-series -q final            # voice -> render -> mux -> concat
uv run lv info fourier-series                      # full status
```

Cheap iteration: write code → `render -q preview --scene X` → `frame` → fix. Generate voice once narration is final;
editing a segment's text marks only that segment stale.

## Script import formats

Markdown (`.md`):
```markdown
# Fourier Series
## 01_intro: Intro | Optional on-screen title
[seg_01] Any periodic signal can be built from sine waves.

[seg_02] Let's build a square wave, one sine at a time.
## 02_build: BuildSquare
Paragraphs separated by blank lines become segments; [ids] are optional.
```

JSON:
```json
{"title": "Fourier Series",
 "scenes": [{"id": "01_intro", "class": "Intro", "title": "...",
             "segments": [{"id": "seg_01", "text": "..."}, "plain strings also work"]}]}
```
`import` replaces all scenes unless `--merge` (upsert by scene id). Existing scene files are never overwritten.

## Command reference

| Command | Purpose |
|---|---|
| `lv doctor [--tex]` | check ffmpeg, LaTeX, manimgl, API key |
| `lv new <slug> [--title --description --voice --model --resolution --fps]` | create project |
| `lv list` / `lv info <slug>` | list projects / full state incl. errors+warnings |
| `lv config <slug> [--title --voice --model --resolution --fps --stability --similarity --style --speed --subs/--no-subs]` | settings |
| `lv scene add <slug> <id> [--class --title --pos --text ...]` | add scene (+ skeleton file) |
| `lv scene list / rm / mv <slug> <id> <pos> / set <slug> <id> [--class --title]` | manage scenes |
| `lv scene template <slug> <id> [--force/--stdout]` | regenerate skeleton from segments |
| `lv seg add <slug> <scene> -t "text" [--id --pos]` | add narration segment |
| `lv seg set <slug> <scene> <seg> -t "text"` / `lv seg rm ...` / `lv seg list <slug> [scene]` | edit segments |
| `lv script import <slug> <file\|-> [--merge --format]` / `lv script export <slug> [--format json]` | bulk narration |
| `lv voice gen <slug> [--scene a,b --seg seg_01 --force --dry-run]` | ElevenLabs TTS |
| `lv voice list [--search]` / `lv voice prune <slug>` / `lv voice play <slug> <scene> <seg>` | voices / cleanup / listen |
| `lv render <slug> [--scene a,b -q preview\|medium\|final --stale --timeout]` | silent manimgl render |
| `lv frame <slug> <scene> [--at 1.5 --at 4 \| --every 2] [-q]` | PNG stills (no flag = fast last frame) |
| `lv check <slug> [-q]` | validation (exit 1 on errors) |
| `lv build <slug> [-q final --scene --skip-voice --rerender --open --subs/--no-subs]` | full pipeline (+ captions, .srt) |
| `lv clean <slug> [--renders --frames --audio --all]` | delete artifacts (`--all` keeps audio) |
| `lv guide` | print this file |

## Writing scene code

```python
from manimlib import *
from learnvideo.runtime import VoiceScene


class BuildSquare(VoiceScene):
    def construct(self):
        axes = Axes((0, 6.5), (-1.5, 1.5), width=11, height=4)

        with self.voice("seg_01") as dur:                 # dur = narration seconds
            self.play(ShowCreation(axes), run_time=min(1.5, dur))
            wave = axes.get_graph(np.sin, color=BLUE)
            self.play(ShowCreation(wave), run_time=dur * 0.5)
        # leaving the block waits for the rest of seg_01 (+0.25s pad)

        with self.voice("seg_02", pad=0.5):               # custom pad after narration
            ...

        self.say("seg_03")                                # narration over a static frame
```

VoiceScene API:
- `with self.voice(seg_id, pad=None, offset=0.0) as dur:` — start narration now (+offset), yield duration.
- `self.say(seg_id, pad=None)` — narration with no animation.
- `self.seg_duration(seg_id)`, `self.seg_text(seg_id)` — real duration (or word-count estimate if audio not generated).
- `default_pad = 0.25` class attribute — silence after each segment.

Rules:
- Exactly one VoiceScene subclass per scene file; class name must match the scene's `class` in project.json.
- Voice every segment exactly once, in order. `lv check` flags unknown/unvoiced/duplicate segments.
- Keep animation inside a block shorter than its narration. If it runs >0.5s over, the render reports a warning
  (narration would overlap the next segment). Size run_times from `dur`.
- Animations outside any voice block are silent (fine for brief transitions).
- Frame is 14.2 x 8 units (x ∈ [-7.1, 7.1], y ∈ [-4, 4]). Keep content inside ~[-6.5, 6.5] x [-3.6, 3.6].
  Always inspect with `lv frame` — overflow/overlap is the most common bug.
- Asset paths: render cwd is the project dir, so use `ImageMobject("assets/foo.png")`, `SVGMobject("assets/x.svg")`.
- `Text(...)` needs no LaTeX. `Tex(...)` / `TexText(...)` need LaTeX — verify with `lv doctor --tex`; if it fails,
  use `Text` (unicode like "x²", "∫", "→" works). (`lv` puts a `latex` shim on PATH that strips manimgl's
  `-no-pdf` flag, which MiKTeX rejects.) A new LaTeX package may trigger a MiKTeX install prompt on first use.
- **manimgl 1.7.2 quirk:** the `color=` constructor kwarg is ignored on `Text`, `Tex`, `Dot`, `Arrow` (they render
  white). Use `.set_color(YELLOW)` after construction, or `t2c={...}` for parts of Tex/Text. (`color=` does work on
  `axes.get_graph`, `SurroundingRectangle`, and animations like `Indicate`/`Flash`.)
- Background is black (`"background": "#000000"` in project.json) by default. Keep it black unless the user asks
  otherwise; design colors for a black background (bright strokes, avoid dark greys/blues for content).

manimgl ≠ ManimCE. Common manimgl names: `ShowCreation` (not Create), `Tex` / `TexText`, `Text`,
`axes.get_graph(f)`, `FadeIn`, `FadeOut`, `Write`, `Transform`, `ReplacementTransform`, `TransformMatchingTex`,
`Indicate`, `LaggedStart`, `mob.animate.shift(...)`, `always_redraw`, `ValueTracker`, `NumberPlane`, `Axes`,
`Arrow`, `Brace`, `SurroundingRectangle`, `VGroup(...).arrange(DOWN, buff=0.5)`. Docs: https://3b1b.github.io/manim/

## Subtitles

- Captions are burned into a black band added **below** the video (video is never covered). On by default;
  projects without a `subtitles` key in project.json count as on.
- Per project: `lv config <slug> --subs` / `--no-subs`. One-off override: `lv build <slug> --no-subs`.
- Added at mux time from the narration text + render timelines, so toggling or rebuilding never needs a re-render
  or new audio — `lv build <slug> --skip-voice` is enough.
- Each segment is split into short chunks (sentences/clauses, ≤ `max_chars`), timed proportionally to length.
  A matching `final/<slug>__<quality>.srt` is written too (useful for YouTube).
- Tuning in project.json: `"subtitles": {"enabled": true, "band": 0.14, "font_scale": 0.30, "max_chars": 70,
  "color": "#FFFFFF", "background": "#000000", "font": null}` (band = fraction of video height).
- Output height grows by the band (1080p → 1920x1232). Drawn with Pillow because Homebrew ffmpeg has no libass.

## Local speech

- Run `uv run lv voice setup` once to install or verify Kokoro (354 MB). The API key check in doctor only matters for ElevenLabs.
- Use `uv run lv new <slug> --model kokoro` or `uv run lv config <slug> --model kokoro --voice bm_fable`. Choose `bm_george` for a more grounded British reading. Use plain English and punctuation. Only `--speed` applies to local speech.
- Confirm the model with `uv run lv --json voice gen <slug> --dry-run`. Generation and builds use the selected model. Kokoro never falls back to paid speech. Its active cache is `audio/kokoro-cache/`.
- To return to ElevenLabs specify both the original model and voice ID. Check the dry run before spending credits.

## ElevenLabs

- Key: `ELEVENLABS_API_KEY` in `.env` (see `.env.example`).
- Defaults: voice `kLhAstPcnnPxqzk6gS5i`, model `eleven_v4_turbo`. Change via `lv config <slug> --voice ... --model ...`.
- Free plan cannot use *library* voices via API (HTTP 402 `paid_plan_required`). Premade voices work, e.g.
  George `JBFqnCBsd6RMkjVDRZzb`. `lv voice list` needs the key to have the `voices_read` permission.
- Neighbouring segment text is sent as `previous_text`/`next_text` for natural prosody (set `"use_context": false`
  under `voice` in project.json to disable).
- Audio is cached by hash(text, voice_id, model_id, settings). Changing voice/settings marks everything stale.
- Use `--dry-run` to see the character count before spending credits.
