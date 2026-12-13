# Hypno Pipeline

Write a script, edit it and produce an MP3 or FLAC on your PC. Hypno Studio runs on [127.0.0.1:7860](http://127.0.0.1:7860). Speech and text inference stay local.

## Start Studio

From PowerShell in this project folder, launch the configured installation with

```powershell
.\start_app.ps1
```

1. **Session** — Choose the text model, style (Trance, Mantra or Identity), length and prompt. You can also load a Markdown brief. **Prompt library** saves versions locally, and **Writing options** lets you edit the full or compact system prompt.
2. **Script** — Generate and review the streamed text, load a file, or paste your own script to skip generation. **Restore** brings back the previous script after generation. **Check & fix** repairs garbled dashes, curly quotes and ellipses, normalizes tags and spells out numbers.
3. **Voice & export** — Select the speech model, preview voices and star a default for each model. Choose a background, optional reverb, timing and file name. Render to play or download the MP3. Enable FLAC for a second, lossless file.

Studio remembers performance and model choices in this browser. It starts with Qwen4 when both shards are installed and falls back to Gemma when they are missing. Model selection takes effect when you generate or render. The header shows the loaded model and GPU memory at stage changes. The first preview for a voice and settings can take a minute or more. Cached previews play without loading a model.

| Stage | Model | Choice in Studio |
| --- | --- | --- |
| Text | Gemma 4 31B Q4_K_M | Reuses the existing GGUF. |
| Text | [SC117 Qwen4 35B A3B UD-Q4_K_M](https://huggingface.co/SC117/Qwen4-35B-A3B-abliterated-UD-GGUF/tree/main/UD-Q4_K_M) | Default when installed. 4-bit text generation, two GGUF shards totaling 35.18 GB. |
| Speech | [Qwen3-TTS 1.7B CustomVoice](https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice) (default) | Nine speakers and per-line delivery instructions. |
| Speech | [Chatterbox Original](https://huggingface.co/ResembleAI/chatterbox) | English speech with a built-in voice or a local WAV reference. Expression and guidance apply throughout. |
| Speech | [Chatterbox Turbo](https://huggingface.co/ResembleAI/chatterbox-turbo) | English speech with a built-in voice or a local WAV longer than five seconds. |

### Review speech and replace a line

Studio checks the isolated spoken lines before adding background audio, reverb or mastering. For sentence-level editing put one sentence on each line. If you put two sentences together they share a take.

1. Choose **Audio + spoken words** for automatic checks, **Audio only** for a faster pass or **Off** to skip review. Studio remembers the choice in this browser.
2. After rendering, open **Review speech**. Filter to flagged lines or listen to any line. Select the timestamp to hear it in the current mix. Checks flag possible word changes, long silences, unusual timing, low volume and clipping. A flag is a listening suggestion. Speech recognition can mishear a good take.
3. Select **Regenerate** for one occurrence or **Regenerate flagged** to try all flagged selections. Retakes use the rendered script, voice, delivery and pacing, even if the editor changed afterward.
4. Listen and select the take you want for each line. **Export revised copy** creates a separate MP3 and optional FLAC using cached speech. All takes remain available in the current review. To go back, select **Original** and export another copy.

The review and selected takes last until you refresh, start a new review or restart Studio. Save a revised copy before leaving the page. A new render from a saved text script uses the default takes. Revisions check that the cached speech still matches what you reviewed.

Word checks use the local Whisper `base.en` model. If it is unavailable Studio continues with audio checks and displays a warning. To download it once, run `python render.py scripts/test_10lines.txt --check` with the main environment active and the GPU available. Studio caches voice previews and transcripts under `cache/reviews/`. You can remove this folder when Studio is closed. Retake WAVs share the raw speech cache.

### Add or repair models

On a working installation, run `.\setup_models.ps1` once for all three alternatives. To install just one, use the corresponding command below. Close and reopen Studio or refresh the page when setup finishes.

```powershell
.\setup_models.ps1 -Model qwen4
.\setup_models.ps1 -Model chatterbox
.\setup_models.ps1 -Model turbo
```

Setup needs internet access and about 42 GB of free space for all three sets of weights, plus space for Python packages and caches. It selects the two 4-bit GGUF shards and the English files for both Chatterbox models. The installer uses pinned revisions, checks SHA-256 for large files and can resume interrupted downloads when you rerun it.

Chatterbox uses `.venv-chatterbox` because its Transformers version conflicts with Qwen3-TTS. The installer overrides Chatterbox's PyTorch 2.6 pins with CUDA 13 builds tested on the RTX 5060 Ti. Studio and the CLI select the interpreter automatically. Keep using the main environment for all entry points.

### Prerequisites for a new checkout

The binaries, weights and Python environments are excluded from Git. Use Windows x64, Python 3.12, [uv](https://docs.astral.sh/uv/), a CUDA 13 capable NVIDIA driver and the following local files.

- Put the CUDA build of [llama.cpp](https://github.com/ggml-org/llama.cpp/releases) and its DLLs in `bin/llama/`. Studio runs `bin/llama/llama-server.exe`. Use a build supporting Qwen4, such as the tested b13146.
- Put `ffmpeg.exe` and `ffprobe.exe` in `bin/`. A build with `librubberband` supports high-quality tempo changes. The fallback uses FFmpeg's `atempo`.
- For Gemma, put the existing checkpoint at `models/gemma-4-31B-it-abliterated-Q4_K_M.gguf`. Qwen4 can run independently. Qwen3-TTS and the optional Whisper check use `downloads/hf_cache/` and may download weights on first use.

Create the main environment on a fresh checkout only, then install the alternatives.

```powershell
$env:UV_CACHE_DIR = "$PWD\downloads\uv_cache"
uv venv .venv --python 3.12
uv pip install --python .\.venv\Scripts\python.exe --torch-backend cu130 torch==2.14.1+cu130 torchaudio==2.11.0+cu130 qwen-tts==0.1.1 huggingface-hub==0.36.2 fastapi uvicorn python-multipart soundfile num2words requests faster-whisper httpx
.\setup_models.ps1
```

## Voices and scripts

Qwen3-TTS starts with `serena`. Other IDs are `vivian`, `sohee`, `ono_anna`, `aiden`, `dylan`, `eric`, `ryan` and `uncle_fu`. Studio saves starred voices in `studio_settings.json`. The CLI uses the original defaults unless you pass `--voice`.

Both Chatterbox models start with `builtin` (Original). Use **+ Add WAV** with a clean recording you have permission to use. Choose one speaker, 3–30 seconds, mono or stereo, 8–96 kHz and up to 12 MiB. The WAV stays in `voices/` on this computer. Remove the WAV and refresh Studio to remove that voice from the list. Previously generated audio and previews remain in the cache. Turbo accepts only recordings longer than five seconds and up to 30 seconds. On the original Chatterbox model, use **Expression** for more or less emphasis and **Guidance** to adjust the delivery. Start at 0.5 for each and preview the result.

Write one spoken phrase per line, ideally 4–15 words and at most 25. Leave a blank line for a paragraph pause. All engines handle comments, pauses (0.5–10 seconds) and speed changes (0.6–1.0, pitch preserved). Qwen3-TTS applies style and speaker changes until the next corresponding tag. Chatterbox ignores those two tags and uses your selected voice throughout.

```text
# Opening
[style: Speak softly and slowly.]
[speed 0.9]
Let your shoulders settle as you breathe.
[pause 2]
[voice serena]
Notice the quiet around you.
```

## Command line

Activate the main environment and run a complete session. You can mix either text model with either speech model.

```powershell
.\.venv\Scripts\Activate.ps1
python run_session.py briefs/evening_calm.md --llm qwen4 --tts chatterbox --voice builtin --flac
python run_session.py briefs/daily_mantras.md --style mantra --voice serena --reverb
```

To render an existing script, skip generation. Get an imported voice's ID with `--list-voices`.

```powershell
python render.py --tts chatterbox --list-voices
python render.py scripts/evening_calm.txt --tts turbo --profile speed
python run_session.py scripts/evening_calm.txt --only render --tts chatterbox --exaggeration 0.4 --cfg-weight 0.35
python render.py scripts/evening_calm.txt --tts qwen3 --voice ryan --bed binaural --beat 6 --reverb
```

For manual generation, start `.\start_llm.ps1 -Model qwen4` or `.\start_llm.ps1 -Model gemma4` in a separate terminal. In the activated environment run

```powershell
python generate.py briefs/evening_calm.md --section induction --compact
python lint.py scripts/evening_calm.txt
```

Stop the manual server with Ctrl+C before using speech. Studio can reuse a matching external server for generation and only stops servers it started. Direct `render.py` calls leave GPU management to you.

Use `python render.py --help` for mix options including `--line-gap`, `--para-gap`, `--bed-db` and `--flac`. Use `--keep-chunks` for per-line WAVs and `--check` to flag potential mismatches with faster-whisper.

## GPU and cache behavior

Choose **Performance** in the header or pass `--profile balanced`, `--profile speed` or `--profile background` to `run_session.py` or `render.py`. Changes take effect on the next job. Studio restarts its text server when the profile changes. A manually started server keeps its own settings.

| Profile | Text generation | Speech and export |
| --- | --- | --- |
| Balanced (default) | Adapts to free VRAM and saved tuning. | Up to 12 Qwen lines per batch and four audio workers. Releases unused GPU buffers after synthesis. |
| Speed | Picks the fastest measured placement within the saved memory allowance. | Up to 15 Qwen lines when memory permits, with six audio workers. Keeps reusable GPU buffers between jobs in Studio. |
| Background | Lowers CPU priority, limits threads and reserves more VRAM with automatic placement. | Up to four Qwen lines, one audio worker and immediate speech unload after synthesis and export. |

The default targets an RTX 5060 Ti with 16 GB of VRAM and 128 GB of system RAM.

- Text runs in one 16,384-token slot with Flash Attention and an 8-bit KV cache. Gemma adapts GPU layers to available memory. Qwen4 keeps its 11.5 GB per-layer embedding table in system RAM and splits experts between RAM and VRAM based on free memory. Close other GPU-heavy apps before starting a model.
- An uncached preview or render releases the managed text server. Balanced and Speed move the speech model into system RAM during text generation. A small CUDA context stays active, which is taken into account when allocating VRAM. Background closes the speech worker instead. Changing speech engines also closes the previous worker. Fully cached remixes leave loaded models alone. **Unload model** releases both Studio models when idle. Logs are in `downloads/logs/`.
- To override the defaults use `--ctx` and `--ngl` with `run_session.py`, or `-Ctx` and `-Ngl` with `start_llm.ps1`. A fixed GPU layer count disables automatic placement. Increasing context uses more memory.
- Qwen3-TTS uses BF16. After loading the model, the renderer checks free VRAM and reusable PyTorch memory to size batches. Longer lines or competing GPU workloads reduce the batch size. Without a physical VRAM reading, Speed uses Balanced limits. If CUDA runs out of memory the renderer clears graph buffers and retries smaller batches. Changing batch size can change sampled speech. Use `render.py --batch-size 1` for individual lines. Chatterbox reuses the active speaker reference until the voice changes.
- Qwen3-TTS, Chatterbox Original and Turbo reuse CUDA Graphs for repeated decoder steps. The first run for a batch shape captures the graph and checks its first output against native inference. Qwen also verifies its residual predictor with the same random state. Longer sequences continue with native decoding when the graph buffer fills. Moving speech to RAM clears the graphs.
- The decoder optimization targets Qwen-TTS 0.1.1 with Transformers 4.57.3 and Chatterbox 0.1.7 with Transformers 5.2.0. Other versions keep native decoding. A capture error or verification mismatch disables that decoder graph for the worker. To compare against the previous decoder, set `$env:HYPNO_DISABLE_DECODER_GRAPHS = "1"` before launching Studio. Set it to `"0"` and restart to re-enable. Use fresh text for speed comparisons because cached clips skip synthesis.
- Unchanged speech is reused from `cache/` across renders. Identical repeated phrases with the same delivery are synthesized once. Changing pauses, speed or the mix can reuse the original audio. Changing the engine, speaker, reference audio or applicable delivery settings creates new cache entries. CPU processing starts as soon as each batch finishes. Slowed clips are also stored in `cache/processed/`. These files accumulate across projects. You can clear this folder while Studio is idle to reclaim disk space without losing raw speech.

### Reuse and tune models

By default Studio keeps a speech worker for five minutes after synthesis or moving speech into RAM. It shares the worker between previews and renders. Use `.\start_app.ps1 -TtsIdleSeconds 60` for one minute or `-TtsIdleSeconds 0` to release GPU memory after every job. Standalone CLI processes always exit after the job. Unload Studio's model before starting a separate GPU application.

Balanced mode processes up to four distinct clips concurrently and reuses duplicate clips at the same speed. Use `python render.py scripts/evening_calm.txt --cache-only` for a remix that must never load a model. This stops if a line is missing from the cache.

With Studio idle and its model unloaded, you can recalibrate text generation using the activated main environment.

```powershell
python tune.py --llm qwen4
python tune.py --apply
```

The first command reports results for Qwen4. The second runs both models and saves their selections to `downloads/tuning/`. Allow several minutes. Each placement gets a warmup and two timed decoding runs. By default, the tuner rejects samples with less than 1,280 MiB of free GPU memory and favors extra headroom when speeds differ by less than 3%. It uses a fixed synthetic prompt and only stops its own benchmark server. The first launch after calibration uses the saved adjustment together with current memory availability. Profiles require the same GPU name, memory capacity and context size. Remove the corresponding local JSON file to restore automatic placement without the adjustment.

To change the memory allowance without repeating the benchmark, use the saved results. For example, `python tune.py --llm gemma4 --min-free-mib 1024 --reuse --apply` allows 1 GiB of measured headroom. Rerun the benchmark without `--reuse` if you change hardware or your usual desktop workload. Desktop GPU use can fluctuate after the model loads. The minimum applies to benchmark samples only.

Studio stores briefs in `briefs/`, prompt versions in `saved_prompts/`, scripts in `scripts/` and finished audio in `output/` by default. Built-in prompt templates live in `prompts/`. Keep a separate copy of personal files when moving the project.

Run the automated checks with `.\.venv\Scripts\python.exe -m unittest discover -s tests`. The tests use temporary files and simulated model calls.
