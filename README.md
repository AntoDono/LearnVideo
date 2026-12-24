# LearnVideo

Build narrated explainer videos from the command line. Write the script in Markdown or JSON, animate each scene in Python, and let LearnVideo time the animation to the recorded speech.

![A script feeds ManimGL animation and Kokoro or ElevenLabs narration, combined into MP4 video and SRT subtitles](docs/pipeline.svg)

[Agent guide](AGENTS.md) · [First preview](#first-preview) · [Narrated video](#narrated-video) · [Local files](#local-files)

## Install

You need [uv](https://docs.astral.sh/uv/), [FFmpeg](https://ffmpeg.org/download.html) including `ffprobe`, and a working OpenGL environment for [ManimGL](https://github.com/3b1b/manim). The repo pins Python 3.12. On macOS with Homebrew, install the prerequisites with `brew install uv ffmpeg pkg-config cairo pango`.

```sh
git clone https://github.com/AntoDono/LearnVideo.git
cd LearnVideo
uv sync --locked
uv run lv doctor
```

Run commands from the repository root. Missing LaTeX and ElevenLabs credentials are fine for the preview below. For formulas using `Tex` or `TexText`, install LaTeX and run `uv run lv doctor --tex`.

## First preview

This creates a one-scene project and animates its title. No API key or script file is needed.

```sh
uv run lv new first-wave --title "How waves travel"
uv run lv scene add first-wave 01_intro --title "How waves travel" \
  --text "A wave carries energy from one place to another."
uv run lv check first-wave
uv run lv render first-wave -q preview
uv run lv frame first-wave 01_intro --at 2
```

Watch `projects/first-wave/renders/01_intro__preview.mp4` and inspect the still in `projects/first-wave/frames/`. The preview is silent and estimates speech duration until audio exists.

Edit `projects/first-wave/scenes/01_intro.py` to animate the wave. Keep the animation inside the generated `with self.voice("seg_01") as dur:` block. Use `dur` to set animation timing, then repeat the check, render and frame commands.

## Narrated video

### Local British English with Kokoro

Run setup once to download and verify the [Kokoro ONNX model and voices](https://github.com/thewh1teagle/kokoro-onnx/releases/tag/model-files-v1.0) in `.models/kokoro/` (354 MB). Speech generation then runs offline without an API key.

```sh
uv run lv voice setup
uv run lv config first-wave --model kokoro --voice bm_fable
uv run lv build first-wave -q preview
```

Choose `bm_fable` for a softer storytelling voice or `bm_george` for a more grounded delivery. Both use British English pronunciation. Try `uv run lv config first-wave --voice bm_george --speed 0.95` and rebuild to compare. The new build replaces the previous preview.

Use `uv run lv new my-video --model kokoro` for a new local project. To default new projects to Kokoro, set `LV_MODEL_ID=kokoro` and `LV_VOICE_ID=bm_fable` in `.env`. Existing projects keep their settings. Kokoro audio lives under `audio/kokoro-cache/`, separate from ElevenLabs recordings. Only speed applies to local speech.

### ElevenLabs

Copy [.env.example](.env.example) to `.env` if you do not already have one. Set `ELEVENLABS_API_KEY` locally. Choose a voice your account can access with `uv run lv config first-wave --model eleven_v4_turbo --voice VOICE_ID`.

Review the character count first.

```sh
uv run lv voice gen first-wave --dry-run
```

**Building can spend ElevenLabs credits.** Once the script is ready, run the following command to generate missing or changed audio, render at full resolution and assemble the video.

```sh
uv run lv build first-wave -q final
```

Find `first-wave__final.mp4` and `first-wave__final.srt` under `projects/first-wave/final/`. Captions appear below the picture by default. Use `--no-subs` for a build without captions.

## Working with agents

Start with [AGENTS.md](AGENTS.md) or `uv run lv guide`. For structured results, put `--json` immediately after `lv`, as in `uv run lv --json info first-wave`. Use `uv run lv --help` to explore commands.

A starter task for an agent:

> Read AGENTS.md. Create a new project explaining how a pendulum swings. Import a two-scene script, animate each segment, and render silent previews. Inspect frames from both scenes and fix any overlaps. Report the preview paths and dry-run character count. Stop before generating speech.

## Local files

Git ignores the entire `projects/` directory and local `.env` files. LearnVideo creates the directory automatically. **Back up your projects separately**, including scene code, assets and cached audio. A new checkout will not restore them.

| Inside `projects/<slug>/` | What belongs there |
| --- | --- |
| `project.json` | Settings and narration managed by the CLI |
| `script.md` | Generated reading copy, overwritten on save |
| `scenes/` and `assets/` | Python animations and source artwork |
| `audio/` | Cached speech and durations |
| `renders/` and `frames/` | Silent videos, cue times and inspection stills |
| `build/` and `final/` | Narrated scenes and assembled deliverables |

To store projects elsewhere, set `LV_PROJECTS_DIR` in `.env` to an absolute path outside the checkout. Changing the setting does not move existing files.

## License

LearnVideo is available under the [MIT License](LICENSE). The separately downloaded Kokoro model and voices, third-party dependencies, and ElevenLabs services have their own terms.
