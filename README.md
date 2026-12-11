# Hypno Pipeline

Fully local hypnosis audio pipeline:
1. **Generate** tagged spoken scripts section-by-section with a local LLM (`llama-server` + Gemma 4 31B abliterated Q4_K_M).
2. **Lint** and auto-fix script formatting against the TTS contract.
3. **Render** finished MP3/FLAC audio with a local TTS model (`Qwen3-TTS-12Hz-1.7B-CustomVoice`) + FFmpeg (`librubberband`, `aecho`, `loudnorm`).

The LLM and TTS models are never loaded in VRAM at the same time: `run_session.py` stops `llama-server` and verifies VRAM is freed before loading Qwen3-TTS.

All downloads and model caches stay inside the project folder (`models/`, `downloads/`, `bin/`, `.venv/`).

## Layout

```text
hypno-pipeline/
  models/                        # GGUF model (gemma-4-31B-it-abliterated-Q4_K_M.gguf)
  downloads/                     # Archives, Hugging Face cache (Qwen3-TTS, faster-whisper), uv cache, logs
  bin/                           # Portable llama-server (CUDA) and ffmpeg/ffprobe
  prompts/                       # Built-in system prompts (classic trance & mantra/affirmations, full and compact)
  saved_prompts/                 # Private user-saved prompts & progressions (gitignored)
  briefs/                        # Markdown session briefs (user briefs gitignored)
  scripts/                       # Generated and edited tagged scripts (user scripts gitignored)
  output/                        # Rendered MP3/FLAC audio (gitignored)
  cache/                         # Per-line TTS WAV cache (gitignored)
  start_llm.ps1                  # Starts llama-server with tuned GPU offload
  start_app.ps1                  # Launches the Hypno Studio local web UI
  app.py                         # FastAPI backend for the local web UI
  web/                           # Web UI frontend assets (HTML/CSS/JS)
  generate.py                    # Brief -> tagged script (section by section, streaming + loop guard)
  lint.py                        # Format validator and auto-fixer
  render.py                      # Tagged script -> MP3/FLAC via Qwen3-TTS + FFmpeg
  run_session.py                 # End-to-end orchestrator
```

## Web App (Hypno Studio)

Launch the local web interface (auto-opens `http://127.0.0.1:7860`):

```powershell
.\start_app.ps1
```

Or run directly with Python:

```powershell
.\.venv\Scripts\python.exe app.py
```

The web UI supports:
- Switching between **Classic Trance** (guided induction, deepener, suggestions, reinforcement, emergence) and **Mantra & Affirmations** (subconscious framing and paced listener repetition over time)
- Saving, loading, progressing (**Save Next** auto-increments version numbers), and deleting prompts locally in `saved_prompts/` (preserving style, mode, and length; fully excluded from Git)
- Freeform prompts or structured Markdown briefs (loadable from `briefs/`)
- Viewing, editing, reloading, and saving the system prompt (`full` or `compact`) for either style
- Live-streamed script generation, inline editing, and one-click `Lint & Fix`
- MP3 rendering with female voices (`serena`, `vivian`, `sohee`, `ono_anna`), native Windows folder picker, custom filename, collapsible audio options (reverb, pink noise / binaural bed, line/paragraph gaps), automatic VRAM handoff, and a built-in MP3 player.

## Quick Start

Activate the project environment (or call `.\.venv\Scripts\python.exe` directly):

```powershell
.\.venv\Scripts\Activate.ps1
```

### End-to-End Session

```powershell
python run_session.py briefs/evening_calm.md --voice serena --bed binaural --reverb
python run_session.py briefs/daily_mantras.md --style mantra --voice serena --reverb
```

### Run Individual Stages

1. **Start the LLM server manually** (in a separate terminal):
   ```powershell
   .\start_llm.ps1
   ```
2. **Generate a script from a brief** (all sections, or one section with `--section`; pass `--style classic` or `--style mantra`):
   ```powershell
   python generate.py briefs/evening_calm.md
   python generate.py briefs/daily_mantras.md --style mantra
   python generate.py briefs/evening_calm.md --section induction --compact
   ```
3. **Lint and auto-fix a script**:
   ```powershell
   python lint.py scripts/evening_calm.txt
   ```
4. **Stop `llama-server`**, then **render audio** (re-rendering an edited script reuses `cache/` for unchanged lines):
   ```powershell
   python render.py scripts/evening_calm.txt --voice serena --bed binaural --beat 6 --reverb
   ```
   Useful `render.py` options:
   - `--voice <speaker>`: `serena` (default), `vivian`, `sohee`, `ono_anna`, `aiden`, `dylan`, `eric`, `ryan`, `uncle_fu`
   - `--bed none|pink|binaural`, `--beat 6` (Hz), `--bed-db -24`
   - `--reverb`, `--flac`, `--keep-chunks`, `--check` (transcribe with `faster-whisper` and flag mismatches)
   - `--line-gap 0.6`, `--para-gap 1.2`

5. **Re-render an edited script via `run_session.py`** (without starting the LLM):
   ```powershell
   python run_session.py scripts/evening_calm.txt --only render --voice serena --bed binaural --reverb
   ```

## Tagged Script Format

Each line in `scripts/*.txt` is one of:
- Plain spoken sentence/phrase (4–15 words, max 25, numbers spelled out)
- `[style: <delivery instruction>]`
- `[pause N]` (0.5–10 seconds of silence)
- `[speed N]` (0.6–1.0 pitch-preserving tempo factor)
- `[voice <speaker>]` (optional speaker switch)
- `# section comment` (not spoken)
- Empty line (paragraph pause, default 1.2 s)
