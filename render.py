#!/usr/bin/env python3
"""Render a tagged hypnosis script into finished audio using Qwen3-TTS + FFmpeg."""

from __future__ import annotations

import argparse
import difflib
import gc
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent
HF_CACHE_DIR = PROJECT_ROOT / "downloads" / "hf_cache"
HF_CACHE_DIR.mkdir(parents=True, exist_ok=True)
os.environ.setdefault("HF_HOME", str(HF_CACHE_DIR))
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

import numpy as np
import soundfile as sf

DEFAULT_MODEL_ID = "Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice"
DEFAULT_STYLE = "Speak softly and slowly, calm and soothing."
DEFAULT_VOICE = "serena"
DEFAULT_SPEED = 1.0

CACHE_DIR = PROJECT_ROOT / "cache"
OUTPUT_DIR = PROJECT_ROOT / "output"
BIN_DIR = PROJECT_ROOT / "bin"

STYLE_RE = re.compile(r"^\[\s*style\s*:\s*(.+?)\s*\]$", re.IGNORECASE)
PAUSE_RE = re.compile(r"^\[\s*pause\s+(\d+(?:\.\d+)?)\s*\]$", re.IGNORECASE)
SPEED_RE = re.compile(r"^\[\s*speed\s+(\d+(?:\.\d+)?)\s*\]$", re.IGNORECASE)
VOICE_RE = re.compile(r"^\[\s*voice\s+([A-Za-z0-9_]+)\s*\]$", re.IGNORECASE)


@dataclass
class StyleEvent:
    instruction: str


@dataclass
class SpeedEvent:
    factor: float


@dataclass
class VoiceEvent:
    speaker: str


@dataclass
class PauseEvent:
    seconds: float


@dataclass
class ParagraphPauseEvent:
    pass


@dataclass
class SayEvent:
    text: str
    line_no: int
    style: str
    speed: float
    voice: str


Event = StyleEvent | SpeedEvent | VoiceEvent | PauseEvent | ParagraphPauseEvent | SayEvent


def find_ffmpeg() -> str:
    local = BIN_DIR / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
    if local.exists():
        return str(local)
    found = shutil.which("ffmpeg")
    if found:
        return found
    raise FileNotFoundError(
        f"ffmpeg not found in {BIN_DIR} or PATH. Place ffmpeg.exe in {BIN_DIR} or install it."
    )


def find_rubberband_cli() -> str | None:
    local = BIN_DIR / ("rubberband.exe" if os.name == "nt" else "rubberband")
    if local.exists():
        return str(local)
    return shutil.which("rubberband")


def ffmpeg_has_rubberband(ffmpeg_bin: str) -> bool:
    try:
        proc = subprocess.run(
            [ffmpeg_bin, "-hide_banner", "-filters"],
            capture_output=True,
            text=True,
            check=False,
        )
        return bool(re.search(r"\brubberband\b", proc.stdout))
    except OSError:
        return False


def parse_script(path: Path, default_voice: str) -> list[Event]:
    events: list[Event] = []
    current_style = DEFAULT_STYLE
    current_speed = DEFAULT_SPEED
    current_voice = default_voice.lower()

    for line_no, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        stripped = raw.strip()
        if not stripped:
            events.append(ParagraphPauseEvent())
            continue
        if stripped.startswith("#"):
            continue

        m = STYLE_RE.match(stripped)
        if m:
            current_style = m.group(1).strip()
            events.append(StyleEvent(current_style))
            continue

        m = PAUSE_RE.match(stripped)
        if m:
            secs = min(max(float(m.group(1)), 0.5), 10.0)
            events.append(PauseEvent(secs))
            continue

        m = SPEED_RE.match(stripped)
        if m:
            spd = min(max(float(m.group(1)), 0.6), 1.0)
            current_speed = spd
            events.append(SpeedEvent(spd))
            continue

        m = VOICE_RE.match(stripped)
        if m:
            current_voice = m.group(1).strip().lower()
            events.append(VoiceEvent(current_voice))
            continue

        events.append(
            SayEvent(
                text=stripped,
                line_no=line_no,
                style=current_style,
                speed=current_speed,
                voice=current_voice,
            )
        )
    return events


def cache_key(text: str, style: str, speaker: str, model_id: str) -> str:
    payload = json.dumps(
        {"text": text, "style": style, "speaker": speaker, "model": model_id},
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def trim_silence(audio: np.ndarray, sr: int, pad_ms: float = 25.0) -> np.ndarray:
    if audio.size == 0:
        return audio
    peak = float(np.max(np.abs(audio)))
    if peak < 1e-6:
        return audio
    thresh = max(0.008, peak * 0.015)
    above = np.flatnonzero(np.abs(audio) > thresh)
    if above.size == 0:
        return audio
    pad = int(sr * pad_ms / 1000.0)
    start = max(0, int(above[0]) - pad)
    end = min(len(audio), int(above[-1]) + pad + 1)
    return audio[start:end].copy()


def apply_fades(audio: np.ndarray, sr: int, fade_ms: float = 12.0) -> np.ndarray:
    if audio.size == 0:
        return audio
    n = int(sr * fade_ms / 1000.0)
    n = min(n, audio.shape[0] // 2)
    if n <= 1:
        return audio
    out = audio.copy()
    ramp = 0.5 * (1.0 - np.cos(np.linspace(0.0, math.pi, n, dtype=np.float32)))
    if out.ndim == 1:
        out[:n] *= ramp
        out[-n:] *= ramp[::-1]
    else:
        out[:n, :] *= ramp[:, None]
        out[-n:, :] *= ramp[::-1, None]
    return out


def time_stretch(
    audio: np.ndarray,
    sr: int,
    speed: float,
    ffmpeg_bin: str,
    use_ffmpeg_rubberband: bool,
    rubberband_cli: str | None,
) -> tuple[np.ndarray, str]:
    """Pitch-preserving time-stretch. speed < 1.0 slows down (longer duration)."""
    if abs(speed - 1.0) < 1e-4:
        return audio, "none"

    # 1. Try pyrubberband if rubberband CLI is installed
    if rubberband_cli:
        try:
            import pyrubberband as pyrb  # type: ignore

            # Ensure rubberband directory is visible to pyrubberband subprocess
            rb_dir = str(Path(rubberband_cli).parent)
            env_path = os.environ.get("PATH", "")
            if rb_dir not in env_path:
                os.environ["PATH"] = rb_dir + os.pathsep + env_path
            stretched = pyrb.time_stretch(audio.astype(np.float64), sr, rate=speed)
            return stretched.astype(np.float32), "pyrubberband"
        except Exception as exc:
            print(f"  [WARN] pyrubberband failed ({exc}), falling back to ffmpeg.", file=sys.stderr)

    # 2. FFmpeg rubberband filter (preferred) or atempo fallback
    with tempfile.TemporaryDirectory(prefix="hypno_spd_") as tmpdir:
        in_wav = Path(tmpdir) / "in.wav"
        out_wav = Path(tmpdir) / "out.wav"
        sf.write(in_wav, audio, sr, subtype="FLOAT")

        if use_ffmpeg_rubberband:
            af = f"rubberband=tempo={speed:.5f}:pitch=1.0:transients=smooth:formant=preserved"
            method = "ffmpeg-rubberband"
        else:
            af = f"atempo={speed:.5f}"
            method = "ffmpeg-atempo"

        cmd = [
            ffmpeg_bin,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(in_wav),
            "-af",
            af,
            "-ar",
            str(sr),
            "-c:a",
            "pcm_f32le",
            str(out_wav),
        ]
        subprocess.run(cmd, check=True)
        stretched, out_sr = sf.read(out_wav, dtype="float32")
        if stretched.ndim > 1:
            stretched = stretched[:, 0]
        if out_sr != sr:
            raise RuntimeError(f"Unexpected sample rate after time-stretch: {out_sr} != {sr}")
        return stretched, method


def apply_reverb_ffmpeg(audio: np.ndarray, sr: int, ffmpeg_bin: str) -> np.ndarray:
    """Apply subtle, warm vocal reverb via ffmpeg aecho."""
    with tempfile.TemporaryDirectory(prefix="hypno_rev_") as tmpdir:
        in_wav = Path(tmpdir) / "in.wav"
        out_wav = Path(tmpdir) / "out.wav"
        # Pad 0.6s of silence so the reverb tail doesn't get cut off
        pad = np.zeros(int(sr * 0.6), dtype=np.float32)
        sf.write(in_wav, np.concatenate([audio, pad]), sr, subtype="FLOAT")
        cmd = [
            ffmpeg_bin,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(in_wav),
            "-af",
            "aecho=0.85:0.78:42|88:0.16|0.09",
            "-ar",
            str(sr),
            "-c:a",
            "pcm_f32le",
            str(out_wav),
        ]
        subprocess.run(cmd, check=True)
        wet, _ = sf.read(out_wav, dtype="float32")
        if wet.ndim > 1:
            wet = wet[:, 0]
        return wet


def generate_pink_noise(n_samples: int, rng: np.random.Generator) -> np.ndarray:
    """Generate smooth 1/f pink noise via FFT spectral shaping."""
    white = rng.standard_normal(n_samples)
    spec = np.fft.rfft(white)
    freqs = np.fft.rfftfreq(n_samples)
    # 1/sqrt(f) amplitude scaling -> 1/f power spectrum; gentle roll-off below 40 Hz equivalent
    scale = np.ones_like(freqs)
    scale[1:] = 1.0 / np.sqrt(freqs[1:])
    scale[0] = 0.0
    pink = np.fft.irfft(spec * scale, n=n_samples).astype(np.float32)
    rms = float(np.sqrt(np.mean(pink**2))) + 1e-12
    return pink / rms


def generate_bed(
    n_samples: int,
    sr: int,
    bed_type: str,
    beat_hz: float,
    carrier_hz: float = 180.0,
) -> np.ndarray:
    """Generate a stereo background bed normalized to unit RMS with fade-in/fade-out."""
    rng = np.random.default_rng(42)
    if bed_type == "pink":
        left = generate_pink_noise(n_samples, rng)
        right = generate_pink_noise(n_samples, rng)
        bed = np.stack([left, right], axis=1).astype(np.float32)
    elif bed_type == "binaural":
        t = np.arange(n_samples, dtype=np.float64) / float(sr)
        left = np.sin(2.0 * math.pi * carrier_hz * t)
        right = np.sin(2.0 * math.pi * (carrier_hz + beat_hz) * t)
        bed = np.stack([left, right], axis=1).astype(np.float32)
        rms = float(np.sqrt(np.mean(bed**2))) + 1e-12
        bed /= rms
    else:
        raise ValueError(f"Unknown bed type: {bed_type}")

    # Smooth fade-in (3s) and fade-out (4s), capped for short test clips
    dur_s = n_samples / float(sr)
    fi_n = int(sr * min(3.0, dur_s * 0.25))
    fo_n = int(sr * min(4.0, dur_s * 0.30))
    if fi_n > 1:
        ramp = 0.5 * (1.0 - np.cos(np.linspace(0.0, math.pi, fi_n, dtype=np.float32)))
        bed[:fi_n, :] *= ramp[:, None]
    if fo_n > 1:
        ramp = 0.5 * (1.0 - np.cos(np.linspace(0.0, math.pi, fo_n, dtype=np.float32)))
        bed[-fo_n:, :] *= ramp[::-1, None]

    return bed


def mix_with_bed(voice: np.ndarray, sr: int, bed_type: str, beat_hz: float, bed_db: float) -> np.ndarray:
    """Mix mono voice with stereo background bed at bed_db relative to active voice RMS."""
    active = voice[np.abs(voice) > 0.01]
    voice_rms = float(np.sqrt(np.mean(active**2))) if active.size > 0 else 0.05
    bed = generate_bed(len(voice), sr, bed_type=bed_type, beat_hz=beat_hz)
    bed_gain = voice_rms * (10.0 ** (bed_db / 20.0))

    voice_stereo = np.stack([voice, voice], axis=1).astype(np.float32)
    mixed = voice_stereo + bed * bed_gain
    peak = float(np.max(np.abs(mixed)))
    if peak > 0.98:
        mixed *= 0.98 / peak
    return mixed


def export_normalized(
    audio: np.ndarray,
    sr: int,
    mp3_path: Path,
    ffmpeg_bin: str,
    flac_path: Path | None = None,
) -> None:
    """Normalize loudness to ~-16 LUFS via ffmpeg loudnorm and export MP3 (+ optional FLAC)."""
    mp3_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="hypno_exp_") as tmpdir:
        raw_wav = Path(tmpdir) / "mix.wav"
        norm_wav = Path(tmpdir) / "norm.wav"
        sf.write(raw_wav, audio, sr, subtype="FLOAT")

        # Normalize to -16 LUFS
        subprocess.run(
            [
                ffmpeg_bin,
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(raw_wav),
                "-af",
                "loudnorm=I=-16:TP=-1.5:LRA=11",
                "-ar",
                str(sr),
                "-c:a",
                "pcm_f32le",
                str(norm_wav),
            ],
            check=True,
        )

        # Export MP3
        subprocess.run(
            [
                ffmpeg_bin,
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(norm_wav),
                "-c:a",
                "libmp3lame",
                "-b:a",
                "192k",
                str(mp3_path),
            ],
            check=True,
        )

        # Optional FLAC export
        if flac_path is not None:
            flac_path.parent.mkdir(parents=True, exist_ok=True)
            subprocess.run(
                [
                    ffmpeg_bin,
                    "-y",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-i",
                    str(norm_wav),
                    "-c:a",
                    "flac",
                    str(flac_path),
                ],
                check=True,
            )


def run_whisper_check(
    chunk_records: list[dict[str, Any]],
    chunk_wavs: list[tuple[np.ndarray, int]],
    whisper_model_name: str = "base.en",
    min_similarity: float = 0.72,
) -> list[dict[str, Any]]:
    """Transcribe chunks with faster-whisper and flag strong mismatches."""
    from faster_whisper import WhisperModel  # type: ignore

    print(f"Running --check transcription verification with faster-whisper ({whisper_model_name})...")
    device = "cpu"
    compute_type = "int8"
    try:
        import torch

        if torch.cuda.is_available():
            device = "cuda"
            compute_type = "float16"
    except Exception:
        pass

    import soxr  # type: ignore

    dl_root = str(HF_CACHE_DIR / "faster_whisper")
    try:
        model = WhisperModel(
            whisper_model_name,
            device=device,
            compute_type=compute_type,
            download_root=dl_root,
            local_files_only=True,
        )
    except Exception:
        model = WhisperModel(
            whisper_model_name,
            device=device,
            compute_type=compute_type,
            download_root=dl_root,
        )

    def norm_text(s: str) -> str:
        return re.sub(r"[^a-z0-9'\s]", "", s.lower()).strip()

    flagged: list[dict[str, Any]] = []
    for idx, (rec, (wav, sr)) in enumerate(zip(chunk_records, chunk_wavs), start=1):
        audio_16k = (
            soxr.resample(wav.astype(np.float32), sr, 16000).astype(np.float32)
            if sr != 16000
            else wav.astype(np.float32)
        )
        segments, _ = model.transcribe(audio_16k, language="en", beam_size=3)
        transcript = " ".join(seg.text.strip() for seg in segments).strip()

        expected_norm = norm_text(rec["text"])
        actual_norm = norm_text(transcript)
        ratio = difflib.SequenceMatcher(None, expected_norm, actual_norm).ratio()
        rec["transcript"] = transcript
        rec["similarity"] = round(ratio, 3)

        if ratio < min_similarity:
            flagged.append(rec)
            print(
                f"  [CHECK FLAG] Chunk {idx} (line {rec['line_no']}, sim={ratio:.2f}):\n"
                f"    Expected: {rec['text']}\n"
                f"    Heard:    {transcript}"
            )

    print(f"Transcription check complete: {len(flagged)}/{len(chunk_records)} chunk(s) flagged.")
    return flagged


def render_script(
    script_path: Path,
    output_mp3: Path,
    model_id: str = DEFAULT_MODEL_ID,
    default_voice: str = DEFAULT_VOICE,
    line_gap: float = 0.6,
    para_gap: float = 1.2,
    bed: str = "none",
    beat_hz: float = 6.0,
    bed_db: float = -24.0,
    reverb: bool = False,
    export_flac: bool = False,
    keep_chunks: bool = False,
    run_check: bool = False,
    whisper_model: str = "base.en",
) -> dict[str, Any]:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    ffmpeg_bin = find_ffmpeg()
    rubberband_cli = find_rubberband_cli()
    use_ffmpeg_rb = ffmpeg_has_rubberband(ffmpeg_bin)
    stretch_backend = (
        "pyrubberband"
        if rubberband_cli
        else ("ffmpeg-rubberband" if use_ffmpeg_rb else "ffmpeg-atempo")
    )

    events = parse_script(script_path, default_voice=default_voice)
    say_events = [e for e in events if isinstance(e, SayEvent)]
    if not say_events:
        raise ValueError(f"No spoken lines found in {script_path}")

    # Determine which spoken lines are already cached
    keys = [cache_key(e.text, e.style, e.voice, model_id) for e in say_events]
    missing_indices = [i for i, k in enumerate(keys) if not (CACHE_DIR / f"{k}.wav").exists()]

    print(
        f"Script: {script_path.name} | {len(say_events)} spoken line(s) | "
        f"{len(say_events) - len(missing_indices)} cached, {len(missing_indices)} to synthesize | "
        f"time-stretch: {stretch_backend}"
    )

    tts_calls = 0
    sanity_warnings: list[str] = []

    if missing_indices:
        import torch
        from qwen_tts import Qwen3TTSModel

        t_load = time.monotonic()
        load_target = model_id
        if not Path(model_id).exists():
            try:
                from huggingface_hub import snapshot_download

                load_target = snapshot_download(model_id, local_files_only=True)
            except Exception:
                load_target = model_id
        print(f"Loading TTS model {model_id} onto cuda:0 (bfloat16, sdpa)...")
        model = Qwen3TTSModel.from_pretrained(
            load_target,
            device_map="cuda:0",
            dtype=torch.bfloat16,
            attn_implementation="sdpa",
        )
        print(f"TTS model loaded in {time.monotonic() - t_load:.1f}s.")

        # Deduplicate synthesis within the same script if identical (text, style, voice) repeats
        synthesized_this_run: set[str] = set()

        for idx in missing_indices:
            ev = say_events[idx]
            k = keys[idx]
            cpath = CACHE_DIR / f"{k}.wav"
            if k in synthesized_this_run or cpath.exists():
                continue

            best_wav: np.ndarray | None = None
            best_sr = 24000
            passed = False

            for attempt in range(1, 3):
                tts_calls += 1
                wavs, sr = model.generate_custom_voice(
                    text=ev.text,
                    language="English",
                    speaker=ev.voice,
                    instruct=ev.style,
                )
                wav = np.asarray(wavs[0], dtype=np.float32)
                if wav.ndim > 1:
                    wav = wav.mean(axis=-1).astype(np.float32)
                dur = len(wav) / float(sr)
                peak = float(np.max(np.abs(wav))) if wav.size > 0 else 0.0
                best_wav, best_sr = wav, int(sr)

                if dur > 0.3 and peak > 0.01:
                    passed = True
                    break
                msg = (
                    f"Line {ev.line_no} failed sanity check (attempt {attempt}/2): "
                    f"dur={dur:.2f}s, peak={peak:.4f} for '{ev.text}'"
                )
                print(f"  [WARN] {msg}", file=sys.stderr)

            if not passed:
                warn_msg = (
                    f"Line {ev.line_no} still failed sanity check after retry: '{ev.text}'"
                )
                sanity_warnings.append(warn_msg)
                print(f"  [REPORT] {warn_msg}", file=sys.stderr)

            if best_wav is not None and best_wav.size > 0:
                sf.write(cpath, best_wav, best_sr, subtype="FLOAT")
                synthesized_this_run.add(k)
                print(
                    f"  [TTS {tts_calls}] line {ev.line_no}: {len(best_wav) / best_sr:.2f}s "
                    f"({ev.voice}, speed={ev.speed}) \"{ev.text[:55]}\""
                )

        # Explicitly free VRAM before optional whisper check or exit
        del model
        gc.collect()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    else:
        print("All spoken lines loaded from cache (0 new TTS calls).")

    # Assemble timeline
    chunks_dir = output_mp3.parent / f"{output_mp3.stem}_chunks"
    if keep_chunks:
        chunks_dir.mkdir(parents=True, exist_ok=True)

    timeline: list[np.ndarray] = []
    chunk_records: list[dict[str, Any]] = []
    chunk_wavs_for_check: list[tuple[np.ndarray, int]] = []

    sample_rate: int | None = None
    say_idx = 0
    last_was_say = False
    last_was_pause = True  # Avoid leading silence before first spoken line
    total_explicit_pause_s = 0.0

    # Small clean lead-in (0.2s)
    lead_in_added = False

    for ev in events:
        if isinstance(ev, (StyleEvent, SpeedEvent, VoiceEvent)):
            continue

        if isinstance(ev, PauseEvent):
            if sample_rate is None:
                # Defer pause until we know SR, or assume 24000
                sample_rate = 24000
            timeline.append(np.zeros(int(round(sample_rate * ev.seconds)), dtype=np.float32))
            total_explicit_pause_s += ev.seconds
            last_was_say = False
            last_was_pause = True
            continue

        if isinstance(ev, ParagraphPauseEvent):
            if last_was_say and not last_was_pause and sample_rate is not None:
                timeline.append(np.zeros(int(round(sample_rate * para_gap)), dtype=np.float32))
                last_was_say = False
                last_was_pause = True
            continue

        if isinstance(ev, SayEvent):
            k = keys[say_idx]
            cpath = CACHE_DIR / f"{k}.wav"
            wav, sr = sf.read(cpath, dtype="float32")
            if wav.ndim > 1:
                wav = wav.mean(axis=-1).astype(np.float32)

            if sample_rate is None:
                sample_rate = int(sr)
            elif int(sr) != sample_rate:
                raise RuntimeError(
                    f"Sample rate mismatch across cached chunks: {sr} vs {sample_rate}"
                )

            if not lead_in_added:
                timeline.insert(0, np.zeros(int(round(sample_rate * 0.2)), dtype=np.float32))
                lead_in_added = True

            if last_was_say and not last_was_pause:
                timeline.append(np.zeros(int(round(sample_rate * line_gap)), dtype=np.float32))

            trimmed = trim_silence(wav, sample_rate)
            trimmed = apply_fades(trimmed, sample_rate, fade_ms=12.0)
            raw_dur = len(trimmed) / float(sample_rate)

            stretched, method_used = time_stretch(
                trimmed,
                sample_rate,
                speed=ev.speed,
                ffmpeg_bin=ffmpeg_bin,
                use_ffmpeg_rubberband=use_ffmpeg_rb,
                rubberband_cli=rubberband_cli,
            )
            stretched = apply_fades(stretched, sample_rate, fade_ms=12.0)
            final_dur = len(stretched) / float(sample_rate)

            timeline.append(stretched)
            say_idx += 1
            last_was_say = True
            last_was_pause = False

            rec: dict[str, Any] = {
                "chunk_index": say_idx,
                "line_no": ev.line_no,
                "text": ev.text,
                "voice": ev.voice,
                "style": ev.style,
                "speed": ev.speed,
                "stretch_method": method_used,
                "raw_duration_s": round(raw_dur, 3),
                "final_duration_s": round(final_dur, 3),
                "cached": (say_idx - 1) not in missing_indices,
            }
            chunk_records.append(rec)
            if run_check:
                chunk_wavs_for_check.append((stretched, sample_rate))

            if keep_chunks:
                sf.write(
                    chunks_dir / f"{say_idx:04d}.wav",
                    stretched,
                    sample_rate,
                    subtype="PCM_16",
                )

    assert sample_rate is not None
    # Small clean tail (0.5s)
    timeline.append(np.zeros(int(round(sample_rate * 0.5)), dtype=np.float32))
    voice_track = np.concatenate(timeline).astype(np.float32)

    if reverb:
        print("Applying light vocal reverb...")
        voice_track = apply_reverb_ffmpeg(voice_track, sample_rate, ffmpeg_bin)

    if bed != "none":
        print(f"Mixing {bed} background bed (beat={beat_hz} Hz, level={bed_db} dB)...")
        final_audio = mix_with_bed(
            voice_track, sample_rate, bed_type=bed, beat_hz=beat_hz, bed_db=bed_db
        )
    else:
        final_audio = voice_track

    flac_path = output_mp3.with_suffix(".flac") if export_flac else None
    print(f"Normalizing to -16 LUFS and exporting {output_mp3} ...")
    export_normalized(
        final_audio,
        sample_rate,
        mp3_path=output_mp3,
        ffmpeg_bin=ffmpeg_bin,
        flac_path=flac_path,
    )

    if run_check:
        run_whisper_check(
            chunk_records, chunk_wavs_for_check, whisper_model_name=whisper_model
        )

    if keep_chunks:
        (chunks_dir / "chunks.json").write_text(
            json.dumps(chunk_records, indent=2), encoding="utf-8"
        )

    total_duration_s = len(final_audio) / float(sample_rate)
    summary = {
        "output_mp3": str(output_mp3),
        "output_flac": str(flac_path) if flac_path else None,
        "sample_rate": sample_rate,
        "total_duration_s": round(total_duration_s, 2),
        "num_chunks": len(chunk_records),
        "tts_calls": tts_calls,
        "cache_hits": len(chunk_records) - len(missing_indices),
        "explicit_pauses_s": round(total_explicit_pause_s, 2),
        "stretch_backend": stretch_backend,
        "sanity_warnings": sanity_warnings,
        "chunks": chunk_records,
    }

    print(
        f"Render complete: {output_mp3} | duration={total_duration_s:.2f}s | "
        f"chunks={len(chunk_records)} | tts_calls={tts_calls} | cache_hits={summary['cache_hits']}"
    )
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Render a tagged hypnosis script to MP3/FLAC using Qwen3-TTS."
    )
    parser.add_argument("script", type=Path, help="Path to tagged script file (.txt)")
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=None,
        help="Output MP3 path (default: output/<script-name>.mp3)",
    )
    parser.add_argument(
        "--voice",
        default=DEFAULT_VOICE,
        help=f"Default TTS speaker (default: {DEFAULT_VOICE})",
    )
    parser.add_argument(
        "--model",
        default=DEFAULT_MODEL_ID,
        help=f"Qwen3-TTS Hugging Face model ID (default: {DEFAULT_MODEL_ID})",
    )
    parser.add_argument(
        "--line-gap",
        type=float,
        default=0.6,
        help="Default silence between adjacent spoken lines in seconds (default: 0.6)",
    )
    parser.add_argument(
        "--para-gap",
        type=float,
        default=1.2,
        help="Silence for empty paragraph lines in seconds (default: 1.2)",
    )
    parser.add_argument(
        "--bed",
        choices=["none", "pink", "binaural"],
        default="none",
        help="Optional background audio bed (default: none)",
    )
    parser.add_argument(
        "--beat",
        type=float,
        default=6.0,
        help="Binaural beat difference frequency in Hz (default: 6.0)",
    )
    parser.add_argument(
        "--bed-db",
        type=float,
        default=-24.0,
        help="Background bed level in dB relative to voice RMS (default: -24.0)",
    )
    parser.add_argument(
        "--reverb",
        action="store_true",
        help="Apply light vocal reverb",
    )
    parser.add_argument(
        "--flac",
        action="store_true",
        help="Also export a lossless FLAC alongside the MP3",
    )
    parser.add_argument(
        "--keep-chunks",
        action="store_true",
        help="Save each processed spoken line as a numbered WAV plus chunks.json",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Transcribe rendered chunks with faster-whisper and flag mismatches",
    )
    parser.add_argument(
        "--whisper-model",
        default="base.en",
        help="faster-whisper model for --check (default: base.en)",
    )
    parser.add_argument(
        "--print-chunks",
        action="store_true",
        help="Print per-chunk duration and speed table after rendering",
    )
    args = parser.parse_args()

    if not args.script.exists():
        print(f"ERROR: Script not found: {args.script}", file=sys.stderr)
        return 1

    output_mp3 = args.output or (OUTPUT_DIR / f"{args.script.stem}.mp3")

    try:
        summary = render_script(
            script_path=args.script,
            output_mp3=output_mp3,
            model_id=args.model,
            default_voice=args.voice,
            line_gap=args.line_gap,
            para_gap=args.para_gap,
            bed=args.bed,
            beat_hz=args.beat,
            bed_db=args.bed_db,
            reverb=args.reverb,
            export_flac=args.flac,
            keep_chunks=args.keep_chunks,
            run_check=args.check,
            whisper_model=args.whisper_model,
        )
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    if args.print_chunks:
        print("\nChunk summary:")
        for c in summary["chunks"]:
            print(
                f"  #{c['chunk_index']:02d} (line {c['line_no']:>3}) | speed={c['speed']:.2f} "
                f"| raw={c['raw_duration_s']:.2f}s -> final={c['final_duration_s']:.2f}s "
                f"| {c['voice']} | \"{c['text']}\""
            )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
