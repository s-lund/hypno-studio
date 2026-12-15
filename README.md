# Hypno Pipeline

Write a script, edit it and produce an MP3 or FLAC on your PC. Hypno Studio runs on [127.0.0.1:7860](http://127.0.0.1:7860). Speech and text inference stay local.

## Start Studio

From PowerShell in this project folder, launch the configured installation with

```powershell
.\start_app.ps1
```

1. **Session** — Choose the text model, style (Trance, Mantra, Identity or [Rescripting](#rescripting)), timing and session prompt. Each style has its own system prompt under **System prompt & writing options**. Use **Templates & saved prompts** and **+ New** / **Save** / **Delete** / **Reset default** to manage local templates (`briefs/*.md`) and versioned prompts (`saved_prompts/*.json`). Editing a built-in example writes a gitignored local override in `briefs/` without modifying `examples/`. A `Session style:` header selects the matching style and system prompt.
2. **Script** — Generate and review the streamed text, load a file, or paste your own script to skip generation. **Restore** brings back the previous script after generation. **Check & fix** repairs garbled dashes, curly quotes and ellipses, normalizes tags and spells out numbers. **Preview selection** plays a passage with the current voice and mix.
3. **Voice & export** — Select the speech model, preview voices and star a default for each model. Layer optional pink noise, binaural beats, rhythmic pulse, reverb or echo, preview sound options live while adjusting parameters, choose timing and file name, and render to play or download the MP3. Enable FLAC for a second, lossless file.

Studio remembers performance and model choices in this browser. It starts with Qwen4 when both shards are installed and falls back to Gemma when they are missing. Model selection takes effect when you generate or render. The header shows the loaded model and GPU memory at stage changes. The first preview for a voice and settings can take a minute or more. Cached previews play without loading a model.

| Stage | Model | Choice in Studio |
| --- | --- | --- |
| Text | Gemma 4 31B Q4_K_M | Reuses the existing GGUF. |
| Text | [SC117 Qwen4 35B A3B UD-Q4_K_M](https://huggingface.co/SC117/Qwen4-35B-A3B-abliterated-UD-GGUF/tree/main/UD-Q4_K_M) | Default when installed. 4-bit text generation, two GGUF shards totaling 35.18 GB. |
| Speech | [Qwen3-TTS 1.7B CustomVoice](https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice) (default) | Nine speakers and per-line delivery instructions. |
| Speech | [Chatterbox Original](https://huggingface.co/ResembleAI/chatterbox) | English speech with a built-in voice or a local WAV reference. Expression and guidance apply throughout. |
| Speech | [Chatterbox Turbo](https://huggingface.co/ResembleAI/chatterbox-turbo) | English speech with a built-in voice or a local WAV longer than five seconds. |

### Create a session in parts

Under **Session parts**, choose any one, two or all three parts for any style. All three are selected by default. Studio writes one script per generation, always in the order **Induction → Main → Awakener**. Induction settles attention. Main contains the suggestions, mantra cycles, Identity “you are” statements or imagined response. Awakener brings the listener back to full alertness.

For example, you can generate three pieces separately for editing later.

| Style | Selected parts | Suggested MP3 name |
| --- | --- | --- |
| Trance | Induction + Main | `session_classic_induction-main.mp3` |
| Mantra | Main | `session_mantra_main.mp3` |
| Identity | Main + Awakener | `session_identity_main-awakener.mp3` |

A loaded brief or saved prompt supplies the name in place of `session`. The script and audio share the suggested name. Changing the settings for the next piece leaves the current script's name in place until you generate again. You can type a custom name at any time. The prompt library remembers the selection. Older prompts saved with “Skip intro and outro” open with only Main selected.

Freeform length applies to the selected piece. Markdown briefs hold session-specific topic, imagery, and section goals (keeping voice persona and TTS tag mechanics in the system prompt). Add `Session style: classic`, `Session style: mantra`, or `Session style: identity` under the `#` title so Studio and the CLI automatically select the matching style and system prompt; the header line is stripped before sending notes to the model. Briefs keep the word targets of the included sections, scaled by the length preset. Start each `###` heading with `induction`, `main` or `awakener` to identify its part. Opening, framing and priming count as Induction. Closing, emergence and wake-up count as Awakener. Other headings, including deepener and reinforcement, count as Main. Each selected part needs a matching section in the brief.

### Rescripting

Choose **Rescripting** or open [meeting_pause.md](examples/meeting_pause.md) from **Templates & saved prompts**. This exercise explores a possible response to an everyday experience. Keep imagined alternatives separate from what happened. Avoid attempts to recover memories. Seek a qualified clinician for trauma work or flashbacks.

1. Enter a short label for an event, a feeling or both. The preview shows the words the listener will hear. A private label such as “that moment” works. Saved prompts, script sidecars, speech caches, audio and reviews can retain your words locally.
2. Optionally describe what would have helped. Write one or two actions in the first person, including any exact words in double quotes. **Develop response** can propose actions from a need. Check the draft before accepting.
3. Choose **Brisk**, **Balanced** or **Spacious**, or set **Recall** and **Settling** independently from 1 to 10 seconds. These are listening preferences. **Generate script** creates one pass with fixed orientation, an optional invitation, a reminder of the present, your imagined actions and a return to the room. Main alone keeps a brief opening and return.
4. Change the sliders and click **Apply pauses to script** to retime existing lines. **Restore** undoes the change. Use **Preview selection** to listen. Keep the section headings so **Check & fix** can restore the five timing points for a two-action response. Changing the pauses can reuse cached speech.
5. After rendering, **More time** pauses playback, **Continue** resumes, **Imagine** jumps to the alternative and **Return to room** jumps to the ending. These controls use the recorded line positions in Studio. MP3 and FLAC exports play with fixed timing.

Generation gives the text model only the imagined actions as session content. Studio checks the response against your words and uses the original wording with a warning if the model adds or drops details. **Revise script** and **Review writing** focus on the imagined response. Check the script before rendering. The form uses the labeled fields in the example, one per line, in place of the ordinary section planner and length presets.

For the CLI, use `python run_session.py examples/meeting_pause.md` or `python generate.py examples/meeting_pause.md --parts main` with a running text server. The header selects `--style rescripting`.

### Develop a prompt and revise a script

1. Type a few notes in **Prompt** and click **Develop prompt** to draft immediately, or **Start with directions** to add guidance first. For plain text, **Balanced** aims for about ten short sentences (8–12), **Light** for 4–6, **Creative** for 15–20 and **Unlimited** removes the sentence and output-token limits (bounded only by the model’s context window). Studio remembers this choice separately from audio length. **Markdown brief** can turn notes into sections. **Auto-detect** keeps an existing brief structured. Sentence targets only apply to plain text.
2. Compare the draft with your notes. Edit it, **Try again** from the same source, or choose **Use prompt**. You can develop it again, restore the previous prompt, save a version in the prompt library or **Generate script**.
3. Click **Revise script** in the editor or **Revise script from this mix** under the audio player, including after opening a saved review. Choose a starting point and describe your changes. For example, “Keep the opening and replace the countdown with a quiet ending.”

| Start from | What the local model receives |
| --- | --- |
| Current script / Rendered script | The editor text or the script used for that mix. Studio asks the model to preserve unaffected passages, tags and length unless directed otherwise. |
| Original prompt | The prompt captured when the script was generated, even if the prompt editor has changed. Studio writes a fresh script using the current session length. |
| Current prompt | The prompt in the Session panel. You can load a saved prompt here for an older file. |

Both script paths use the current writing options and style. **Use script** puts the draft in the editor. **Restore** brings back the previous editor text. Cancelling or discarding a draft leaves both editors alone. No writing action starts a render or changes existing audio or reviews.

Studio keeps the original prompt text and format with new generated scripts, including after script edits and revisions. **Save script** and audio exports write a matching `scripts/<name>.prompt.json` when a prompt is known. Saved reviews also keep this information. These copies stay local and independent of the prompt library. Older files and pasted scripts without a recorded prompt can still be revised directly.

### Review the writing

Set **Session style** and **Session parts** to match the script, including when you paste or load one. Click **Review writing** under the editor. The selected local text model reads the whole script in a separate pass. It checks for accidental repetition, abrupt transitions, conflicting instructions, shifts in imagery or perspective, awkward spoken phrasing, uneven pacing and an ending that conflicts with the session. For example, it looks for a return to alertness only when **Awakener** is selected. It treats deliberate mantra repetition as part of the style.

The review shows up to eight suggestions, each with a reason and a proposed replacement for one spoken line. **Show context** reveals nearby lines and tags.

- **Accept** updates just that occurrence in the editor. Headings, blank lines, delivery tags and other occurrences stay in place.
- **Reject** dismisses the suggestion. **Undo** reverses either decision.
- **Regenerate** asks for a different replacement for that finding using the current script. Other decisions stay in place.

Close and reopen **Review writing** to continue in the same tab. **Review again** runs a fresh pass on the edited text. **Restore** in the editor returns to the script from before the accepted edits. Use **Save script** to keep your changes. Reloading the page clears the review. Reviewing never starts a render or modifies an existing audio review.

### My preferences

Select text in a prompt, draft or script and choose **Avoid this**, **Prefer this** or **Include this**. Edit the selection into a short rule and save it. In a draft, **Save & try again** reruns the original source with the new rule. Discarding the draft leaves the rule in place. Studio only remembers preferences you explicitly save.

- **Never** covers an idea by default. Choose **Exact wording** to flag a specific word or phrase in the editor. Click a warning to select the first match. Matching ignores case and extra whitespace. The model handles meaning and paraphrases, so review the result.
- **Include** asks for something when relevant. **Prefer** gives a softer suggestion. Exclusions take priority, followed by session directions, inclusions and preferences.
- Open **My preferences** to add, edit, disable or delete rules. **Pause here** suspends one global rule in this tab. Pauses and **This tab only** rules last across drafts until you refresh or close the tab.

Global rules apply to local Studio prompt development, script generation (including outlines and individual sections), writing review and revision. The CLI and audio renderer do not read them. On Windows, Studio stores the profile as plain text in `%LOCALAPPDATA%\HypnoStudio\writing_preferences.json`, outside the project. Anyone with access to that account or local Studio instance may be able to read it. Use the default loopback address. The system prompt editor saves local overrides in `prompts/`.

Studio sends active rules to the local model separately from your notes and omits the rule list from saved prompts, script metadata and reviews. Generated text can still reflect or repeat a rule. Check the content before sharing it.

### Session Builder

1. In **Script studio**, generate or load one section. Click **Save section** in the script toolbar to render the full editor text with its voice, speed and pacing. Studio uses the speech cache for unchanged lines. To keep specific takes instead, open **Review speech**, choose the takes and click **Save section** there. You can use those selections before exporting a revised mix.
2. Name the recording, choose **Induction**, **Main** or **Awakener**, and decide whether to add it to the current arrangement. Each save creates a new recording with no background, effects or mastering. The library keeps it even if the speech cache is cleared or the review changes.
3. Open **Session Builder** in the header. Search the library by name or voice, audition a recording and click **+ Add**. Drag the dotted handle or use the arrows to reorder. Use the row’s dropdown to replace the recording. Removing a row leaves the library intact.
4. Set **Plays** to the number of times to play the recording. Set **Between repeats** and **Pause after** in seconds. These pauses add to any silence written into the script. The last row has no outgoing pause. The total includes the session lead-in, tail and effects.
5. Choose a continuous background and optional effects. **Preview transitions** plays up to five seconds on either side of each join, with a second separating examples. A repeated section contributes one repeat example. Previewing and exporting use the library recordings without loading a speech model.
6. **Save project** stores the arrangement, mix and output folder. **Save a copy** keeps an alternative version. **Export MP3** uses the project name and optionally saves a FLAC alongside it. Existing files get a numbered successor. Saving and exporting are separate actions.

Back up the entire `saved_sessions/` folder. Projects reference the recordings and script snapshots in `saved_sessions/sections/`. Each minute of dry speech takes about 5.8 MB at 24 kHz. Reusing the same recording across projects adds no extra audio files. Studio mixes in memory and limits a single arrangement to 200 rows and two hours of speech and pauses.

### Preview a passage

Highlight part of the script and click **Preview selection**. Studio plays the complete lines you touched. With no selection, it plays the line at the cursor. Include at least one spoken line. Tags above the selection still set delivery, and the preview includes pauses within the selection, timing, background and vocal effects. Studio applies **Check and fix before rendering** to the preview when enabled, leaving editor text unchanged.

The preview player sits beneath the script. Only the latest preview mix stays in server memory. Changing the mix and previewing again reuses cached speech, as does a full render with the same lines and delivery. A short passage gets its own fades and loudness normalization, so the level may differ slightly from the full mix. Previewing leaves exports and speech reviews alone.

### Add binaural beats, pulse and vocal echo

In **Voice & export** (and **Session Builder**), you can layer **Pink noise**, **Binaural beats** and **Pulse** independently or together:

- **Binaural beats** (headphones recommended) — Choose a **Delta**, **Theta**, **Alpha** or **Beta** preset, or adjust **Beat frequency** (0.5–40 Hz), **Carrier pitch** (80–500 Hz) and **Volume** (-45 to -6 dB).
- **Pulse** (works on speakers or headphones) — Choose a **Slow**, **Delta**, **Theta** or **Alpha** preset and a **Soft**, **Isochronic** or **Thump** envelope shape, or adjust **Pulse rate** (0.5–40 Hz), **Tone pitch** (60–500 Hz), **Depth** (20–100%) and **Volume** (-45 to -6 dB).
- **Instant preview** — Click **Preview binaural**, **Preview pulse**, **Preview pink noise** or **Preview combined mix** to hear the active sound options immediately without loading a speech model. Adjust any slider or preset while listening to hear changes live.

**Vocal echo** starts off each time you open Studio. In **Voice & export**, check it to reveal **Long repeats** (1 second apart) and **Short echo** (40 ms apart). Adjust the delay, first repeat level and number of repeats. Each subsequent repeat is about 6 dB quieter. The displayed extra time lets the final repeat finish.

Use **Preview selection** to compare a script passage with your voice and all active layers. Echo and **Light vocal reverb** affect only the voice in the mix; background noise, binaural beats and pulse run continuously under the voice. Voice samples and individual speech review takes stay dry. Saved reviews retain the original mix settings for revised exports.

### Save a new version

Studio shows the next export name under **File name** and checks the script, MP3 and FLAC names again before rendering. If any exists, it uses the next free name for the entire set, such as `session-2.txt`, `session-2.mp3` and optional `session-2.flac`. It stages the files until encoding finishes. Cancelling during rendering or an encoding error leaves earlier versions intact. **Save script** also adds a number if a script name is taken. These naming rules apply to Studio. Choose a new output name yourself when using the CLI.

### Review speech and replace a line

Studio checks the isolated spoken lines before adding background audio, vocal effects or mastering. For sentence-level editing put one sentence on each line. If you put two sentences together they share a take.

1. Choose **Audio + spoken words** for automatic checks, **Audio only** for a faster pass or **Off** to skip review. Studio remembers the choice in this browser.
2. After rendering, open **Review speech**. Filter to flagged lines or listen to any line. Select the timestamp to hear it in the current mix. Checks flag possible word changes, long silences, unusual timing, low volume and clipping. A flag is a listening suggestion. Speech recognition can mishear a good take.
3. Select **Regenerate** for one occurrence or **Regenerate flagged** to try all flagged selections. Retakes use the rendered script, voice, delivery and pacing, even if the editor changed afterward.
4. Listen and select the take you want for each line. **Export revised copy** creates a separate MP3 and optional FLAC using cached speech. All takes remain available in the current review. To go back, select **Original** and export another copy.

Studio automatically saves each review, including retakes and your selections. After a refresh or restart, choose a saved mix under **Audio review** and click **Open review**. The latest export, line timestamps, flags and selections return. **Rendered script and settings** shows the snapshot used for retakes without replacing your editor text. A new render from a text script uses the default takes.

Reviews live in `saved_reviews/` and reference the speech cache. Studio checks the audio when you reopen a review and before export. If a clip is missing or changed, choose another take or regenerate that line and select the new take. A missing mix can be exported again from intact clips without speech synthesis.

Word checks use the local Whisper `base.en` model. If it is unavailable Studio continues with audio checks and displays a warning. To download it once, run `python render.py examples/voice_check.txt --check` with the main environment active and the GPU available. Keep `cache/reviews/` (line previews and transcripts) and the raw WAVs in `cache/` (originals and retakes) for reviews you want to resume.

### Update a session after editing

1. Keep the current review open or choose **Open review**. Use **Edit script** in the review to load its text, or continue with a draft already in the editor. **Restore** brings back the previous draft.
2. Edit the script by hand or use **Revise script**. Under **Voice & export**, Studio compares spoken lines after any enabled auto-fixes. It shows unchanged, modified, added and removed lines, plus the number of new recordings needed after checking the speech cache.
3. Choose **Update session** to mix the saved selections into a new version. Studio keeps the review’s voice, mix, checks, export folder and file formats. It opens the new review and leaves the previous review and files available. **Create MP3 with default takes** starts a fresh render using the controls in the editor.

Unchanged lines keep their alternatives and selected takes, including selections you haven't exported yet. Pauses and speed changes reuse the recordings. A change to a Qwen voice or style affects each line that inherits it. Studio uses surrounding lines to match repeated phrases, so check the selections if you add or remove identical repetitions.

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
python run_session.py examples/morning_pause.md --llm qwen4 --tts chatterbox --voice builtin --flac
python run_session.py examples/daily_focus.md --style mantra --voice serena --reverb
```

To render an existing script, skip generation. Get an imported voice's ID with `--list-voices`.

```powershell
python render.py --tts chatterbox --list-voices
python render.py examples/voice_check.txt --tts turbo --profile speed
python run_session.py examples/voice_check.txt --only render --tts chatterbox --exaggeration 0.4 --cfg-weight 0.35
python render.py examples/voice_check.txt --tts qwen3 --voice ryan --bed binaural --beat 6 --reverb
```

Both `render.py` and `run_session.py` also accept `--binaural` (`--binaural-beat-hz`, `--binaural-carrier-hz`, `--binaural-db`), `--pulse` (`--pulse-rate-hz`, `--pulse-carrier-hz`, `--pulse-depth`, `--pulse-shape`, `--pulse-db`) and `--echo` (`--echo-delay-ms`, `--echo-db`, `--echo-repeats`). Use `--echo` alone for long repeats or `--echo --echo-delay-ms 40 --echo-db -23 --echo-repeats 3` for the short preset.

Both `generate.py` and `run_session.py` accept `--parts` followed by one or more part names. With this option the default filename includes the style and selected parts. Without it, the CLI keeps the original brief filename stem. The older `generate.py --no-intro-outro` option selects Main only.

For manual generation, start `.\start_llm.ps1 -Model qwen4` or `.\start_llm.ps1 -Model gemma4` in a separate terminal. In the activated environment run

```powershell
python generate.py examples/morning_pause.md --parts induction main --compact
python lint.py scripts/morning_pause_classic_induction-main.txt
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

Balanced mode processes up to four distinct clips concurrently and reuses duplicate clips at the same speed. Use `python render.py examples/voice_check.txt --cache-only` for a remix that must never load a model. This stops if a line is missing from the cache.

With Studio idle and its model unloaded, you can recalibrate text generation using the activated main environment.

```powershell
python tune.py --llm qwen4
python tune.py --apply
```

The first command reports results for Qwen4. The second runs both models and saves their selections to `downloads/tuning/`. Allow several minutes. Each placement gets a warmup and two timed decoding runs. By default, the tuner rejects samples with less than 1,280 MiB of free GPU memory and favors extra headroom when speeds differ by less than 3%. It uses a fixed synthetic prompt and only stops its own benchmark server. The first launch after calibration uses the saved adjustment together with current memory availability. Profiles require the same GPU name, memory capacity and context size. Remove the corresponding local JSON file to restore automatic placement without the adjustment.

To change the memory allowance without repeating the benchmark, use the saved results. For example, `python tune.py --llm gemma4 --min-free-mib 1024 --reuse --apply` allows 1 GiB of measured headroom. Rerun the benchmark without `--reuse` if you change hardware or your usual desktop workload. Desktop GPU use can fluctuate after the model loads. The minimum applies to benchmark samples only.

## Keeping personal content out of Git

Studio and the CLI load local system prompts from `prompts/` before using the neutral templates in `defaults/`. **Save to file** writes only to `prompts/`. Move a local override outside the project to restore its default. Studio also lists the sample briefs and script in `examples/`. Local files with matching names take priority.

Keep personal briefs in `briefs/`, scripts in `scripts/`, saved prompts in `saved_prompts/`, reviews in `saved_reviews/`, builder recordings and projects in `saved_sessions/`, reference recordings in `voices/` and renders in `output/`. Git ignores those directories, the cache, settings, and common text, JSON and audio exports. Keep custom CLI output inside these folders or outside the checkout. The shipped defaults, examples, documentation, tests and source code are tracked. Never paste personal material into them or commit messages.

After cloning, enable the extra checks with `git config --local core.hooksPath .githooks` once the Python environment is ready. This replaces any existing hooks path for this checkout. Run `git hook run pre-commit` to check the index. The hooks reject ignored paths in the index and in outgoing commits, even if a later commit removes them. New branches and tags are checked back to the root, so a branch with older private files in its history can be blocked.

These are local path checks. They can be bypassed and cannot recognize personal text pasted into source files. Ignoring files does not remove older copies from history. Keep a separate private backup before switching to an older branch, cleaning ignored files, or moving the project.

Run the automated checks with `.\.venv\Scripts\python.exe -m unittest discover -s tests`. The tests use temporary files and simulated model calls. Run `node --test tests/test_preferences.cjs tests/test_script_review.cjs tests/test_templates.cjs tests/test_audio_layers.cjs` to check exact wording matches, script edits, templates and sound layer helpers.
