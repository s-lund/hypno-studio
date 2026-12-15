#!/usr/bin/env python3
"""Render a tagged hypnosis script into finished audio using Qwen3-TTS or Chatterbox and FFmpeg."""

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
import zipfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import audio_layers
import model_catalog as catalog
import vocal_echo

PROJECT_ROOT = Path(__file__).resolve().parent
HF_CACHE_DIR = PROJECT_ROOT / "downloads" / "hf_cache"
HF_CACHE_DIR.mkdir(parents=True, exist_ok=True)
os.environ.setdefault("HF_HOME", str(HF_CACHE_DIR))
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
# Avoid forwarding thousands of tqdm redraws into Studio’s job log.
os.environ.setdefault("TQDM_DISABLE", "1")
os.environ.setdefault("GRADIO_ANALYTICS_ENABLED", "False")

import numpy as np
import soundfile as sf

DEFAULT_MODEL_ID = catalog.QWEN_TTS_REPO
DEFAULT_STYLE = "Speak softly and slowly, calm and soothing."
DEFAULT_VOICE = catalog.DEFAULT_VOICES["qwen3"]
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
    return parse_lines(path.read_text(encoding="utf-8").splitlines(), default_voice)


def parse_lines(lines: list[str], default_voice: str) -> list[Event]:
    events: list[Event] = []
    current_style = DEFAULT_STYLE
    current_speed = DEFAULT_SPEED
    current_voice = default_voice.lower()

    for line_no, raw in enumerate(lines, start=1):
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

    # Use raw mono samples in memory, avoiding a pair of temporary files per line.
    if use_ffmpeg_rubberband:
        af = f"rubberband=tempo={speed:.5f}:pitch=1.0:transients=smooth:formant=preserved"
        method = "ffmpeg-rubberband"
    else:
        af = f"atempo={speed:.5f}"
        method = "ffmpeg-atempo"
    proc = subprocess.run(
        [ffmpeg_bin, "-hide_banner", "-loglevel", "error", "-filter_threads", "1",
         "-f", "f32le", "-ar", str(sr), "-ac", "1", "-i", "pipe:0",
         "-af", af, "-ar", str(sr), "-f", "f32le", "pipe:1"],
        input=np.asarray(audio, dtype="<f4").tobytes(), stdout=subprocess.PIPE, check=True,
    )
    return np.frombuffer(proc.stdout, dtype="<f4"), method


def prepare_clip(key, speed, ffmpeg_bin, use_ffmpeg_rb, rubberband_cli):
    wav, sr = sf.read(CACHE_DIR / f"{key}.wav", dtype="float32")
    if wav.ndim > 1:
        wav = wav.mean(axis=-1)
    trimmed = apply_fades(trim_silence(wav, sr), sr)
    stretched, method = time_stretch(trimmed, sr, speed, ffmpeg_bin, use_ffmpeg_rb, rubberband_cli)
    return apply_fades(stretched, sr), sr, len(trimmed) / sr, method


def cached_clip(key, speed, ffmpeg_bin, use_ffmpeg_rb, rubberband_cli):
    """Reuse expensive tempo changes. Keep unmodified speech in the WAV cache only."""
    args = key, speed, ffmpeg_bin, use_ffmpeg_rb, rubberband_cli
    if abs(speed - 1) < 1e-4:
        return prepare_clip(*args), False
    raw = (CACHE_DIR / f"{key}.wav").stat()
    stamp = (1, *args, raw.st_size, raw.st_mtime_ns)
    target = CACHE_DIR / "processed" / (hashlib.sha256(repr(stamp).encode()).hexdigest() + ".npz")
    try:
        with np.load(target, allow_pickle=False) as data:
            clip = data["audio"], int(data["sr"]), float(data["duration"]), str(data["method"])
            return clip, True
    except (OSError, EOFError, ValueError, KeyError, zipfile.BadZipFile):
        pass
    clip = prepare_clip(*args)
    audio, sr, duration, method = clip
    if rubberband_cli and method != "pyrubberband":
        return clip, False  # Retry the preferred backend next time.
    tmp = None
    try:
        target.parent.mkdir(exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as f:
            tmp = Path(f.name)
            np.savez(f, audio=audio, sr=sr, duration=duration, method=method)
        tmp.replace(target)
    except OSError as exc:
        print(f"[WARN] Could not cache processed audio ({exc}).")
        if tmp:
            tmp.unlink(missing_ok=True)
    return clip, False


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


def load_speech_model(engine: catalog.TtsId, model_id: str):
    import torch

    if not torch.cuda.is_available():
        raise RuntimeError("CUDA is unavailable. Check the NVIDIA driver and CUDA PyTorch installation.")
    if engine != "qwen3":
        if catalog.missing_chatterbox_files(engine):
            raise FileNotFoundError(f"Run .\\setup_models.ps1 -Model {engine} to install the English weights.")
        if engine == "turbo":
            from chatterbox.tts_turbo import ChatterboxTurboTTS

            return ChatterboxTurboTTS.from_local(catalog.TURBO_DIR, device="cuda")
        from chatterbox.tts import ChatterboxTTS

        return ChatterboxTTS.from_local(catalog.CHATTERBOX_DIR, device="cuda")

    from huggingface_hub import snapshot_download
    from huggingface_hub.errors import LocalEntryNotFoundError
    from qwen_tts import Qwen3TTSModel

    target = model_id
    if not Path(target).exists():
        try:
            target = snapshot_download(model_id, local_files_only=True)
        except LocalEntryNotFoundError:
            pass  # Allow the Qwen loader to fetch a missing checkpoint on first use.
    return Qwen3TTSModel.from_pretrained(
        target, device_map="cuda:0", dtype=torch.bfloat16, attn_implementation="sdpa",
    )


def synthesize_batch(model, batch: list[SayEvent], engine: catalog.TtsId,
                     exaggeration: float, cfg_weight: float) -> tuple[list[np.ndarray], int]:
    if engine != "qwen3":
        opts = {} if engine == "turbo" else dict(exaggeration=exaggeration, cfg_weight=cfg_weight)
        import torch

        with torch.no_grad():
            audio = model.generate(batch[0].text, **opts)
        return [audio.detach().cpu().numpy().reshape(-1)], model.sr
    return model.generate_custom_voice(
        text=[line.text for line in batch], language="English",
        speaker=[line.voice for line in batch], instruct=[line.style for line in batch],
    )


def synthesis_plan(
    lines: list[SayEvent], engine: catalog.TtsId, model_id: str, voice: str,
    exaggeration: float, cfg_weight: float, variants: list[str] | None = None,
) -> tuple[list[str], list[int], Path | None]:
    reference = None
    if engine != "qwen3":
        if engine == "chatterbox" and not (0.25 <= exaggeration <= 1 and 0.1 <= cfg_weight <= 1):
            raise ValueError("Chatterbox expression must be 0.25–1 and guidance must be 0.1–1.")
        if voice != "builtin":
            reference = catalog.reference_voices(engine).get(voice)
            if not reference:
                raise ValueError("Unknown Chatterbox voice. Choose Original or add a reference WAV.")
        # Chatterbox has no natural-language delivery instructions or Qwen speakers.
        # Pacing is applied after synthesis, so speed changes still reuse raw speech.
        settings = f"{catalog.CHATTERBOX_REVISION}:{float(exaggeration)}:{float(cfg_weight)}"
        repo = catalog.CHATTERBOX_REPO
        if engine == "turbo":
            repo, settings = catalog.TURBO_REPO, catalog.TURBO_REVISION
        for line in lines:
            line.voice = voice
        keys = [cache_key(line.text, settings, voice, repo) for line in lines]
    else:
        if model_id == DEFAULT_MODEL_ID:
            for line in lines:
                if line.voice not in catalog.QWEN_VOICES:
                    raise ValueError(f"Unknown Qwen3-TTS speaker '{line.voice}' on line {line.line_no}.")
        keys = [cache_key(line.text, line.style, line.voice, model_id) for line in lines]
    if variants:
        # A take belongs to one occurrence. Never overwrite the shared default WAV.
        keys = [hashlib.sha256(f"{key}:{take}".encode()).hexdigest() if take else key
                for key, take in zip(keys, variants, strict=True)]
    unique = {}
    for idx, key in enumerate(keys):
        unique.setdefault(key, idx)
    missing = [idx for key, idx in unique.items() if not (CACHE_DIR / f"{key}.wav").is_file()]
    return keys, missing, reference


class SpeechSession:
    """One CUDA model per worker. Keep the original conditions separate from imported voices."""

    def __init__(self):
        self.model = None
        self.original = None
        self.voice = None
        self.identity = None
        self.graphs = None
        self.decoder_graphs = None
        self.parked = False

    def _move(self, device):
        if self.identity[0] == "qwen3":
            self.model.model.to(device)
            self.model.model.speech_tokenizer.model.to(device)
        else:
            for part in (self.model.t3, self.model.ve, self.model.s3gen, self.original, self.model.conds):
                if part is not None:
                    part.to(device)

    def clear_graphs(self):
        for graphs in (self.graphs, self.decoder_graphs):
            if graphs is not None:
                graphs.clear()

    def park(self):
        if self.model is None or self.parked:
            return
        import torch

        torch.cuda.synchronize()
        self.clear_graphs()
        self._move("cpu")
        self.parked = True
        gc.collect()
        torch.cuda.empty_cache()
        print(f"Speech parked in RAM. PyTorch reserves {torch.cuda.memory_reserved() / 2**20:.0f} MiB on CUDA.")

    def get(self, engine, model_id, reference, voice, exaggeration):
        if self.model is None:
            print(f"Loading TTS model {model_id} onto CUDA...")
            start = time.monotonic()
            self.model = load_speech_model(engine, model_id)
            self.identity = (engine, model_id)
            if engine == "qwen3" and model_id == DEFAULT_MODEL_ID:
                import qwen_graph

                self.graphs = qwen_graph.install(self.model)
            elif engine != "qwen3":
                self.original = self.model.conds
            if engine != "qwen3" or model_id == DEFAULT_MODEL_ID:
                import speech_graph

                self.decoder_graphs = speech_graph.install(self.model, engine)
            print(f"TTS model loaded in {time.monotonic() - start:.1f}s.")
        elif self.identity != (engine, model_id):
            raise ValueError("Speech engine changed. Restart the speech worker.")
        elif self.parked:
            start = time.monotonic()
            self._move("cuda:0")
            self.parked = False
            print(f"Reusing TTS model {model_id} from RAM in {time.monotonic() - start:.2f}s.")
        else:
            print(f"Reusing TTS model {model_id} on CUDA.")
        if engine != "qwen3" and voice != self.voice:
            if reference is None:
                self.model.conds = self.original
            else:
                self.model.prepare_conditionals(str(reference), exaggeration=0.0 if engine == "turbo" else exaggeration)
            self.voice = voice
        return self.model


def all_cached(script: Path, engine: catalog.TtsId, voice: str, exaggeration: float, cfg_weight: float) -> bool:
    """Preflight in Studio before deciding whether to release a model."""
    lines = [e for e in parse_script(script, voice) if isinstance(e, SayEvent)]
    if not lines:
        raise ValueError("The script has no spoken lines.")
    _, missing, _ = synthesis_plan(lines, engine, DEFAULT_MODEL_ID, voice, exaggeration, cfg_weight)
    return not missing


def available_speech_mib():
    """Estimate usable physical memory after loading weights, including PyTorch's free blocks."""
    import torch
    from run_session import query_vram_mib

    vram = query_vram_mib()
    if not vram:
        return None
    # WDDM may report more memory through CUDA than is physically free.
    free = min(vram[1] - vram[0], torch.cuda.mem_get_info()[0] // 2**20)
    reusable = (torch.cuda.memory_reserved() - torch.cuda.memory_allocated()) // 2**20
    return max(0, free + reusable)


def batch_limits(profile, available_mib):
    """Bound both batch size and padded work. Word counts only approximate audio length."""
    if available_mib is None:
        return (4 if profile == "background" else 12), 120
    # Measured 12 Hz decoder peaks on the 5060 Ti. Leave room for graphs,
    # allocator fragmentation and desktop activity. Long speech can still require a retry.
    budget = max(1, (available_mib - 1400) // 52)
    if profile == "speed" and budget >= 120:
        return 15, min(135, budget)
    return (4 if profile == "background" else 12), min(120, budget)


def batch_indices(pending, lines, limit, automatic, word_limit=120):
    """Bound padded speech length. Long phrases need more decoder memory."""
    indices = pending[:limit]
    if automatic:
        while len(indices) > 1 and len(indices) * max(len(lines[i].text.split()) for i in indices) > word_limit:
            indices.pop()
    return indices


def synthesize_missing(
    lines: list[SayEvent], keys: list[str], missing: list[int], engine: catalog.TtsId,
    model_id: str, reference: Path | None, exaggeration: float, cfg_weight: float, batch_size: int | None,
    session: SpeechSession | None = None, on_cached=None, profile: catalog.Profile = "balanced",
) -> tuple[int, list[str]]:
    import torch

    warnings = []
    if session is not None:
        torch.cuda.reset_peak_memory_stats()
    # Do not keep a training graph alive with imported speaker conditioning tensors.
    with torch.no_grad():
        active = session or SpeechSession()
        model = active.get(engine, model_id, reference, lines[0].voice, exaggeration)
    # Group similarly sized sentences to minimize padding. Assembly retains script order.
    pending = sorted(missing, key=lambda i: len(lines[i].text))
    completed = calls = 0
    size, word_limit = 1, 120
    automatic = engine == "qwen3" and batch_size is None
    if automatic:
        available = available_speech_mib() if len(pending) > 1 else None
        size, word_limit = batch_limits(profile, available)
        if available is not None:
            print(f"Qwen batching: {available} MiB available, up to {size} lines and {word_limit} padded words.")
    elif engine == "qwen3":
        size = batch_size

    retrying = False
    while pending:
        if retrying:
            # Release the failed call's traceback before trimming PyTorch's allocator.
            active.clear_graphs()
            gc.collect()
            torch.cuda.empty_cache()
            retrying = False
        indices = batch_indices(pending, lines, size, automatic, word_limit)
        if len(indices) > 1:
            print(f"Processing a batch of {len(indices)} lines.")
        try:
            wavs, sr = synthesize_batch(model, [lines[i] for i in indices], engine, exaggeration, cfg_weight)
        except torch.cuda.OutOfMemoryError:
            if len(indices) == 1:
                raise
            size = max(1, len(indices) // 2)
            print(f"GPU memory is tight. Retrying with batch size {size}.")
            retrying = True
            continue
        calls += 1
        del pending[:len(indices)]
        for idx, wav in zip(indices, wavs, strict=True):
            line = lines[idx]
            for attempt in range(2):
                wav = np.asarray(wav, dtype=np.float32)
                if wav.ndim > 1:
                    wav = wav.mean(axis=-1)
                if wav.size > 0.3 * sr and np.isfinite(wav).all() and np.max(np.abs(wav)) > 0.01:
                    break
                if attempt:
                    if not wav.size or not np.isfinite(wav).all() or not wav.any():
                        raise RuntimeError(f"No usable speech on line {line.line_no}.")
                    warnings.append(f"Line {line.line_no} is very short or quiet after retry.")
                    print(f"[WARN] {warnings[-1]}")
                else:
                    retry, sr = synthesize_batch(model, [line], engine, exaggeration, cfg_weight)
                    calls += 1
                    wav = retry[0]
            target = CACHE_DIR / f"{keys[idx]}.wav"
            temp = target.with_suffix(".tmp.wav")
            sf.write(temp, wav, sr, subtype="FLOAT")
            temp.replace(target)
            if on_cached:
                on_cached(keys[idx])
            completed += 1
            print(f"  [TTS {completed}] line {line.line_no}: {len(wav) / sr:.2f}s ({line.voice})")
    print(f"Peak PyTorch GPU memory reserved: {torch.cuda.max_memory_reserved() / 2**20:.0f} MiB")
    del model, active
    if profile != "speed" or session is None:
        gc.collect()
        torch.cuda.empty_cache()
    return calls, warnings


def finish_mix(
    voice_track,
    sample_rate,
    ffmpeg_bin,
    reverb,
    delay,
    bed,
    beat_hz,
    bed_db,
    binaural: audio_layers.BinauralBeats | None = None,
    pulse: audio_layers.Pulse | None = None,
):
    """Apply effects and generate continuous background/entrainment layers for a complete voice track."""
    if reverb:
        print("Applying light vocal reverb...")
        voice_track = apply_reverb_ffmpeg(voice_track, sample_rate, ffmpeg_bin)
    if delay:
        print(f"Applying vocal echo ({delay.delay_ms} ms, {delay.db:g} dB, {delay.repeats} repeats)...")
        voice_track = delay.apply(voice_track, sample_rate)
    if binaural is None and pulse is None:
        if bed != "none":
            print(f"Mixing {bed} background bed (beat={beat_hz} Hz, level={bed_db} dB)...")
            return mix_with_bed(voice_track, sample_rate, bed_type=bed, beat_hz=beat_hz, bed_db=bed_db)
        return voice_track

    active = voice_track[np.abs(voice_track) > 0.01]
    voice_rms = float(np.sqrt(np.mean(active**2))) if active.size > 0 else 0.05
    n_samples = len(voice_track)
    mixed = np.stack([voice_track, voice_track], axis=1).astype(np.float32)

    if bed != "none" and not (bed == "binaural" and binaural is not None):
        print(f"Mixing {bed} background bed (beat={beat_hz} Hz, level={bed_db} dB)...")
        bed_audio = generate_bed(n_samples, sample_rate, bed_type=bed, beat_hz=beat_hz)
        mixed += bed_audio * np.float32(voice_rms * (10.0 ** (bed_db / 20.0)))
    if binaural is not None:
        print(
            f"Mixing binaural beats ({binaural.beat_hz:g} Hz beat, "
            f"{binaural.carrier_hz:g} Hz carrier, {binaural.db:g} dB)..."
        )
        mixed += binaural.generate(n_samples, sample_rate) * np.float32(voice_rms * (10.0 ** (binaural.db / 20.0)))
    if pulse is not None:
        print(
            f"Mixing rhythmic pulse ({pulse.rate_hz:g} Hz, {pulse.shape}, "
            f"{pulse.carrier_hz:g} Hz, {round(pulse.depth * 100)}%, {pulse.db:g} dB)..."
        )
        mixed += pulse.generate(n_samples, sample_rate) * np.float32(voice_rms * (10.0 ** (pulse.db / 20.0)))

    peak = float(np.max(np.abs(mixed)))
    if peak > 0.98:
        mixed *= np.float32(0.98 / peak)
    return mixed


def render_script(
    script_path: Path,
    output_mp3: Path,
    model_id: str = DEFAULT_MODEL_ID,
    default_voice: str | None = None,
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
    tts: catalog.TtsId = "qwen3",
    exaggeration: float = 0.5,
    cfg_weight: float = 0.5,
    batch_size: int | None = None,
    session: SpeechSession | None = None,
    cache_only: bool = False,
    profile: catalog.Profile = "balanced",
    review: dict | None = None,
    echo: bool = False,
    echo_delay_ms: int = vocal_echo.LONG.delay_ms,
    echo_db: float = vocal_echo.LONG.db,
    echo_repeats: int = vocal_echo.LONG.repeats,
    binaural: bool = False,
    binaural_beat_hz: float = audio_layers.BINAURAL_DEFAULT.beat_hz,
    binaural_carrier_hz: float = audio_layers.BINAURAL_DEFAULT.carrier_hz,
    binaural_db: float = audio_layers.BINAURAL_DEFAULT.db,
    pulse: bool = False,
    pulse_rate_hz: float = audio_layers.PULSE_DEFAULT.rate_hz,
    pulse_carrier_hz: float = audio_layers.PULSE_DEFAULT.carrier_hz,
    pulse_depth: float = audio_layers.PULSE_DEFAULT.depth,
    pulse_shape: audio_layers.PulseShape = audio_layers.PULSE_DEFAULT.shape,
    pulse_db: float = audio_layers.PULSE_DEFAULT.db,
) -> dict[str, Any]:
    started = time.monotonic()
    delay = vocal_echo.Echo(echo_delay_ms, echo_db, echo_repeats) if echo else None
    if delay:
        delay.validate()
    binaural_layer = (
        audio_layers.BinauralBeats(binaural_beat_hz, binaural_carrier_hz, binaural_db)
        if binaural
        else None
    )
    if binaural_layer:
        binaural_layer.validate()
    pulse_layer = (
        audio_layers.Pulse(pulse_rate_hz, pulse_carrier_hz, pulse_depth, pulse_shape, pulse_db)
        if pulse
        else None
    )
    if pulse_layer:
        pulse_layer.validate()
    default_voice = default_voice or catalog.DEFAULT_VOICES[tts]
    if tts != "qwen3":
        model_id = catalog.TURBO_REPO if tts == "turbo" else catalog.CHATTERBOX_REPO
    if batch_size is not None and batch_size < 1:
        raise ValueError("Batch size must be at least one.")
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

    retake = review and review["action"] == "retake"
    section = review and review["action"] == "section"
    positions = list(range(1, len(say_events) + 1))
    variants = None
    if review:
        if retake:
            positions = sorted(map(int, review["variants"]))
            if not positions or positions[0] < 1 or positions[-1] > len(say_events):
                raise ValueError("Invalid line selection.")
            # Parsing the full script first preserves inherited voice, style and speed.
            events = say_events = [say_events[i - 1] for i in positions]
        variants = [review["variants"].get(str(i), "") for i in positions]
    if section and "raw_keys" in review:
        # A saved review pins the actual recordings, even if a reference voice was removed.
        keys = review["raw_keys"]
        if not cache_only or len(keys) != len(say_events) or not all(re.fullmatch("[a-f0-9]{64}", k) for k in keys):
            raise ValueError("Invalid reviewed section.")
        missing_indices, reference = [], None
    else:
        keys, missing_indices, reference = synthesis_plan(
            say_events, tts, model_id, default_voice, exaggeration, cfg_weight, variants,
        )
    keep = review.get("keep", {}) if review else {}
    missing_keys = {keys[idx] for idx in missing_indices}
    for position, expected in keep.items():
        key = keys[int(position) - 1]
        if key != expected["key"] or key in missing_keys:
            raise RuntimeError("A selected recording changed or disappeared. Check the saved review.")
    print(
        f"Script: {script_path.name} | {len(say_events)} spoken line(s) | "
        f"{len(say_events) - len(missing_indices)} cached, {len(missing_indices)} to synthesize | "
        f"time-stretch: {stretch_backend}"
    )

    tts_calls = 0
    sanity_warnings: list[str] = []

    if missing_indices and cache_only:
        raise RuntimeError("The audio cache changed. Start the render again.")

    # Start work on cache hits immediately. Each newly committed WAV can then be
    # stretched on the CPU while the GPU generates the next batch.
    speeds = {}
    for key, line in zip(keys, say_events):
        speeds.setdefault(key, set()).add(line.speed)
    clips = {}
    workers = {"background": 1, "balanced": 4, "speed": 6}[profile]
    with ThreadPoolExecutor(max_workers=min(workers, os.cpu_count() or 1)) as pool:
        def schedule(key):
            for speed in speeds[key]:
                clips[key, speed] = pool.submit(cached_clip, key, speed, ffmpeg_bin, use_ffmpeg_rb, rubberband_cli)

        for key in speeds:
            if key not in missing_keys:
                schedule(key)
        if missing_indices:
            tts_calls, sanity_warnings = synthesize_missing(
                say_events, keys, missing_indices, tts, model_id, reference, exaggeration, cfg_weight,
                batch_size, session, on_cached=schedule, profile=profile,
            )
        else:
            print("All spoken lines loaded from cache (0 new TTS calls).")
        print("Preparing audio clips...")
    processed_hits = sum(future.result()[1] for future in clips.values())
    print(f"Reused {processed_hits} processed clip(s).")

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

    cursor = 0.0 if section else 0.2  # Library recordings get their lead-in during assembly.
    for ev in events:
        if isinstance(ev, (StyleEvent, SpeedEvent, VoiceEvent)):
            continue

        if isinstance(ev, PauseEvent):
            if sample_rate is None:
                # Defer pause until we know SR, or assume 24000
                sample_rate = 24000
            timeline.append(np.zeros(int(round(sample_rate * ev.seconds)), dtype=np.float32))
            cursor += len(timeline[-1]) / sample_rate
            total_explicit_pause_s += ev.seconds
            last_was_say = False
            last_was_pause = True
            continue

        if isinstance(ev, ParagraphPauseEvent):
            if last_was_say and not last_was_pause and sample_rate is not None:
                timeline.append(np.zeros(int(round(sample_rate * para_gap)), dtype=np.float32))
                cursor += len(timeline[-1]) / sample_rate
                last_was_say = False
                last_was_pause = True
            continue

        if isinstance(ev, SayEvent):
            stretched, sr, raw_dur, method_used = clips[keys[say_idx], ev.speed].result()[0]

            if sample_rate is None:
                sample_rate = int(sr)
            elif int(sr) != sample_rate:
                raise RuntimeError(
                    f"Sample rate mismatch across cached chunks: {sr} vs {sample_rate}"
                )

            if not lead_in_added and not section:
                timeline.insert(0, np.zeros(int(round(sample_rate * 0.2)), dtype=np.float32))
                lead_in_added = True

            if last_was_say and not last_was_pause:
                timeline.append(np.zeros(int(round(sample_rate * line_gap)), dtype=np.float32))
                cursor += len(timeline[-1]) / sample_rate

            final_dur = len(stretched) / float(sample_rate)

            timeline.append(stretched)
            say_idx += 1
            last_was_say = True
            last_was_pause = False

            rec: dict[str, Any] = {
                "chunk_index": positions[say_idx - 1],
                "start_s": round(cursor, 3),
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
            cursor += final_dur
            chunk_records.append(rec)
            if run_check or review:
                chunk_wavs_for_check.append((stretched, sample_rate))

            if keep_chunks:
                sf.write(
                    chunks_dir / f"{say_idx:04d}.wav",
                    stretched,
                    sample_rate,
                    subtype="PCM_16",
                )

    assert sample_rate is not None
    if section:
        from audio_review import clip_signature

        if "expected" in review and [clip_signature(a, sr) for a, sr in chunk_wavs_for_check] != review["expected"]:
            raise RuntimeError("The cached audio changed since review. Check the selected takes.")
        # Only the assembled session gets lead-in, tail, effects and mastering.
        sf.write(output_mp3, np.concatenate(timeline), sample_rate, subtype="FLOAT", format="WAV")
        return {"chunks": chunk_records}
    retimed = {}
    if review:
        from audio_review import Reviewer, clip_signature

        reviewer = Reviewer(CACHE_DIR / "reviews", HF_CACHE_DIR / "faster_whisper", review["words"],
                            prefer_cuda=bool(tts_calls) and profile != "background")
        for i, (record, (audio, sr)) in enumerate(zip(chunk_records, chunk_wavs_for_check, strict=True), 1):
            print(f"Reviewing speech {i}/{len(chunk_records)}")
            record["raw_key"] = keys[i - 1]
            expected = keep.get(str(i), {}).get("clip")
            if expected:
                if clip_signature(audio, sr) != expected:
                    raise RuntimeError("The cached audio changed since review. Check the selected takes.")
                # The saved review already has checks and a preview for this exact clip.
                continue
            reviewer.inspect(record, audio, sr)
            if str(i) in review.get("retime", {}):
                # A tempo edit also needs new previews for the unselected recordings.
                retimed[i] = {}
                for take, key in review["retime"][str(i)].items():
                    if not re.fullmatch("[a-f0-9]{64}", key):
                        raise ValueError("Invalid take key.")
                    (wav, rate, duration, method), _ = cached_clip(
                        key, record["speed"], ffmpeg_bin, use_ffmpeg_rb, rubberband_cli)
                    other = dict(record, raw_key=key, raw_duration_s=round(duration, 3),
                                 final_duration_s=round(len(wav) / rate, 3), stretch_method=method)
                    reviewer.inspect(other, wav, rate)
                    retimed[i][take] = other
        if review["action"] == "export" and [row["clip"] for row in chunk_records] != review["expected"]:
            raise RuntimeError("The cached audio changed since review. Render the original script again.")
        if retake:
            # Preview only. The original mix remains untouched until a new export.
            return {"chunks": chunk_records, "warning": reviewer.warning}
    # Small clean tail (0.5s)
    timeline.append(np.zeros(int(round(sample_rate * 0.5)), dtype=np.float32))
    voice_track = np.concatenate(timeline).astype(np.float32)

    final_audio = finish_mix(
        voice_track,
        sample_rate,
        ffmpeg_bin,
        reverb,
        delay,
        bed,
        beat_hz,
        bed_db,
        binaural=binaural_layer,
        pulse=pulse_layer,
    )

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
    elapsed = time.monotonic() - started
    summary = {
        "tts": tts,
        "profile": profile,
        "elapsed_s": round(elapsed, 2),
        "real_time_factor": round(elapsed / total_duration_s, 4),
        "processed_hits": processed_hits,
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
        "warning": reviewer.warning if review else None,
        "chunks": chunk_records,
    }
    if retimed:
        summary["retimed"] = retimed

    print(
        f"Render complete: {output_mp3} | duration={total_duration_s:.2f}s | "
        f"chunks={len(chunk_records)} | tts_calls={tts_calls} | cache_hits={summary['cache_hits']} | "
        f"elapsed={elapsed:.2f}s | RTF={summary['real_time_factor']}"
    )
    return summary


def main(argv: list[str] | None = None, session: SpeechSession | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Render a tagged hypnosis script to MP3/FLAC using Qwen3-TTS or Chatterbox."
    )
    parser.add_argument("script", type=Path, nargs="?", help="Path to tagged script file (.txt)")
    parser.add_argument("--list-voices", action="store_true", help="List voice IDs for --tts and exit")
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=None,
        help="Output MP3 path (default: output/<script-name>.mp3)",
    )
    parser.add_argument("--profile", choices=catalog.PROFILES, default="balanced")
    parser.add_argument("--tts", choices=catalog.TTS, default="qwen3")
    parser.add_argument("--voice", help="Speaker ID (defaults to serena for Qwen or builtin for Chatterbox)")
    parser.add_argument("--batch-size", type=int, help="Override automatic Qwen batching (up to 12 lines in Balanced, 15 in Speed)")
    parser.add_argument("--exaggeration", type=float, default=0.5, help="Chatterbox expression (0.25–1)")
    parser.add_argument("--cfg-weight", type=float, default=0.5, help="Chatterbox guidance (0.1–1)")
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
    vocal_echo.add_arguments(parser)
    audio_layers.add_arguments(parser)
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
    parser.add_argument("--review-plan", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--timing-output", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--cache-only", action="store_true", help="Mix existing audio without starting CUDA")
    args = parser.parse_args(argv)

    if args.cache_only and args.check:
        parser.error("--check loads a verification model and cannot be used with --cache-only")
    if args.list_voices:
        for vid, (name, description) in catalog.voice_choices(args.tts).items():
            print(f"{vid:<30} {name} - {description}")
        return 0
    if args.script is None:
        parser.error("Provide a tagged script file or use --list-voices.")
    if args.tts != "qwen3":
        if args.model != DEFAULT_MODEL_ID:
            parser.error("--model is only supported with --tts qwen3")
        if not args.cache_only and Path(sys.executable) != catalog.CHATTERBOX_PYTHON:
            if not catalog.chatterbox_installed(args.tts):
                parser.error(f"Run .\\setup_models.ps1 -Model {args.tts} first.")
            return subprocess.call([catalog.render_python(args.tts), "-u", __file__, *sys.argv[1:]])

    if not args.script.exists():
        print(f"ERROR: Script not found: {args.script}", file=sys.stderr)
        return 1

    output_mp3 = args.output or (OUTPUT_DIR / f"{args.script.stem}.mp3")

    try:
        summary = render_script(
            script_path=args.script,
            output_mp3=output_mp3,
            model_id=args.model,
            tts=args.tts,
            exaggeration=args.exaggeration,
            cfg_weight=args.cfg_weight,
            batch_size=args.batch_size,
            profile=args.profile,
            session=session,
            cache_only=args.cache_only,
            default_voice=args.voice,
            line_gap=args.line_gap,
            para_gap=args.para_gap,
            bed=args.bed,
            beat_hz=args.beat,
            bed_db=args.bed_db,
            reverb=args.reverb,
            echo=args.echo,
            echo_delay_ms=args.echo_delay_ms,
            echo_db=args.echo_db,
            echo_repeats=args.echo_repeats,
            binaural=args.binaural,
            binaural_beat_hz=args.binaural_beat_hz,
            binaural_carrier_hz=args.binaural_carrier_hz,
            binaural_db=args.binaural_db,
            pulse=args.pulse,
            pulse_rate_hz=args.pulse_rate_hz,
            pulse_carrier_hz=args.pulse_carrier_hz,
            pulse_depth=args.pulse_depth,
            pulse_shape=args.pulse_shape,
            pulse_db=args.pulse_db,
            export_flac=args.flac,
            keep_chunks=args.keep_chunks,
            run_check=args.check,
            whisper_model=args.whisper_model,
            review=json.loads(args.review_plan.read_text(encoding="utf-8")) if args.review_plan else None,
        )
        if args.review_plan:
            args.review_plan.with_suffix(".result.json").write_text(json.dumps(summary), encoding="utf-8")
        if args.timing_output:
            times = [{"line_no": c["line_no"], "start_s": c["start_s"]} for c in summary["chunks"]]
            args.timing_output.write_text(json.dumps(times), encoding="utf-8")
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
