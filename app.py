#!/usr/bin/env python3
"""Local web application for the Hypno Pipeline (LLM script generation -> editing -> TTS MP3 render)."""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import queue
import re
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import webbrowser
from contextlib import ExitStack, asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime
from importlib.util import find_spec
from pathlib import Path
from typing import Any, Literal

import requests
import uvicorn
from fastapi import FastAPI, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, PrivateAttr, ValidationError, model_validator

import audio_layers
import generate as gen_mod
import lint as lint_mod
import rescripting
import run_session as session_mod
import script_review
import session_builder as builder
import model_catalog as catalog
import vocal_echo
import writing_preferences as prefs
from speech_worker import SpeechWorker
from studio_files import (
    AudioReview, PromptSource, RenderRequest, ReviewTake, align_recordings, available_stem, file_hash,
    list_reviews, publish_files, read_prompt_source, script_files,
)

PROJECT_ROOT = Path(__file__).resolve().parent
WEB_DIR = PROJECT_ROOT / "web"
EXAMPLES_DIR = PROJECT_ROOT / "examples"
SAVED_PROMPTS_DIR = PROJECT_ROOT / "saved_prompts"
SAVED_REVIEWS_DIR = PROJECT_ROOT / "saved_reviews"
BRIEFS_DIR = PROJECT_ROOT / "briefs"
SCRIPTS_DIR = PROJECT_ROOT / "scripts"
DEFAULT_OUTPUT_DIR = PROJECT_ROOT / "output"
VOICE_SAMPLES_DIR = PROJECT_ROOT / "cache" / "voice_samples"
SETTINGS_PATH = PROJECT_ROOT / "studio_settings.json"
VOICE_SAMPLE_STYLE = "Speak softly and slowly, calm and soothing."

DEFAULT_SESSION_STYLE = "classic"
SESSION_STYLES: list[dict[str, str]] = [
    {
        "id": "classic",
        "name": "Classic Trance",
        "subtitle": "Guided relaxation and suggestions in a classic trance.",
        "description": "Classic Trance",
        "placeholder": "Describe a mood, setting or goal. For example, guide me along a quiet beach at sunset and help me let go of the day.",
    },
    {
        "id": "mantra",
        "name": "Mantra & Affirmations",
        "subtitle": "Cued first-person affirmations with scaled repetition pauses.",
        "description": "Mantra & Affirmations",
        "placeholder": "What would you like to practice? For example, give me three simple mantras for staying calm before a presentation.",
    },
    {
        "id": "identity",
        "name": "Identity Imprint",
        "subtitle": "Listen to direct “you are” statements without repeating.",
        "description": "Identity Imprint",
        "placeholder": "Describe the traits you want to reinforce. For example, remind me that I am patient, focused and ready to listen.",
    },
    {
        "id": "rescripting",
        "name": "Rescripting",
        "subtitle": "Explore a different response to a familiar, manageable moment or feeling.",
        "description": "Imagery rescripting",
        "placeholder": "Use the meeting example to start a Rescripting session.",
    },
]
SESSION_STYLE_IDS: set[str] = {s["id"] for s in SESSION_STYLES}

_SETTINGS_LOCK = threading.RLock()
AUDIO_LAYERS_SETTING = "default_audio_layers"
TemperatureTarget = Literal["develop", "generate"]
TEMPERATURE_SETTINGS: dict[TemperatureTarget, str] = {
    "develop": "default_develop_temperature",
    "generate": "default_generate_temperature",
}


def load_studio_settings() -> dict[str, Any]:
    with _SETTINGS_LOCK:
        try:
            data = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}


def _save_studio_settings(settings: dict[str, Any]) -> None:
    SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = SETTINGS_PATH.with_suffix(".tmp")
    tmp_path.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")
    tmp_path.replace(SETTINGS_PATH)


def voice_setting(engine: catalog.TtsId) -> str:
    # Preserve the existing default in studio_settings.json.
    return "default_voice" if engine == "qwen3" else f"{engine}_voice"


def get_default_voice(engine: catalog.TtsId = "qwen3") -> str:
    voice = str(load_studio_settings().get(voice_setting(engine), "")).strip().lower()
    return voice if voice in catalog.voice_choices(engine) else catalog.DEFAULT_VOICES[engine]


def validate_voice(engine: catalog.TtsId, voice: str) -> str:
    normalized = voice.strip().lower()
    if normalized not in catalog.voice_choices(engine):
        raise HTTPException(400, f"Unsupported voice '{voice}' for {catalog.TTS[engine]}.")
    return normalized


def set_default_voice(voice_id: str, engine: catalog.TtsId = "qwen3") -> str:
    normalized = validate_voice(engine, voice_id)
    with _SETTINGS_LOCK:
        settings = load_studio_settings()
        settings[voice_setting(engine)] = normalized
        _save_studio_settings(settings)
    return normalized


def get_default_audio_layers() -> dict[str, Any] | None:
    raw = load_studio_settings().get(AUDIO_LAYERS_SETTING)
    if not isinstance(raw, dict):
        return None
    try:
        return AudioLayerSettings.model_validate(raw).model_dump()
    except ValidationError:
        return None


def set_default_audio_layers(layer_settings: AudioLayerSettings) -> dict[str, Any]:
    normalized = layer_settings.model_dump()
    with _SETTINGS_LOCK:
        settings = load_studio_settings()
        settings[AUDIO_LAYERS_SETTING] = normalized
        _save_studio_settings(settings)
    return normalized


def clear_default_audio_layers() -> None:
    with _SETTINGS_LOCK:
        settings = load_studio_settings()
        if AUDIO_LAYERS_SETTING in settings:
            del settings[AUDIO_LAYERS_SETTING]
            _save_studio_settings(settings)


def _normalize_temperature(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    val = float(value)
    if not math.isfinite(val) or not (gen_mod.TEMPERATURE_MIN <= val <= gen_mod.TEMPERATURE_MAX):
        return None
    return round(val, 2)


def get_saved_temperature(target: TemperatureTarget) -> float | None:
    return _normalize_temperature(load_studio_settings().get(TEMPERATURE_SETTINGS[target]))


def get_saved_temperatures() -> dict[str, float | None]:
    return {
        "develop": get_saved_temperature("develop"),
        "generate": get_saved_temperature("generate"),
    }


def get_default_temperature(target: TemperatureTarget) -> float:
    saved = get_saved_temperature(target)
    return saved if saved is not None else gen_mod.DEFAULT_TEMPERATURE


def get_default_temperatures() -> dict[str, float]:
    return {
        "develop": get_default_temperature("develop"),
        "generate": get_default_temperature("generate"),
    }


def set_default_temperature(target: TemperatureTarget, temperature: float) -> dict[str, float]:
    norm = _normalize_temperature(temperature)
    if norm is None:
        raise HTTPException(
            400,
            f"Temperature must be between {gen_mod.TEMPERATURE_MIN:g} and {gen_mod.TEMPERATURE_MAX:g}.",
        )
    with _SETTINGS_LOCK:
        settings = load_studio_settings()
        settings[TEMPERATURE_SETTINGS[target]] = norm
        _save_studio_settings(settings)
    return get_default_temperatures()


def clear_default_temperature(target: TemperatureTarget) -> dict[str, float]:
    key = TEMPERATURE_SETTINGS[target]
    with _SETTINGS_LOCK:
        settings = load_studio_settings()
        if key in settings:
            del settings[key]
            _save_studio_settings(settings)
    return get_default_temperatures()


def voice_sample_path(voice_id: str, engine: catalog.TtsId = "qwen3",
                      exaggeration: float = 0.5, cfg_weight: float = 0.5) -> Path:
    if engine == "turbo":
        return VOICE_SAMPLES_DIR / engine / f"{voice_id}.mp3"
    if engine == "chatterbox":
        return VOICE_SAMPLES_DIR / engine / f"{voice_id}_{exaggeration}_{cfg_weight}.mp3"
    return VOICE_SAMPLES_DIR / f"{voice_id}.mp3"


def build_voices_payload(engine: catalog.TtsId = "qwen3") -> list[dict[str, Any]]:
    default_voice = get_default_voice(engine)
    return [
        {
            "id": vid, "name": name, "description": desc, "is_default": vid == default_voice,
            "sample_ready": voice_sample_path(vid, engine).is_file(),
            "sample_url": f"/api/voices/{vid}/sample" + (f"?tts={engine}" if engine != "qwen3" else ""),
        }
        for vid, (name, desc) in catalog.voice_choices(engine).items()
    ]


def legacy_voices(voices: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [v for v in voices if v["id"] in {"serena", "vivian", "sohee", "ono_anna"}]


def model_options() -> dict[str, Any]:
    return {
        "llms": [
            {
                "id": key, "name": name,
                "ready": catalog.LLAMA_SERVER.is_file() and all(path.is_file() for path in catalog.llm_files(key)),
                "quant": "UD-Q4_K_M" if key == "qwen4" else "Q4_K_M",
            }
            for key, name in catalog.LLMS.items()
        ],
        "tts_models": [
            {
                "id": key, "name": name, "voices": build_voices_payload(key),
                "ready": (find_spec("qwen_tts") is not None if key == "qwen3"
                          else catalog.chatterbox_installed(key) and not catalog.missing_chatterbox_files(key)),
            }
            for key, name in catalog.TTS.items()
        ],
    }


def save_reference(data: bytes, filename: str, tts: catalog.TtsId = "chatterbox") -> str:
    import io
    import soundfile as sf

    try:
        info = sf.info(io.BytesIO(data))
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(400, "Choose a valid WAV recording.") from exc
    if (info.format not in {"WAV", "WAVEX"} or info.channels not in (1, 2)
            or not 8000 <= info.samplerate <= 96000 or not 3 <= info.duration <= 30):
        raise HTTPException(400, "Choose a mono or stereo WAV lasting 3–30 seconds at 8–96 kHz.")
    if tts == "turbo" and info.duration <= 5:
        raise HTTPException(400, "Turbo needs a WAV longer than 5 seconds and up to 30 seconds.")
    stem = re.sub(r"[^\w -]", "", Path(filename).stem).strip()[:60] or "Voice"
    if Path(stem).is_reserved():
        stem = f"Voice {stem}"
    catalog.VOICE_DIR.mkdir(exist_ok=True)
    voice_id = catalog.reference_id(data)
    if voice_id in catalog.reference_voices():
        return voice_id
    target = catalog.VOICE_DIR / f"{stem}.wav"
    try:
        with target.open("xb") as f:
            f.write(data)
    except FileExistsError as exc:
        raise HTTPException(409, "That voice name is taken. Rename your WAV before importing it.") from exc
    return voice_id


INVALID_FILENAME_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')
RENDER_TOTAL_RE = re.compile(r"\|\s*(\d+)\s+cached,\s*(\d+)\s+to synthesize")
RENDER_TTS_CALL_RE = re.compile(r"\[TTS\s+(\d+)\]")


def sanitize_mp3_filename(raw_name: str) -> str:
    """Clean a user-supplied filename and guarantee a safe .mp3 extension."""
    cleaned = INVALID_FILENAME_CHARS_RE.sub("_", raw_name.strip())
    cleaned = cleaned.strip(" .")
    if not cleaned:
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        return f"session_{stamp}.mp3"
    if cleaned.lower().endswith(".mp3"):
        stem = cleaned[:-4].strip(" .")
        if not stem:
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            return f"session_{stamp}.mp3"
        return f"{stem}.mp3"
    return f"{cleaned}.mp3"


def export_name(filename: str, output_dir: str) -> tuple[Path, str, bool]:
    directory = Path(output_dir.strip() or DEFAULT_OUTPUT_DIR).resolve()
    requested = Path(sanitize_mp3_filename(filename)).stem
    stem = available_stem(requested, SCRIPTS_DIR, directory)
    return directory, stem, stem != requested


def compute_script_stats(script_text: str) -> dict[str, Any]:
    """Return spoken line count, word count, explicit pause seconds, and rough duration estimate."""
    spoken_lines = 0
    spoken_words = 0
    explicit_pauses = 0.0
    for raw in script_text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        m_pause = lint_mod.PAUSE_RE.match(line)
        if m_pause:
            val = min(max(float(m_pause.group(1)), lint_mod.PAUSE_MIN), lint_mod.PAUSE_MAX)
            explicit_pauses += val
            continue
        if (
            lint_mod.STYLE_RE.match(line)
            or lint_mod.SPEED_RE.match(line)
            or lint_mod.VOICE_RE.match(line)
        ):
            continue
        spoken_lines += 1
        spoken_words += len(line.split())

    # Rough spoken pace for hypnosis (~110 wpm -> ~0.55s/word) + pauses + inter-line gaps
    est_seconds = round(spoken_words * 0.55 + explicit_pauses + max(0, spoken_lines - 1) * 0.6, 1)
    return {
        "spoken_lines": spoken_lines,
        "spoken_words": spoken_words,
        "explicit_pauses_s": round(explicit_pauses, 1),
        "estimated_duration_s": est_seconds,
    }


def try_parse_structured_brief(prompt_text: str) -> gen_mod.SessionBrief | None:
    """Return a SessionBrief if prompt_text uses structured Markdown headings, else None."""
    has_sections_heading = bool(re.search(r"^##\s+sections?\b", prompt_text, re.IGNORECASE | re.MULTILINE))
    has_h3 = bool(re.search(r"^###\s+\S", prompt_text, re.MULTILINE))
    h2_count = len(re.findall(r"^##\s+\S", prompt_text, re.MULTILINE))
    if not ((has_sections_heading and has_h3) or h2_count >= 2):
        return None

    try:
        return gen_mod.parse_brief_text(prompt_text)
    except ValueError:
        return None


def sanitize_prompt_stem(raw_name: str) -> str:
    """Clean a user-supplied saved-prompt name into a safe filename stem."""
    cleaned = INVALID_FILENAME_CHARS_RE.sub("_", raw_name.strip())
    if cleaned.lower().endswith(".json"):
        cleaned = cleaned[:-5]
    cleaned = cleaned.strip(" .")
    if not cleaned or ".." in cleaned:
        raise HTTPException(status_code=400, detail="Prompt name cannot be empty.")
    return cleaned


def sanitize_brief_stem(raw_name: str) -> str:
    """Clean a user-supplied brief template name into a safe local .md filename stem."""
    cleaned = INVALID_FILENAME_CHARS_RE.sub("_", raw_name.strip())
    if cleaned.lower().endswith(".md"):
        cleaned = cleaned[:-3]
    cleaned = cleaned.strip(" .")
    if not cleaned or ".." in cleaned:
        raise HTTPException(status_code=400, detail="Template name cannot be empty.")
    if len(cleaned) > 120:
        raise HTTPException(status_code=400, detail="Template name must be 120 characters or fewer.")
    if Path(cleaned).is_reserved():
        raise HTTPException(status_code=400, detail="Choose a different template name.")
    return cleaned


def _validate_brief_filename(filename: str) -> str:
    if (
        not filename
        or Path(filename).name != filename
        or ".." in filename
        or INVALID_FILENAME_CHARS_RE.search(filename)
        or not filename.lower().endswith(".md")
    ):
        raise HTTPException(status_code=400, detail="Invalid template filename.")
    stem = filename[:-3].strip(" .")
    if not stem or stem != filename[:-3] or Path(stem).is_reserved():
        raise HTTPException(status_code=400, detail="Invalid template filename.")
    return filename


def _brief_entries_by_lower() -> tuple[dict[str, Path], dict[str, Path]]:
    examples: dict[str, Path] = {}
    if EXAMPLES_DIR.exists():
        for path in EXAMPLES_DIR.glob("*.md"):
            if path.is_file() and not path.is_symlink():
                examples[path.name.lower()] = path
    locals_: dict[str, Path] = {}
    if BRIEFS_DIR.exists():
        for path in BRIEFS_DIR.glob("*.md"):
            if path.is_file() and not path.is_symlink():
                locals_[path.name.lower()] = path
    return examples, locals_


def _brief_metadata(filename: str, path: Path, *, is_example: bool, has_local: bool) -> dict[str, Any]:
    is_overridden = is_example and has_local
    source = "override" if is_overridden else ("local" if has_local else "example")
    try:
        style = gen_mod.parse_brief_style(path)
    except OSError:
        style = None
    return {
        "filename": filename,
        "stem": Path(filename).stem,
        "size_bytes": path.stat().st_size,
        "style": style,
        "is_example": is_example,
        "has_local": has_local,
        "is_overridden": is_overridden,
        "source": source,
    }


def list_briefs() -> list[dict[str, Any]]:
    """Return merged shipped examples and local briefs with origin metadata."""
    examples, locals_ = _brief_entries_by_lower()
    items: list[dict[str, Any]] = []
    for key in sorted(examples.keys() | locals_.keys()):
        ex = examples.get(key)
        loc = locals_.get(key)
        active = loc or ex
        assert active is not None
        canonical = ex.name if ex is not None else active.name
        items.append(_brief_metadata(canonical, active, is_example=ex is not None, has_local=loc is not None))
    return items


def _write_local_brief(filename: str, content: str) -> Path:
    """Atomically write a brief strictly inside gitignored BRIEFS_DIR (never EXAMPLES_DIR)."""
    if not content.strip():
        raise HTTPException(status_code=400, detail="Template content cannot be empty.")
    BRIEFS_DIR.mkdir(parents=True, exist_ok=True)
    root = BRIEFS_DIR.resolve()
    if EXAMPLES_DIR.exists() and root == EXAMPLES_DIR.resolve():
        raise HTTPException(status_code=500, detail="Invalid briefs storage directory.")
    raw_target = BRIEFS_DIR / filename
    if raw_target.is_symlink():
        raise HTTPException(status_code=400, detail="Invalid template path.")
    target = raw_target.resolve()
    try:
        target.relative_to(root)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid template path.") from exc
    if target.parent != root:
        raise HTTPException(status_code=400, detail="Invalid template path.")

    normalized = content.replace("\r\n", "\n").rstrip() + "\n"
    tmp_path = root / f".{target.stem}.{uuid.uuid4().hex[:8]}.tmp"
    try:
        tmp_path.write_text(normalized, encoding="utf-8")
        tmp_path.replace(target)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise
    return target


def _normalize_saved_prompt_payload(path: Path, data: dict[str, Any]) -> dict[str, Any]:
    style = str(data.get("style", DEFAULT_SESSION_STYLE)).strip().lower()
    if style not in SESSION_STYLE_IDS:
        style = DEFAULT_SESSION_STYLE
    mode = str(data.get("mode", "auto")).strip().lower()
    if mode not in ("auto", "freeform", "brief"):
        mode = "auto"
    try:
        max_tokens = int(data.get("max_tokens", 3072))
    except (TypeError, ValueError):
        max_tokens = 3072
    max_tokens = max(256, min(16384, max_tokens))
    raw_length = data.get("length")
    try:
        length_key, _ = gen_mod.resolve_length_preset(
            length=str(raw_length) if raw_length else None,
            max_tokens=max_tokens,
        )
    except ValueError:
        length_key, _ = gen_mod.resolve_length_preset(max_tokens=max_tokens)
    legacy_chain = bool(data.get("no_intro_outro", False))
    try:
        parts = gen_mod.resolve_parts(data.get("parts"), legacy_chain)
    except ValueError:
        parts = gen_mod.resolve_parts(no_intro_outro=legacy_chain)
    name = str(data.get("name") or path.stem).strip() or path.stem
    updated_at = str(data.get("updated_at") or "").strip()
    if not updated_at:
        updated_at = datetime.fromtimestamp(path.stat().st_mtime).isoformat(timespec="seconds")
    prompt_text = str(data.get("prompt") or "")
    return {
        "filename": path.name,
        "stem": path.stem,
        "name": name,
        "prompt": prompt_text,
        "style": style,
        "mode": mode,
        "max_tokens": max_tokens,
        "length": length_key,
        "parts": parts,
        "no_intro_outro": parts == ["main"],
        "updated_at": updated_at,
    }


def list_saved_prompts() -> list[dict[str, Any]]:
    """Return metadata for user-saved prompts sorted most-recent first."""
    if not SAVED_PROMPTS_DIR.exists():
        return []
    items: list[dict[str, Any]] = []
    for path in SAVED_PROMPTS_DIR.glob("*.json"):
        if not path.is_file():
            continue
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(raw, dict):
            continue
        norm = _normalize_saved_prompt_payload(path, raw)
        items.append(
            {
                "filename": norm["filename"],
                "stem": norm["stem"],
                "name": norm["name"],
                "style": norm["style"],
                "mode": norm["mode"],
                "max_tokens": norm["max_tokens"],
                "length": norm["length"],
                "parts": norm["parts"],
                "no_intro_outro": norm["no_intro_outro"],
                "updated_at": norm["updated_at"],
            }
        )
    items.sort(key=lambda it: it["name"].lower())
    items.sort(key=lambda it: it["updated_at"], reverse=True)
    return items


def list_files_sorted(directory: Path, suffix: str) -> list[dict[str, Any]]:
    # Local files take precedence over the shipped examples.
    paths = {p.name: p for root in (EXAMPLES_DIR, directory) for p in root.glob(f"*{suffix}")}
    items = []
    for path in sorted(paths.values(), key=lambda p: p.name.lower()):
        if path.is_file():
            items.append(
                {
                    "filename": path.name,
                    "stem": path.stem,
                    "size_bytes": path.stat().st_size,
                }
            )
    return items


def resolve_safe_child(directory: Path, filename: str, *, example_suffix: str | None = None) -> Path:
    """Resolve a filename inside directory, rejecting path traversal."""
    if not filename or Path(filename).name != filename or ".." in filename:
        raise HTTPException(status_code=400, detail="Invalid filename.")
    target = (directory / filename).resolve()
    root = directory.resolve()
    try:
        target.relative_to(root)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid file path.") from exc
    if not target.is_file():
        if example_suffix and target.suffix.lower() == example_suffix:
            return resolve_safe_child(EXAMPLES_DIR, filename)
        raise HTTPException(status_code=404, detail=f"File not found: {filename}")
    return target


def strip_thought_tags(text: str) -> str:
    text = re.sub(r"<\|thought\|>.*?<\|/thought\|>", "", text, flags=re.DOTALL)
    text = re.sub(r"<thought>.*?</thought>", "", text, flags=re.DOTALL)
    return re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip()


def stream_chat_completion(
    base_url: str,
    system_prompt: str,
    user_prompt: str,
    max_tokens: int | None,
    cancel_event: threading.Event,
    on_token: Any,
    enable_thinking: bool = False,
    response_schema: dict[str, Any] | None = None,
    temperature: float | None = None,
) -> tuple[str, int, float]:
    """Stream one completion from llama-server with loop guard and cancellation."""
    url = f"{base_url.rstrip('/')}/v1/chat/completions"
    sampling = dict(gen_mod.SAMPLING_PARAMS)
    if temperature is not None:
        sampling["temperature"] = round(float(temperature), 2)
    payload: dict[str, Any] = {
        "model": "local",
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "stream": True,
        **sampling,
    }
    if max_tokens is not None:
        payload["max_tokens"] = max_tokens
    if not enable_thinking:
        payload["chat_template_kwargs"] = {"enable_thinking": False, "reasoning_effort": "off"}
    if response_schema is not None:
        payload["response_format"] = {"type": "json_schema", "json_schema": {
            "name": "writing_result", "schema": response_schema,
        }}

    t0 = time.monotonic()
    collected: list[str] = []
    chunk_count = 0

    with requests.post(url, json=payload, stream=True, timeout=(15, 600)) as resp:
        resp.raise_for_status()
        # SSE is UTF-8 even when requests defaults text/event-stream to Latin-1.
        resp.encoding = "utf-8"
        for raw_line in resp.iter_lines(decode_unicode=True):
            if cancel_event.is_set():
                raise InterruptedError("Generation cancelled by user.")
            if not raw_line or not raw_line.startswith("data:"):
                continue
            data_str = raw_line[5:].strip()
            if data_str == "[DONE]":
                break
            try:
                event = json.loads(data_str)
            except json.JSONDecodeError:
                continue

            choices = event.get("choices") or []
            if not choices:
                continue
            delta = choices[0].get("delta") or {}
            piece = delta.get("content")
            if not piece:
                continue

            collected.append(piece)
            chunk_count += 1
            on_token(piece)

            current_text = "".join(collected)
            is_loop, distinct = gen_mod.check_loop_guard(current_text)
            if is_loop:
                raise ValueError(
                    f"Loop guard triggered: last {gen_mod.LOOP_WINDOW_WORDS} words had only "
                    f"{distinct} distinct words (< {gen_mod.LOOP_MIN_DISTINCT})."
                )

    elapsed = time.monotonic() - t0
    final_text = strip_thought_tags("".join(collected))
    if not final_text:
        raise ValueError("Model returned an empty response.")
    return final_text, chunk_count, elapsed


@dataclass
class JobState:
    id: str
    kind: Literal["generate", "render"]
    status: Literal["running", "done", "error", "cancelled"] = "running"
    stage: str = "Starting..."
    progress: float | None = None
    result: dict[str, Any] | None = None
    error: str | None = None
    cancel_event: threading.Event = field(default_factory=threading.Event)
    events: list[dict[str, Any]] = field(default_factory=list)
    subscribers: list[queue.Queue[dict[str, Any] | None]] = field(default_factory=list)
    lock: threading.Lock = field(default_factory=threading.Lock)
    subprocess: subprocess.Popen[str] | None = None
    publishing: bool = False

    def emit(self, event_type: str, data: dict[str, Any]) -> None:
        evt = {"type": event_type, "data": data}
        with self.lock:
            self.events.append(evt)
            for sub in list(self.subscribers):
                sub.put(evt)

    def finish(
        self,
        status: Literal["done", "error", "cancelled"],
        result: dict[str, Any] | None = None,
        error: str | None = None,
    ) -> None:
        with self.lock:
            self.status = status
            self.result = result
            self.error = error
            final_evt = {
                "type": status,
                "data": {"result": result, "error": error},
            }
            self.events.append(final_evt)
            for sub in list(self.subscribers):
                sub.put(final_evt)
                sub.put(None)

    def subscribe(self) -> tuple[list[dict[str, Any]], queue.Queue[dict[str, Any] | None], bool]:
        q: queue.Queue[dict[str, Any] | None] = queue.Queue()
        with self.lock:
            backlog = list(self.events)
            done = self.status != "running"
            if not done:
                self.subscribers.append(q)
        return backlog, q, done

    def unsubscribe(self, q: queue.Queue[dict[str, Any] | None]) -> None:
        with self.lock:
            if q in self.subscribers:
                self.subscribers.remove(q)


def preview_passage(req: PreviewRequest) -> str:
    """Keep delivery tags from before the selection, without earlier speech or pauses."""
    import render

    lines = req.script.replace("\r\n", "\n").split("\n")
    if not req.first_line <= req.last_line <= len(lines):
        raise HTTPException(400, "Select a valid range of script lines.")
    prefix = "\n".join(lines[:req.first_line - 1])
    if req.auto_lint:
        # Match the full render even when an earlier line contains inline tags.
        prefix = lint_mod.lint_script(prefix, style="classic")[0]
    tags = [line for line in prefix.splitlines()
            if any(pattern.match(line.strip()) for pattern in (render.VOICE_RE, render.STYLE_RE, render.SPEED_RE))]
    passage = "\n".join([*tags, *lines[req.first_line - 1:req.last_line]])
    if req.auto_lint:
        # A partial passage may stop before a marker's actual pause target.
        passage = lint_mod.lint_script(passage, style="classic")[0]
    if not any(isinstance(ev, render.SayEvent) for ev in render.parse_lines(passage.splitlines(), req.voice)):
        raise HTTPException(400, "Select at least one spoken line to preview.")
    return passage


def prepare_script(req: RenderRequest):
    """Use exactly the same spoken text for change previews and rendering."""
    script = req.script.strip()
    if not script:
        raise ValueError("Script is empty. Generate or enter a script before rendering.")
    fixes, warnings, errors = [], [], []
    if req.auto_lint:
        script, fixes, warnings, errors = lint_mod.lint_script(script)
        if errors:
            raise ValueError("Lint found blocking errors: " + "; ".join(errors))
    return script, {"fixes": fixes, "warnings": warnings, "errors": errors, "applied": req.auto_lint}


@dataclass
class SessionUpdate:
    script: str
    lint: dict[str, Any]
    summary: dict[str, int]
    kept: dict[int, list[ReviewTake]]
    variants: dict[int, str]
    retimed: set[int]
    dismissed: dict[int, list[str]] = field(default_factory=dict)

    def worker_plan(self):
        import render

        memo, expected, retime = {}, {}, {}
        for i, rows in self.kept.items():
            chosen = next(row for row in rows if row.take == self.variants.get(i, ""))
            required = rows if i in self.retimed else [chosen]
            for row in required:
                problem = row.problem(render.CACHE_DIR, memo)
                if problem:
                    raise ValueError(f"Line {row.line_no} · {problem}. Check the takes in the saved review.")
            expected[i] = {"key": chosen.raw_key, "clip": None if i in self.retimed else chosen.clip}
            if i in self.retimed:
                retime[i] = {row.take: row.raw_key for row in rows if row is not chosen}
        return {"keep": expected, "retime": retime}


def plan_update(review: AudioReview, req: RenderRequest) -> SessionUpdate:
    import render

    script, lint = prepare_script(req)
    lines = [e for e in render.parse_lines(script.splitlines(), req.voice) if isinstance(e, render.SayEvent)]
    if not lines:
        raise ValueError("The script has no spoken lines.")
    keys, missing, _ = render.synthesis_plan(lines, req.tts, render.DEFAULT_MODEL_ID, req.voice,
                                             req.exaggeration, req.cfg_weight)
    originals = [rows[0] for rows in review.takes.values()]
    matches, summary = align_recordings(
        [row.raw_key for row in originals], keys,
        old_source=(review.request.script, [row.line_no for row in originals]),
        new_source=(script, [line.line_no for line in lines]),
    )
    kept = {i: review.takes[old] for i, old in matches.items()}
    variants = {i: review.selected[old] for i, old in matches.items() if review.selected.get(old)}
    retimed = {i for i, rows in kept.items() if lines[i - 1].speed != rows[0].speed}
    dismissed = {
        i: list(review.dismissed[old])
        for i, old in matches.items()
        if i not in retimed and review.dismissed.get(old)
    }
    # A new occurrence can also hit the shared cache. Only distinct misses need speech.
    new_keys = {key for i, key in enumerate(keys, 1) if i not in kept}
    summary["generate"] = sum(keys[i] in new_keys for i in missing)
    return SessionUpdate(script, lint, summary, kept, variants, retimed, dismissed)


class PipelineManager:
    """Owns llama-server lifecycle, active job coordination, and rendered MP3 registry."""

    def __init__(self, llm_port: int = 8080, ngl: int | None = None, tts_idle_seconds: int = 300) -> None:
        self.preferences = prefs.PreferenceStore()
        self.speech = SpeechWorker(tts_idle_seconds)
        self._llama_profile = "balanced"
        self.llm_port = llm_port
        self.ngl = ngl
        self.llm_base_url = f"http://127.0.0.1:{llm_port}"
        self._lock = threading.RLock()
        self._sampling = False
        self._llama_proc: subprocess.Popen[bytes] | None = None
        self._active_job_id: str | None = None
        self._jobs: dict[str, JobState] = {}
        self._audio_tokens: dict[str, Path] = {}
        self._tokens_by_path: dict[Path, str] = {}
        self._reviews: dict[str, AudioReview] = {}
        self._preview: tuple[str, bytes] | None = None
        self._transition_preview: tuple[str, bytes] | None = None

    def get_vram(self) -> dict[str, int] | None:
        vram = session_mod.query_vram_mib()
        if not vram:
            return None
        used, total = vram
        return {"used_mib": used, "total_mib": total, "free_mib": total - used}

    def is_llm_running(self) -> bool:
        return session_mod.is_server_healthy(self.llm_base_url)

    def owns_llm(self) -> bool:
        with self._lock:
            return self._llama_proc is not None and self._llama_proc.poll() is None

    def get_active_job(self) -> JobState | None:
        with self._lock:
            if self._active_job_id is None:
                return None
            job = self._jobs.get(self._active_job_id)
            if job is not None and job.status == "running":
                return job
            self._active_job_id = None
            return None

    def get_job(self, job_id: str) -> JobState | None:
        with self._lock:
            return self._jobs.get(job_id)

    def register_audio(self, mp3_path: Path) -> str:
        path = mp3_path.resolve()
        with self._lock:
            if path not in self._tokens_by_path:
                token = uuid.uuid4().hex
                self._audio_tokens[token] = path
                self._tokens_by_path[path] = token
            return self._tokens_by_path[path]

    def resolve_audio(self, token: str) -> Path | None:
        with self._lock:
            return self._audio_tokens.get(token)

    def _acquire_job(self, kind: Literal["generate", "render"]) -> JobState:
        with self._lock:
            if self._sampling:
                raise HTTPException(409, "Wait for the voice preview to finish generating.")
            if self._active_job_id is not None:
                cur = self._jobs.get(self._active_job_id)
                if cur is not None and cur.status == "running":
                    raise HTTPException(
                        status_code=409,
                        detail=f"Another {cur.kind} job is currently running. Please wait or cancel it first.",
                    )
            job = JobState(id=uuid.uuid4().hex, kind=kind)
            self._jobs[job.id] = job
            self._active_job_id = job.id
            return job

    def _release_job(self, job: JobState) -> None:
        with self._lock:
            if self._active_job_id == job.id:
                self._active_job_id = None

    def ensure_llama_running(self, job: JobState, llm: catalog.LlmId = catalog.DEFAULT_LLM,
                             profile: catalog.Profile = "balanced") -> None:
        if profile == "background":
            self.speech.stop()
        else:
            self.speech.park()
        name = catalog.LLMS[llm]
        if self.is_llm_running():
            if (session_mod.identify_llm(self.llm_base_url) == llm
                    and (not self.owns_llm() or self._llama_profile == profile)):
                job.stage = f"Using loaded {name}"
                job.emit("status", {"stage": job.stage})
                return
            self.stop_llama()
        elif self._llama_proc is not None:
            self.stop_llama()

        job.stage = f"Loading {name} into GPU and system memory…"
        job.emit("status", {"stage": job.stage})
        proc, log_path = session_mod.start_llama_server(port=self.llm_port, ngl=self.ngl, llm=llm, profile=profile)
        with self._lock:
            self._llama_proc = proc
            self._llama_profile = profile

        try:
            deadline = time.monotonic() + 240.0
            while time.monotonic() < deadline:
                if job.cancel_event.is_set():
                    raise InterruptedError("Generation cancelled while loading the text model.")
                if proc.poll() is not None:
                    raise RuntimeError(f"Could not load {name}. Check {log_path}.")
                if self.is_llm_running() and session_mod.identify_llm(self.llm_base_url) == llm:
                    job.stage = f"{name} ready"
                    job.emit("status", {"stage": job.stage})
                    return
                time.sleep(1.0)
            raise RuntimeError(f"Timed out loading {name}. Check {log_path}.")
        except Exception:
            self.stop_llama()
            raise

    def stop_llama(self) -> dict[str, int] | None:
        with self._lock:
            proc = self._llama_proc
            self._llama_proc = None
        if proc is not None and proc.poll() is None:
            session_mod.stop_llama_server(proc)
        elif self.is_llm_running():
            raise HTTPException(409, f"Stop the external server at {self.llm_base_url} first. Studio can only unload its own model.")
        return self.get_vram()

    def start_generate_job(self, req: WritingJob) -> JobState:
        job = self._acquire_job("generate")
        thread = threading.Thread(target=self._run_generate, args=(job, req), daemon=True)
        thread.start()
        return job

    def _run_generate(self, job: JobState, req: WritingJob) -> None:
        try:
            fixed_only = req.style == "rescripting" and isinstance(req, GenerateRequest) and "main" not in req.parts
            if not fixed_only:
                self.ensure_llama_running(job, req.llm, req.profile)
                job.emit("status", {"vram": self.get_vram(), "loaded_llm": req.llm, "llm_managed": self.owns_llm(),
                                    "parked_tts": self.speech.engine if self.speech.parked else None})
            if isinstance(req, ScriptReviewRequest):
                result = self._review_script(job, req)
                job.stage = "Writing review complete"
                job.progress = 1.0
                job.finish("done", result=result)
                return

            length_key, _ = gen_mod.resolve_length_preset(
                length=req.length,
                max_tokens=req.max_tokens,
            )

            target = "develop" if isinstance(req, DevelopPromptRequest) else "generate"
            temp = round(req.temperature, 2) if req.temperature is not None else get_default_temperature(target)
            warning = None
            if req.style == "rescripting":
                raw_script, warning = self._rescript(job, req, temp)
                if isinstance(req, DevelopPromptRequest):
                    job.finish("done", result={"prompt": raw_script, "llm": req.llm,
                                               "structured": True, "temperature": temp})
                    return
                mode_used = "rescripting"
            elif isinstance(req, DevelopPromptRequest):
                structured = req.mode == "brief" or (
                    req.mode == "auto" and try_parse_structured_brief(req.prompt) is not None
                )
                system, user = gen_mod.build_development_prompts(
                    req.prompt, req.directions, req.style, length_key, req.no_intro_outro, structured,
                    parts=req.parts, expansion=req.expansion,
                )
                job.stage = "Developing prompt…"
                job.emit("status", {"stage": job.stage, "log": f"Developing prompt (temperature {temp:.2f})..."})
                dev_max_tokens = 2048 if structured else (None if req.expansion == "unlimited" else 1024)
                draft = self._stream_draft(job, req.personalize(system), user, dev_max_tokens, temperature=temp)
                if structured and try_parse_structured_brief(draft) is None:
                    raise ValueError("The model returned an invalid Markdown brief. Try again or choose Freeform.")
                job.stage = "Prompt ready"
                job.progress = 1.0
                job.finish("done", result={"prompt": draft, "llm": req.llm, "structured": structured, "temperature": temp})
                return

            elif isinstance(req, ReviseScriptRequest):
                job.stage = "Revising script…"
                job.emit("status", {"stage": job.stage, "log": f"Revising script (temperature {temp:.2f})..."})
                user = gen_mod.build_revision_prompt(req.script, req.directions, req.no_intro_outro, req.parts, req.style)
                # A loaded script can be much longer than the current session preset.
                raw_script = self._stream_draft(job, req.personalize(req.system_prompt), user, 8192, temperature=temp)
                mode_used = "revision"
            else:
                raw_script, mode_used = self._generate_from_prompt(job, req, length_key, temperature=temp)

            final_script = raw_script.strip() + "\n"
            lint_info: dict[str, Any] = {"fixes": [], "warnings": [], "errors": [], "applied": False}
            if req.auto_lint:
                job.stage = "Linting generated script..."
                job.emit("status", {"stage": job.stage, "log": "Running lint auto-fix on generated script..."})
                fixed, fixes, warnings, errors = lint_mod.lint_script(final_script, style=req.style)
                final_script = fixed
                lint_info = {
                    "fixes": fixes,
                    "warnings": warnings,
                    "errors": errors,
                    "applied": True,
                }

            if warning:
                lint_info["warnings"].append(warning)
            if job.cancel_event.is_set():
                raise InterruptedError("Generation cancelled by user.")
            stats = compute_script_stats(final_script)
            job.stage = "Generation complete"
            job.progress = 1.0
            job.finish(
                "done",
                result={
                    "llm": req.llm,
                    "script": final_script,
                    "mode_used": mode_used,
                    "length_used": length_key,
                    "temperature": temp,
                    "parts": req.parts,
                    "no_intro_outro": req.no_intro_outro,
                    "lint": lint_info,
                    "stats": stats,
                    "vram": self.get_vram(),
                },
            )
        except InterruptedError as exc:
            job.finish("cancelled", error=str(exc))
        except Exception as exc:
            job.finish("error", error=str(exc))
        finally:
            self._release_job(job)

    def _rescript(self, job: JobState, req: GenerateRequest | DevelopPromptRequest | ReviseScriptRequest,
                  temperature: float) -> tuple[str, str | None]:
        def complete(system: str, user: str, schema: dict | None = None) -> str:
            job.stage = "Writing the imagined response…"
            job.emit("status", {"stage": job.stage})
            text, _, _ = stream_chat_completion(
                base_url=self.llm_base_url, system_prompt=req.personalize(system), user_prompt=user,
                max_tokens=256, cancel_event=job.cancel_event, on_token=lambda _: None, temperature=temperature,
                response_schema=schema,
            )
            if job.cancel_event.is_set():
                raise InterruptedError("Generation cancelled by user.")
            return text

        if isinstance(req, ReviseScriptRequest):
            return rescripting.revise(req.script, req.directions, complete), None
        develop = isinstance(req, DevelopPromptRequest)
        plan = rescripting.parse(req.prompt, main=develop or "main" in req.parts, develop=develop)
        if develop:
            user = f"Need: {plan.need}\n{plan.model_input()}\nDirections: {req.directions}"
            return plan.with_response(rescripting.draft_actions(complete, user)), None
        draft = complete(req.system_prompt, plan.model_input()) if "main" in req.parts else ""
        script, warning = rescripting.compose(plan, req.parts, draft)
        if req.directions:
            script = rescripting.revise(script, req.directions, complete)
        return script, warning

    def _review_script(self, job: JobState, req: ScriptReviewRequest) -> dict[str, Any]:
        target = req.regenerate
        job.stage = f"Finding another wording for line {target.line}…" if target else "Reviewing the writing…"
        job.emit("status", {"stage": job.stage})
        script = req.script
        if req.style == "rescripting":
            # Keep review suggestions away from the original cue and framing.
            lines = script.split("\n")
            editable = set(rescripting.spoken_indices(lines, rescripting.RESPONSE))
            if not editable or (target and target.line - 1 not in editable):
                raise ValueError("Select a script with a Rescripting imagined response to review.")
            script = "\n".join(line if i in editable else "" for i, line in enumerate(lines))
        system, user = script_review.prompts(script, req.style, req.parts, target)
        schema = script_review.Alternative if target else script_review.Report
        text, _, _ = stream_chat_completion(
            base_url=self.llm_base_url, system_prompt=req.personalize(system), user_prompt=user,
            max_tokens=512 if target else 3072, cancel_event=job.cancel_event,
            on_token=lambda _: None, response_schema=schema.model_json_schema(),
        )
        if job.cancel_event.is_set():
            raise InterruptedError("Writing review cancelled.")
        return script_review.read_result(text, script, target)

    def _generate_from_prompt(
        self,
        job: JobState,
        req: GenerateRequest,
        length_key: str,
        temperature: float | None = None,
    ) -> tuple[str, str]:
        brief = None if req.mode == "freeform" else try_parse_structured_brief(req.prompt)
        if brief is not None:
            # Older API calls without a part selection keep the supplied brief as written.
            selected = req.parts if "parts" in req.model_fields_set else None
            scaled = gen_mod.apply_brief_options(brief, length_key=length_key, parts=selected)
            return self._generate_from_brief(job, req, scaled, temperature=temperature), "brief"
        if req.mode == "brief":
            raise ValueError(
                "Brief mode requires '## Sections' with '### <section>' headings (or multiple '## ' sections). "
                "Switch to Auto or Freeform mode for plain prompts."
            )
        if length_key in gen_mod.MULTI_SECTION_LENGTHS:
            return self._generate_long_freeform(job, req, length_key=length_key, temperature=temperature), "freeform"
        return self._generate_freeform(job, req, length_key=length_key, temperature=temperature), "freeform"

    def _generate_freeform(
        self,
        job: JobState,
        req: GenerateRequest,
        length_key: str = "standard",
        temperature: float | None = None,
    ) -> str:
        _, preset = gen_mod.resolve_length_preset(length=length_key)
        job.stage = f"Generating {preset['label'].lower()} script..."
        job.progress = None
        temp_note = f", temp {temperature:.2f}" if temperature is not None else ""
        job.emit(
            "status",
            {
                "stage": job.stage,
                "log": f"Streaming response from {catalog.LLMS[req.llm]} ({preset['label'].lower()} freeform, {' + '.join(req.parts)}, target ~{preset['target_words']} words{temp_note})...",
            },
        )

        user_prompt = gen_mod.build_freeform_user_prompt(
            prompt=req.prompt,
            style=req.style,
            length_key=length_key,
            parts=req.parts,
        )
        return self._stream_draft(
            job, req.personalize(req.system_prompt), gen_mod.with_directions(user_prompt, req.directions), req.max_tokens,
            expected_parts=req.parts if "parts" in req.model_fields_set else None,
            temperature=temperature,
        )

    def _stream_draft(self, job: JobState, system: str, user: str, max_tokens: int | None,
                      expected_parts: list[gen_mod.SessionPart] | None = None,
                      temperature: float | None = None) -> str:
        last_err: Exception | None = None

        for attempt in range(1, gen_mod.MAX_RETRIES + 2):
            if attempt > 1:
                job.emit("reset_stream", {"reason": f"Retry {attempt}/{gen_mod.MAX_RETRIES + 1}..."})
                job.emit(
                    "status",
                    {
                        "stage": f"Retrying generation (attempt {attempt})...",
                        "log": f"Attempt {attempt}/{gen_mod.MAX_RETRIES + 1} after: {last_err}",
                    },
                )
            try:
                text, chunks, elapsed = stream_chat_completion(
                    base_url=self.llm_base_url,
                    system_prompt=system.strip(),
                    user_prompt=user,
                    max_tokens=max_tokens,
                    cancel_event=job.cancel_event,
                    on_token=lambda tok: job.emit("token", {"text": tok}),
                    temperature=temperature,
                )
                if job.cancel_event.is_set():
                    raise InterruptedError("Generation cancelled by user.")
                if expected_parts:
                    gen_mod.check_script_parts(text, expected_parts)
                    if len(expected_parts) == 1 and not text.lstrip().startswith("#"):
                        text = f"# {expected_parts[0]}\n{text}"
                tps = chunks / elapsed if elapsed > 0 else 0.0
                job.emit(
                    "status",
                    {
                        "stage": "Draft generated",
                        "log": f"Generated {chunks} chunks in {elapsed:.1f}s ({tps:.1f} tok/s).",
                    },
                )
                return text
            except InterruptedError:
                raise
            except (ValueError, requests.RequestException) as exc:
                last_err = exc
                if isinstance(exc, requests.RequestException):
                    time.sleep(1.5)

        raise RuntimeError(f"Generation failed after {gen_mod.MAX_RETRIES + 1} attempts: {last_err}")

    def _generate_long_freeform(
        self,
        job: JobState,
        req: GenerateRequest,
        length_key: str = "long",
        temperature: float | None = None,
    ) -> str:
        """Expand a freeform prompt into a multi-section plan (~1150 long / ~2900 extended words) and stream section-by-section."""
        key, preset = gen_mod.resolve_length_preset(length=length_key)
        label = preset["label"].lower()
        planner_tokens = 2048 if key == "extended" else 1024
        min_sections = 6 if key == "extended" else 3
        job.stage = f"Planning {label} session structure..."
        job.progress = 0.03
        temp_note = f", temp {temperature:.2f}" if temperature is not None else ""
        job.emit(
            "status",
            {
                "stage": job.stage,
                "progress": job.progress,
                "log": f"Expanding prompt into a multi-section {label}-session plan ({req.style}, {' + '.join(req.parts)}{temp_note})...",
            },
        )

        planner_sys, planner_user = gen_mod.build_long_outline_prompts(
            prompt=req.prompt,
            style=req.style,
            parts=req.parts,
            length_key=key,
        )
        planned_brief: gen_mod.SessionBrief | None = None
        try:
            outline_text, _, elapsed = stream_chat_completion(
                base_url=self.llm_base_url,
                system_prompt=req.personalize(planner_sys),
                user_prompt=gen_mod.with_directions(planner_user, req.directions),
                max_tokens=planner_tokens,
                cancel_event=job.cancel_event,
                on_token=lambda _tok: None,
                temperature=temperature,
            )
            parsed = try_parse_structured_brief(outline_text)
            if parsed is not None and len(parsed.sections) >= min_sections:
                planned_brief = gen_mod.apply_brief_options(
                    parsed,
                    length_key="standard",
                    parts=req.parts,
                )
                if key == "extended":
                    planned_brief = gen_mod.scale_brief_to_target(
                        planned_brief,
                        int(preset["target_words"]),
                        split_oversized=True,
                    )
                job.emit(
                    "status",
                    {
                        "stage": f"Planned {len(planned_brief.sections)} sections",
                        "log": f"Planned '{planned_brief.title}' ({len(planned_brief.sections)} sections) in {elapsed:.1f}s.",
                    },
                )
        except InterruptedError:
            raise
        except Exception as exc:
            job.emit(
                "status",
                {
                    "stage": f"Using fallback {label}-session plan...",
                    "log": f"Outline planner fallback ({exc}); using structured template.",
                },
            )

        if planned_brief is None:
            planned_brief = gen_mod.build_fallback_long_brief(
                prompt=req.prompt,
                style=req.style,
                parts=req.parts,
                length_key=key,
            )

        return self._generate_from_brief(job, req, planned_brief, temperature=temperature)

    def _generate_from_brief(
        self,
        job: JobState,
        req: GenerateRequest,
        brief: gen_mod.SessionBrief,
        temperature: float | None = None,
    ) -> str:
        total = len(brief.sections)
        generated: list[tuple[str, str]] = []
        temp_note = f", temp {temperature:.2f}" if temperature is not None else ""
        job.emit(
            "status",
            {
                "stage": f"Generating {total} sections",
                "log": f"Generating '{brief.title}' section-by-section ({total} sections{temp_note})...",
            },
        )

        for idx, section in enumerate(brief.sections):
            if job.cancel_event.is_set():
                raise InterruptedError("Generation cancelled by user.")

            max_tokens = min(max(int(section.target_words * 3.0) + 256, 512), 3072)
            user_prompt = gen_mod.build_section_user_prompt(
                brief=brief,
                section=section,
                section_index=idx,
                total_sections=total,
                prior_sections=generated,
                parts=req.parts,
                style=req.style,
            )

            section_text: str | None = None
            last_err: Exception | None = None

            for attempt in range(1, gen_mod.MAX_RETRIES + 2):
                job.stage = f"Section {idx + 1}/{total}: {section.name}"
                job.progress = idx / float(total)
                job.emit(
                    "status",
                    {
                        "stage": job.stage,
                        "progress": job.progress,
                        "log": (
                            f"[{idx + 1}/{total}] Generating '# {section.name}' "
                            f"(target ~{section.target_words} words, attempt {attempt})..."
                        ),
                    },
                )

                # If retrying a section, restore the stream to previously completed sections
                if attempt > 1:
                    prior_joined = "\n\n".join(t.strip() for _, t in generated)
                    if prior_joined:
                        prior_joined += "\n\n"
                    job.emit("replace_stream", {"text": prior_joined})
                elif generated:
                    job.emit("token", {"text": "\n\n"})

                try:
                    text, chunks, elapsed = stream_chat_completion(
                        base_url=self.llm_base_url,
                        system_prompt=req.personalize(req.system_prompt.strip()),
                        user_prompt=gen_mod.with_directions(user_prompt, req.directions),
                        max_tokens=max_tokens,
                        cancel_event=job.cancel_event,
                        on_token=lambda tok: job.emit("token", {"text": tok}),
                        temperature=temperature,
                    )
                    gen_mod.check_script_parts(text, [gen_mod.section_part(section.name)])
                    tps = chunks / elapsed if elapsed > 0 else 0.0
                    job.emit(
                        "status",
                        {
                            "stage": f"Finished section {idx + 1}/{total}: {section.name}",
                            "progress": (idx + 1) / float(total),
                            "log": f"  Done '# {section.name}': {chunks} chunks in {elapsed:.1f}s ({tps:.1f} tok/s).",
                        },
                    )
                    section_text = text
                    break
                except InterruptedError:
                    raise
                except (ValueError, requests.RequestException) as exc:
                    last_err = exc
                    job.emit("status", {"stage": job.stage, "log": f"  [RETRY] '# {section.name}': {exc}"})
                    if isinstance(exc, requests.RequestException):
                        time.sleep(1.5)

            if section_text is None:
                raise RuntimeError(
                    f"Failed to generate section '# {section.name}' after {gen_mod.MAX_RETRIES + 1} attempts: {last_err}"
                )

            first_nonempty = next((ln.strip() for ln in section_text.splitlines() if ln.strip()), "")
            if not first_nonempty.startswith("#"):
                section_text = f"# {section.name}\n{section_text}"

            generated.append((section.name, section_text))
            job.emit("replace_stream", {"text": "\n\n".join(t.strip() for _, t in generated)})

        return "\n\n".join(t.strip() for _, t in generated)

    def _speech_lines(self, tts, voice, exaggeration, cfg_weight, script, output, options, job=None,
                      profile="balanced", action="render"):
        import render

        args = [str(script), "-o", str(output), "--tts", tts, "--voice", voice,
                "--exaggeration", str(exaggeration), "--cfg-weight", str(cfg_weight), "--profile", profile, *options]
        if action == "export" or (action == "render" and render.all_cached(script, tts, voice, exaggeration, cfg_weight)):
            # Do not evict either model just to change timing or the mix.
            # The child rechecks the cache before it can touch CUDA.
            yield from SpeechWorker(0).run(sys.executable, tts, [*args, "--cache-only"], job)
            return
        python = catalog.render_python(tts)
        if self._llama_proc is not None or self.is_llm_running():
            if job:
                job.stage = "Unloading text model for speech…"
                job.emit("status", {"stage": job.stage})
            vram = self.stop_llama()
            if job:
                job.emit("status", {"vram": vram, "loaded_llm": None})
        if job and job.cancel_event.is_set():
            raise InterruptedError("Render cancelled.")
        try:
            yield from self.speech.run(python, tts, args, job)
        finally:
            if profile == "background":
                self.speech.stop()

    def ensure_voice_sample(self, vid: str, tts: catalog.TtsId = "qwen3",
                            exaggeration: float = 0.5, cfg_weight: float = 0.5,
                            profile: catalog.Profile = "balanced") -> Path:
        vid = validate_voice(tts, vid)
        target = voice_sample_path(vid, tts, exaggeration, cfg_weight)
        if target.is_file():
            return target

        # Reserve the same GPU as generate/render, including the time spent unloading the LLM.
        with self._lock:
            if self._sampling or self.get_active_job() is not None:
                raise HTTPException(409, "Wait for the current job before generating a new sample.")
            self._sampling = True
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            intro = f"Hello, I am {catalog.QWEN_VOICES[vid][0]}. " if tts == "qwen3" else ""
            text = intro + "Take a slow, gentle breath in, and let your shoulders soften into calm."
            with tempfile.TemporaryDirectory(prefix="hypno_sample_") as tmpdir:
                script = Path(tmpdir) / "preview.txt"
                mp3 = Path(tmpdir) / "preview.mp3"
                script.write_text(f"[style: {VOICE_SAMPLE_STYLE}]\n{text}\n", encoding="utf-8")
                for _ in self._speech_lines(tts, vid, exaggeration, cfg_weight, script, mp3, [], profile=profile):
                    pass
                final_tmp = target.with_suffix(".tmp.mp3")
                final_tmp.write_bytes(mp3.read_bytes())
                final_tmp.replace(target)
            return target
        finally:
            with self._lock:
                self._sampling = False

    def start_render_job(self, req: RenderRequest) -> JobState:
        req.voice = validate_voice(req.tts, (req.voice or "").strip() or get_default_voice(req.tts))
        action = "render"
        if isinstance(req, PreviewRequest):
            action = "preview"
            req = req.model_copy(update={"script": preview_passage(req), "auto_lint": False,
                                         "export_flac": False, "review": "off"})
        job = self._acquire_job("render")
        threading.Thread(target=self._run_render, args=(job, req, action), daemon=True).start()
        return job

    def _get_review(self, review_id: str) -> AudioReview:
        if not re.fullmatch(r"[a-f0-9]{32}", review_id):
            raise HTTPException(404, "Review not found.")
        with self._lock:
            if review_id not in self._reviews:
                try:
                    path = SAVED_REVIEWS_DIR / f"{review_id}.json"
                    self._reviews[review_id] = AudioReview.model_validate_json(path.read_bytes())
                except FileNotFoundError as exc:
                    raise HTTPException(404, "Review not found.") from exc
                except (ValueError, OSError) as exc:
                    raise HTTPException(409, "Cannot read this saved review.") from exc
            return self._reviews[review_id]

    def _save_review(self, review_id, review):
        with self._lock:
            review.save(SAVED_REVIEWS_DIR, review_id)
            self._reviews[review_id] = review

    def select_take(self, review_id: str, choice: TakeChoice):
        with self._lock:
            review = self._get_review(review_id)
            if choice.take not in review.allowed.get(choice.line, {}):
                raise HTTPException(400, "Choose a take from the matching line in this review.")
            if self.get_active_job():
                raise HTTPException(409, "Wait for the current job before changing takes.")
            selected = {**review.selected, choice.line: choice.take}
            try:
                self._save_review(review_id, review.model_copy(update={"selected": selected}))
            except OSError as exc:
                raise HTTPException(500, "Could not save your selection. Check free disk space.") from exc

    def set_flag_dismissed(self, review_id: str, choice: TakeDismissal) -> dict[int, list[str]]:
        with self._lock:
            review = self._get_review(review_id)
            if choice.take not in review.allowed.get(choice.line, {}):
                raise HTTPException(400, "Choose a take from the matching line in this review.")
            if self.get_active_job():
                raise HTTPException(409, "Wait for the current job before updating flags.")
            dismissed = {line: list(takes) for line, takes in review.dismissed.items()}
            current = dismissed.get(choice.line, [])
            if choice.dismissed:
                if choice.take not in current:
                    current.append(choice.take)
                dismissed[choice.line] = current
            else:
                current = [take for take in current if take != choice.take]
                if current:
                    dismissed[choice.line] = current
                else:
                    dismissed.pop(choice.line, None)
            try:
                self._save_review(review_id, review.model_copy(update={"dismissed": dismissed}))
            except OSError as exc:
                raise HTTPException(500, "Could not save your flag status. Check free disk space.") from exc
            return dismissed

    def _public_take(self, row, memo):
        import render

        problem = row.problem(render.CACHE_DIR, memo)
        path = render.CACHE_DIR / "reviews" / f"{row.clip}.wav"
        data = row.model_dump(exclude={"clip", "raw_key", "raw_hash", "preview_hash"})
        data.update(problem=problem, audio_url=None if problem else f"/api/audio/{self.register_audio(path)}")
        return data

    def _public_review(self, review_id, review):
        memo = {}
        lines = []
        for takes, mixed in zip(review.takes.values(), review.selected_rows(review.exported), strict=True):
            original = self._public_take(takes[0], memo)
            original["start_s"] = mixed.start_s
            original["alternatives"] = [self._public_take(row, memo) for row in takes[1:]]
            lines.append(original)
        return {"id": review_id, "lines": lines, "selected": review.selected,
                "exported": review.exported, "dismissed": review.dismissed,
                "warning": review.warning, "settings": review.request.model_dump()}

    def reopen_review(self, review_id):
        review = self._get_review(review_id)
        req = review.request
        path = Path(req.output_dir) / review.filename
        available = path.is_file()
        public = self._public_review(review_id, review)
        return {
            "filename": path.name, "output_mp3": str(path),
            "file_size_bytes": path.stat().st_size if available else None,
            "audio_url": f"/api/audio/{self.register_audio(path)}" if available else None,
            "review": public,
            "playback": rescripting.playback(req.script, public["lines"]),
        }

    def update_session(self, review_id: str, edit: ScriptUpdate, *, preview: bool):
        review = self._get_review(review_id)
        req = review.request.model_copy(update={"script": edit.script, "auto_lint": edit.auto_lint})
        req.filename = review.update_base or req.filename
        try:
            update = plan_update(review, req)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        changed = update.script.strip() != review.request.script.strip()
        if preview:
            return {**update.summary, "changed": changed}
        if not changed:
            raise HTTPException(400, "The script already matches this session.")
        with self._lock:
            if self._get_review(review_id) is not review:
                raise HTTPException(409, "Take choices changed. Try updating again.")
            job = self._acquire_job("render")
            # Publish under the new job ID so the old version can still be reopened.
            threading.Thread(target=self._run_render, args=(job, req, "update"),
                             kwargs={"update": update}, daemon=True).start()
            return {"job_id": job.id, "kind": job.kind}

    def start_review_job(self, review_id: str, edit: ReviewEdit) -> JobState:
        import render

        with self._lock:
            review = self._get_review(review_id)
            allowed = review.allowed
            if edit.action == "retake":
                if not edit.lines or edit.takes or not set(edit.lines) <= allowed.keys():
                    raise HTTPException(400, "Choose spoken lines from this review.")
                variants = {index: uuid.uuid4().hex for index in set(edit.lines)}
            else:
                variants = edit.takes if "takes" in edit.model_fields_set else review.selected
                if edit.lines or any(take not in allowed.get(i, {}) for i, take in variants.items()):
                    raise HTTPException(400, "Choose a take from the matching line in this review.")
                memo = {}
                for row in review.selected_rows(variants):
                    problem = row.problem(render.CACHE_DIR, memo)
                    if problem:
                        raise HTTPException(409, f"Line {row.line_no} · {problem}. Choose another take or regenerate it.")
            job = self._acquire_job("render")
            req = review.request.model_copy()
            if edit.action == "export":
                stem = Path(req.filename).stem
                req.filename = f"{stem} - revision {job.id[:8]}.mp3"
            threading.Thread(target=self._run_render, args=(job, req, edit.action, review_id, variants),
                             daemon=True).start()
            return job

    def _review_result(self, review_id, req, action, variants, plan_path, update=None):
        import render

        report = json.loads(plan_path.with_suffix(".result.json").read_text(encoding="utf-8"))
        if action in ("render", "update"):
            review = AudioReview(request=req, filename=req.filename)
        else:
            review = self._get_review(review_id).model_copy(deep=True)
        if action in ("export", "update"):
            review.selected = review.exported = variants
            review.filename = req.filename
        if update:
            review.dismissed = {i: list(takes) for i, takes in update.dismissed.items()}
        review.warning = report.get("warning") or review.warning
        lines = []
        memo = {}

        def new_take(record, take):
            raw = render.CACHE_DIR / (record["raw_key"] + ".wav")
            clip = render.CACHE_DIR / "reviews" / (record["clip"] + ".wav")
            return ReviewTake(**record, take=take, raw_hash=file_hash(raw, memo),
                              preview_hash=file_hash(clip, memo))

        for record in report["chunks"]:
            index = record["chunk_index"]
            take = variants.get(index, "")
            if update and index in update.kept:
                # All takes move together. Only the chosen one determined the new timeline.
                positions = {key: record[key] for key in ("chunk_index", "line_no", "start_s", "style")}
                rows = update.kept[index]
                if index in update.retimed:
                    refreshed = report["retimed"][str(index)]
                    refreshed[take] = record
                    review.takes[index] = [new_take(refreshed[row.take], row.take) for row in rows]
                else:
                    review.takes[index] = [row.model_copy(update=positions) for row in rows]
                continue
            if action == "export":
                row = next(r for r in review.takes[index] if r.take == take)
                row.start_s = record["start_s"]
            else:
                row = new_take(record, take)
                review.takes.setdefault(index, []).append(row)
            if not update:
                lines.append(self._public_take(row, memo))
        if update:
            if req.review == "full" and any(row.transcript is None for rows in review.takes.values() for row in rows):
                review.warning = review.warning or "Some saved takes have audio checks only."
            return review, self._public_review(review_id, review)
        return review, {"id": review_id, "lines": lines, "dismissed": review.dismissed,
                        "warning": review.warning, "settings": review.request.model_dump()}

    def start_section(self, source: builder.NewSection) -> JobState:
        with self._lock:
            if source.review_id:
                req = self._get_review(source.review_id).request
            else:
                req = source.editor
                req.voice = validate_voice(req.tts, (req.voice or "").strip() or get_default_voice(req.tts))
            req = req.model_copy(update={"review": "off", "export_flac": False})
            job = self._acquire_job("render")
            threading.Thread(target=self._run_render, args=(job, req, "section"),
                             kwargs={"section": source}, daemon=True).start()
            return job

    def start_session(self, req: builder.MixRequest) -> JobState:
        job = self._acquire_job("render")
        threading.Thread(target=self._run_render, args=(job, req, "session"), daemon=True).start()
        return job

    def _run_render(self, job: JobState, req: RenderRequest | builder.MixRequest,
                    action="render", review_id=None, variants=None, section=None, update=None) -> None:
        try:
            with ExitStack() as staging:
                if action == "session":
                    result = self._mix_session(job, req)
                else:
                    result = self._render_audio(job, req, staging, action, review_id or job.id,
                                                variants or {}, section, update)
            job.progress = 1.0
            job.finish("done", result=result)
        except InterruptedError as exc:
            job.finish("cancelled", error=str(exc))
        except Exception as exc:
            job.finish("error", error=str(exc))
        finally:
            self._release_job(job)

    @staticmethod
    def _begin_publish(job):
        # A late Cancel must not report a completed set as cancelled.
        with job.lock:
            if job.cancel_event.is_set():
                raise InterruptedError("Render cancelled by user.")
            job.publishing = True

    def _mix_session(self, job, req):
        def progress(stage, fraction):
            if job.cancel_event.is_set():
                raise InterruptedError("Session cancelled.")
            job.stage, job.progress = stage, fraction
            job.emit("status", {"stage": stage, "progress": fraction})

        directory, stem = None, "transitions"
        if not req.preview:
            directory, stem, _ = export_name(req.name, req.output_dir)
            directory.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".studio-", dir=directory) as tmp:
            output = Path(tmp) / f"{stem}.mp3"
            duration = builder.mix(req, output, progress)
            self._begin_publish(job)
            if req.preview:
                token = uuid.uuid4().hex
                self._transition_preview = (token, output.read_bytes())
                return {"audio_url": f"/api/builder/preview/{token}", "duration": duration}
            target = directory / output.name
            files = [(output, target)]
            if req.export_flac:
                files.append((output.with_suffix(".flac"), target.with_suffix(".flac")))
            with publish_files(files):
                return {"filename": target.name, "output_mp3": str(target), "duration": duration,
                        "audio_url": f"/api/audio/{self.register_audio(target)}"}

    def _render_audio(self, job, req, staging, action, review_id, variants, section=None, update=None):
        engine = catalog.TTS[req.tts]
        if update:
            script_text, lint_info, variants = update.script, update.lint, update.variants
        else:
            if req.auto_lint:
                job.stage = "Linting script before render..."
                job.emit("status", {"stage": job.stage, "log": "Running lint auto-fix..."})
            script_text, lint_info = prepare_script(req)
        if fixes := lint_info["fixes"]:
            job.emit("status", {"stage": job.stage, "log": f"Applied {len(fixes)} auto-fix(es)."})

        persist = action in {"render", "export", "update"}
        out_dir = None
        stem = action
        if persist:
            out_dir, stem, renamed = export_name(req.filename, req.output_dir)
            out_dir.mkdir(parents=True, exist_ok=True)
            SCRIPTS_DIR.mkdir(parents=True, exist_ok=True)
            if renamed:
                job.emit("status", {"stage": f"Keeping existing files. Saving as {stem}.mp3",
                                    "log": f"Name in use. Saving the new set as {stem}."})
        if section:
            out_dir = builder.ROOT / "sections"
            out_dir.mkdir(parents=True, exist_ok=True)
        # Stage each file on the same volume as its destination, including custom folders.
        folder = Path(staging.enter_context(tempfile.TemporaryDirectory(prefix=".studio-", dir=out_dir)))
        script_dir = (Path(staging.enter_context(tempfile.TemporaryDirectory(prefix=".studio-", dir=SCRIPTS_DIR)))
                      if persist else folder)
        script_path = script_dir / f"{stem}.txt"
        output_mp3 = folder / ("section.wav" if section else f"{stem}.mp3")
        script_path.write_text(script_text.rstrip() + "\n", encoding="utf-8")

        voice = req.voice or get_default_voice(req.tts)
        cmd = [
            "--bed",
            req.bed,
            "--beat",
            str(req.beat_hz),
            "--bed-db",
            str(req.bed_db),
            "--line-gap",
            str(req.line_gap),
            "--para-gap",
            str(req.para_gap),
        ]
        if req.reverb:
            cmd.append("--reverb")
        cmd.extend(vocal_echo.cli_args(req))
        cmd.extend(audio_layers.cli_args(req))
        if req.export_flac:
            cmd.append("--flac")

        plan_path = folder / "review.json"
        timing_path = folder / "timing.json"
        if persist and req.review == "off" and rescripting.MARKER.search(script_text):
            cmd.extend(["--timing-output", str(timing_path)])
        if req.review != "off" or section:
            plan = {"action": action, "variants": variants, "words": req.review == "full"}
            if update:
                plan.update(update.worker_plan())
            if section and section.review_id:
                import render

                review = self._get_review(section.review_id)
                rows = review.selected_rows(review.selected)
                memo = {}
                for row in rows:
                    problem = row.problem(render.CACHE_DIR, memo)
                    if problem:
                        raise ValueError(f"Line {row.line_no} · {problem}. Choose another take or regenerate it.")
                plan.update(raw_keys=[r.raw_key for r in rows], expected=[r.clip for r in rows])
            if action == "export":
                allowed = self._reviews[review_id].allowed
                plan["expected"] = [takes[variants.get(i, "")] for i, takes in allowed.items()]
            plan_path.write_text(json.dumps(plan), encoding="utf-8")
            cmd.extend(["--review-plan", str(plan_path)])
        job.stage = {"retake": "Recording new takes…", "preview": "Preparing passage preview…",
                     "section": "Preparing library section…"}.get(
            action, f"Rendering {output_mp3.name} with {engine}…")
        job.progress = 0.02
        job.emit(
            "status",
            {
                "stage": job.stage,
                "progress": job.progress,
                "log": f"Starting {engine} render for {output_mp3.name}",
            },
        )

        to_synthesize: int | None = None
        worker_action = "render" if action in ("preview", "section") else action
        if (section and section.review_id) or (update and not update.summary["generate"]):
            worker_action = "export"  # Reviewed speech is strictly cache-only.
        for line in self._speech_lines(req.tts, voice, req.exaggeration, req.cfg_weight,
                                       script_path, output_mp3, cmd, job, req.profile,
                                       worker_action):
            m_tot = RENDER_TOTAL_RE.search(line)
            if m_tot:
                to_synthesize = int(m_tot.group(2))
                if to_synthesize == 0:
                    job.progress = 0.75
                    job.stage = "All lines cached — mixing audio..."
            m_tts = RENDER_TTS_CALL_RE.search(line)
            if m_tts and to_synthesize and to_synthesize > 0:
                done_calls = int(m_tts.group(1))
                job.progress = min(0.85, 0.1 + 0.75 * (done_calls / float(to_synthesize)))
                job.stage = f"Synthesizing speech ({min(done_calls, to_synthesize)}/{to_synthesize})..."
            elif "Loading TTS model" in line:
                job.stage = f"Loading {engine} onto GPU..."
                job.progress = 0.06
            elif "TTS model loaded in" in line or "Reusing TTS model" in line:
                job.stage = f"Synthesizing speech with {engine}..."
                job.progress = 0.1
                job.emit("status", {"vram": self.get_vram(), "loaded_tts": req.tts})
            elif "Preparing audio clips" in line:
                job.stage = "Adjusting timing and pauses..."
                job.progress = 0.86
            elif line.startswith("Reviewing speech "):
                job.stage = line
                current, count = map(int, line.split()[-1].split("/"))
                job.progress = 0.86 + 0.08 * current / count
            elif "Applying light vocal reverb" in line:
                job.stage = "Applying vocal reverb..."
                job.progress = 0.94
            elif "Applying vocal echo" in line:
                job.stage = "Applying vocal echo..."
                job.progress = 0.945
            elif "Mixing binaural beats" in line:
                job.stage = "Mixing binaural beats..."
                job.progress = 0.948
            elif "Mixing rhythmic pulse" in line:
                job.stage = "Mixing rhythmic pulse..."
                job.progress = 0.949
            elif "Mixing " in line and "background bed" in line:
                job.stage = "Mixing background audio bed..."
                job.progress = 0.95
            elif "Normalizing to -16 LUFS" in line:
                job.stage = "Normalizing & encoding MP3..."
                job.progress = 0.95

            job.emit("status", {"stage": job.stage, "progress": job.progress, "log": line})

        if job.cancel_event.is_set():
            raise InterruptedError("Render cancelled by user.")
        review = saved = None
        if req.review != "off":
            snapshot = req.model_copy(update={"auto_lint": False, "script": script_text, "voice": voice,
                                              "filename": output_mp3.name, "output_dir": str(out_dir or folder)})
            saved, review = self._review_result(review_id, snapshot, action, variants, plan_path, update)
            if update:
                # Keep the original naming stem for the next update (mix-2, mix-3, ...).
                saved.update_base = req.filename

        self._begin_publish(job)
        if section:
            return {"section": builder.save_section(section, req, script_text, output_mp3)}
        if action == "preview":
            token = uuid.uuid4().hex
            self._preview = (token, output_mp3.read_bytes())
            job.stage = "Preview ready"
            return {"audio_url": f"/api/preview/{token}", "first_line": req.first_line, "last_line": req.last_line}
        if action == "retake":
            self._save_review(review_id, saved)
            job.stage = "New takes ready"
            return {"review": review}

        chunks = review["lines"] if review else []
        if timing_path.exists():
            chunks = json.loads(timing_path.read_text(encoding="utf-8"))
        playback = rescripting.playback(script_text, chunks)
        files = script_files(script_path, SCRIPTS_DIR, req.original_prompt)
        files.append((output_mp3, out_dir / output_mp3.name))
        if req.export_flac:
            files.append((output_mp3.with_suffix(".flac"), out_dir / f"{stem}.flac"))
        with publish_files(files):
            if saved is not None:
                self._save_review(review_id, saved)
        script_path = SCRIPTS_DIR / script_path.name
        output_mp3 = out_dir / output_mp3.name
        audio_token = self.register_audio(output_mp3)
        file_size = output_mp3.stat().st_size
        job.stage = "MP3 ready"
        return {
            "review": review,
            "playback": playback,
            "output_mp3": str(output_mp3),
            "filename": output_mp3.name,
            "output_dir": str(output_mp3.parent),
            "script_path": str(script_path),
            "script": script_text,
            "audio_url": f"/api/audio/{audio_token}",
            "file_size_bytes": file_size,
            "tts": req.tts,
            "voice": voice,
            "lint": lint_info,
            "vram": self.get_vram(),
        }

    def cancel_job(self, job_id: str) -> bool:
        job = self.get_job(job_id)
        if job is None or job.status != "running":
            return False
        with job.lock:
            if job.publishing or job.status != "running":
                return False
            job.cancel_event.set()
            proc = job.subprocess
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
        return True

    def shutdown(self) -> None:
        self.speech.stop(shutdown=True)
        if self._llama_proc is not None and self._llama_proc.poll() is None:
            self.stop_llama()


# --- Pydantic Request Schemas ---


class SaveSystemPromptRequest(BaseModel):
    style: gen_mod.SessionStyle = "classic"
    variant: Literal["full", "compact"] = "full"
    content: str


class PartSelection(BaseModel):
    parts: list[gen_mod.SessionPart] = Field(default_factory=lambda: list(gen_mod.SESSION_PARTS), min_length=1, max_length=3)
    no_intro_outro: bool = False  # Older clients and prompt files.

    @model_validator(mode="after")
    def normalize_parts(self):
        if "parts" in self.model_fields_set:
            self.parts = gen_mod.resolve_parts(self.parts)
        elif self.no_intro_outro:
            self.parts = ["main"]
        self.no_intro_outro = self.parts == ["main"]
        return self


class WritingRequest(PartSelection):
    profile: catalog.Profile = "balanced"
    llm: catalog.LlmId = catalog.DEFAULT_LLM
    style: gen_mod.SessionStyle = "classic"
    max_tokens: int = Field(default=3072, ge=256, le=16384)
    length: gen_mod.LengthKey | None = None
    temperature: float | None = Field(
        default=None,
        ge=gen_mod.TEMPERATURE_MIN,
        le=gen_mod.TEMPERATURE_MAX,
        allow_inf_nan=False,
    )
    session_rules: list[prefs.Rule] = Field(default_factory=list, exclude=True, repr=False)
    paused_rules: set[uuid.UUID] = Field(default_factory=set, exclude=True, repr=False)
    _global_rules: list[prefs.Rule] = PrivateAttr(default_factory=list)

    def personalize(self, system: str) -> str:
        rules = [r for r in self._global_rules if r.id not in self.paused_rules]
        return prefs.personalize(system, rules + self.session_rules)


class DevelopPromptRequest(WritingRequest, PromptSource):
    directions: str = ""
    expansion: gen_mod.Expansion = "balanced"


class ScriptRequest(WritingRequest):
    system_prompt: str = Field(min_length=1, pattern=r"\S")
    auto_lint: bool = True


class GenerateRequest(ScriptRequest, PromptSource):
    directions: str | None = Field(default=None, pattern=r"\S")


class ReviseScriptRequest(ScriptRequest):
    script: str = Field(min_length=1, pattern=r"\S")
    directions: str = Field(pattern=r"\S")


class ScriptReviewRequest(WritingRequest):
    script: str
    regenerate: script_review.Suggestion | None = None

    @model_validator(mode="after")
    def validate_script(self):
        lines = self.script.split("\n")
        if not any(map(script_review.spoken, lines)):
            raise ValueError("Enter at least one spoken line to review.")
        if self.regenerate:
            script_review.check_target(lines, self.regenerate)
        return self


WritingJob = GenerateRequest | DevelopPromptRequest | ReviseScriptRequest | ScriptReviewRequest


class LintRequest(BaseModel):
    script: str
    style: gen_mod.SessionStyle | None = None


class SaveScriptRequest(BaseModel):
    filename: str = Field(..., min_length=1)
    script: str
    original_prompt: PromptSource | None = None


class SavePromptRequest(PartSelection):
    name: str = Field(..., min_length=1, max_length=120)
    prompt: str = Field(..., min_length=1)
    style: gen_mod.SessionStyle = "classic"
    mode: Literal["auto", "freeform", "brief"] = "auto"
    max_tokens: int = Field(default=3072, ge=256, le=16384)
    length: gen_mod.LengthKey | None = None


class CreateBriefRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    content: str = Field(..., min_length=1)


class UpdateBriefRequest(BaseModel):
    content: str = Field(..., min_length=1)


class PickFolderRequest(BaseModel):
    initial_dir: str | None = None


class OpenFolderRequest(BaseModel):
    path: str = Field(..., min_length=1)


class SetDefaultVoiceRequest(BaseModel):
    tts: catalog.TtsId = "qwen3"
    voice: str = Field(..., min_length=1)


class SetDefaultTemperatureRequest(BaseModel):
    target: TemperatureTarget
    temperature: float = Field(
        ...,
        ge=gen_mod.TEMPERATURE_MIN,
        le=gen_mod.TEMPERATURE_MAX,
        allow_inf_nan=False,
    )


class ScriptUpdate(BaseModel):
    script: str = Field(min_length=1)
    auto_lint: bool = False


class ReviewEdit(BaseModel):
    action: Literal["retake", "export"]
    lines: list[int] = Field(default_factory=list)
    takes: dict[int, str] = Field(default_factory=dict)


class PreviewRequest(RenderRequest):
    filename: str = "preview"
    first_line: int = Field(ge=1)
    last_line: int = Field(ge=1)


class AudioLayerSettings(BaseModel):
    bed: Literal["none", "pink"] = "none"
    bed_db: float = Field(default=-24.0, ge=-45.0, le=-6.0, allow_inf_nan=False)
    binaural: bool = False
    binaural_beat_hz: float = Field(default=audio_layers.BINAURAL_DEFAULT.beat_hz, ge=0.5, le=40.0, allow_inf_nan=False)
    binaural_carrier_hz: float = Field(default=audio_layers.BINAURAL_DEFAULT.carrier_hz, ge=80.0, le=500.0, allow_inf_nan=False)
    binaural_db: float = Field(default=audio_layers.BINAURAL_DEFAULT.db, ge=-45.0, le=-6.0, allow_inf_nan=False)
    pulse: bool = False
    pulse_rate_hz: float = Field(default=audio_layers.PULSE_DEFAULT.rate_hz, ge=0.5, le=40.0, allow_inf_nan=False)
    pulse_carrier_hz: float = Field(default=audio_layers.PULSE_DEFAULT.carrier_hz, ge=60.0, le=500.0, allow_inf_nan=False)
    pulse_depth: float = Field(default=audio_layers.PULSE_DEFAULT.depth, ge=0.2, le=1.0, allow_inf_nan=False)
    pulse_shape: audio_layers.PulseShape = audio_layers.PULSE_DEFAULT.shape
    pulse_db: float = Field(default=audio_layers.PULSE_DEFAULT.db, ge=-45.0, le=-6.0, allow_inf_nan=False)


class AudioOptionsPreviewRequest(AudioLayerSettings):
    duration_s: float = Field(default=8.0, ge=2.0, le=15.0, allow_inf_nan=False)
    loop: bool = True


class ExportNameRequest(BaseModel):
    filename: str = Field(min_length=1)
    output_dir: str = ""


class TakeChoice(BaseModel):
    line: int
    take: str


class TakeDismissal(BaseModel):
    line: int
    take: str
    dismissed: bool = True


def open_native_folder_dialog(initial_dir: str | None = None) -> str | None:
    """Open the OS native folder chooser in an isolated subprocess so Tkinter never blocks FastAPI."""
    init = initial_dir if initial_dir and Path(initial_dir).exists() else str(DEFAULT_OUTPUT_DIR)
    helper = (
        "import sys, tkinter as tk\n"
        "from tkinter import filedialog\n"
        "root = tk.Tk()\n"
        "root.withdraw()\n"
        "root.attributes('-topmost', True)\n"
        "root.update()\n"
        "chosen = filedialog.askdirectory(initialdir=sys.argv[1], title='Select Output Folder for MP3')\n"
        "root.destroy()\n"
        "print(chosen or '', end='')\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", helper, init],
        capture_output=True,
        text=True,
        check=False,
        timeout=300,
    )
    chosen = proc.stdout.strip()
    return chosen if chosen else None


def create_app(manager: PipelineManager | None = None) -> FastAPI:
    mgr = manager or PipelineManager()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        DEFAULT_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        SCRIPTS_DIR.mkdir(parents=True, exist_ok=True)
        SAVED_PROMPTS_DIR.mkdir(parents=True, exist_ok=True)
        try:
            yield
        finally:
            mgr.shutdown()

    application = FastAPI(title="Hypno Studio", lifespan=lifespan)
    application.state.manager = mgr

    def local_writer(request: Request) -> bool:
        # A Studio instance deliberately bound to a LAN must not share the owner's profile.
        return bool(request.client and request.client.host in {"127.0.0.1", "::1"}
                    and request.url.hostname in {"localhost", "127.0.0.1", "::1"}
                    and request.headers.get("sec-fetch-site", "same-origin") == "same-origin")

    @application.exception_handler(prefs.ProfileError)
    async def preference_error(request: Request, exc: prefs.ProfileError):
        return JSONResponse({"detail": str(exc)}, status_code=409, headers={"Cache-Control": "no-store"})

    @application.get("/api/writing-preferences")
    def read_preferences(request: Request, response: Response) -> prefs.Profile:
        if not local_writer(request):
            raise HTTPException(403, "Writing preferences are only available on this computer.")
        response.headers["Cache-Control"] = "no-store"
        return mgr.preferences.read()

    @application.put("/api/writing-preferences")
    def save_preferences(request: Request, response: Response, profile: prefs.Profile) -> prefs.Profile:
        if not local_writer(request):
            raise HTTPException(403, "Writing preferences are only available on this computer.")
        response.headers["Cache-Control"] = "no-store"
        return mgr.preferences.save(profile)

    @application.get("/api/status")
    def api_status() -> dict[str, Any]:
        active = mgr.get_active_job()
        options = model_options()
        running = mgr.is_llm_running()
        return {
            # Bump alongside the web client when startup or job responses change incompatibly.
            "studio_api": 1,
            "echo_presets": {"long": vocal_echo.LONG._asdict(), "short": vocal_echo.SHORT._asdict()},
            "binaural_presets": {k: v._asdict() for k, v in audio_layers.BINAURAL_PRESETS.items()},
            "pulse_presets": {k: v._asdict() for k, v in audio_layers.PULSE_PRESETS.items()},
            "pulse_shapes": list(audio_layers.PULSE_SHAPES),
            "default_audio_layers": get_default_audio_layers(),
            "default_temperatures": get_default_temperatures(),
            "saved_temperatures": get_saved_temperatures(),
            "temperature_limits": {
                "min": gen_mod.TEMPERATURE_MIN,
                "max": gen_mod.TEMPERATURE_MAX,
                "step": 0.05,
                "builtin_default": gen_mod.DEFAULT_TEMPERATURE,
            },
            **options,
            "loaded_llm": session_mod.identify_llm(mgr.llm_base_url) if running else None,
            "llm_managed": mgr.owns_llm(),
            "loaded_tts": None if mgr.speech.parked else mgr.speech.engine,
            "parked_tts": mgr.speech.engine if mgr.speech.parked else None,
            "tts_idle_seconds": mgr.speech.idle_seconds,
            "tts_expires_in": mgr.speech.expires_in,
            "default_llm": catalog.DEFAULT_LLM,
            "server_installed": catalog.LLAMA_SERVER.is_file(),
            "vram": mgr.get_vram(),
            "llm_running": running,
            "llm_url": mgr.llm_base_url,
            "active_job": (
                {
                    "id": active.id,
                    "kind": active.kind,
                    "status": active.status,
                    "stage": active.stage,
                    "progress": active.progress,
                }
                if active
                else None
            ),
            "default_output_dir": str(DEFAULT_OUTPUT_DIR),
            "default_voice": get_default_voice(),
            "female_voices": legacy_voices(options["tts_models"][0]["voices"]),
            "default_style": DEFAULT_SESSION_STYLE,
            "session_styles": SESSION_STYLES,
            "session_parts": gen_mod.SESSION_PARTS,
            "saved_prompts": list_saved_prompts(),
            "briefs": list_briefs(),
            "scripts": list_files_sorted(SCRIPTS_DIR, ".txt"),
        }

    @application.put("/api/voices/default")
    def api_set_default_voice(req: SetDefaultVoiceRequest) -> dict[str, Any]:
        default_voice = set_default_voice(req.voice, req.tts)
        voices = build_voices_payload(req.tts)
        return {"default_voice": default_voice, "voices": voices, "female_voices": legacy_voices(voices)}

    @application.put("/api/temperature/default")
    def api_set_default_temperature(req: SetDefaultTemperatureRequest) -> dict[str, Any]:
        defaults = set_default_temperature(req.target, req.temperature)
        return {
            "target": req.target,
            "temperature": defaults[req.target],
            "default_temperatures": defaults,
            "saved_temperatures": get_saved_temperatures(),
        }

    @application.delete("/api/temperature/default/{target}")
    def api_reset_default_temperature(target: TemperatureTarget) -> dict[str, Any]:
        defaults = clear_default_temperature(target)
        return {
            "target": target,
            "temperature": defaults[target],
            "default_temperatures": defaults,
            "saved_temperatures": get_saved_temperatures(),
        }

    @application.post("/api/voices/reference")
    def api_upload_reference(file: UploadFile, tts: Literal["chatterbox", "turbo"] = "chatterbox") -> dict[str, Any]:
        data = file.file.read(catalog.MAX_REFERENCE_BYTES + 1)
        if len(data) > catalog.MAX_REFERENCE_BYTES:
            raise HTTPException(413, "Choose a WAV under 12 MiB.")
        vid = save_reference(data, file.filename or "Voice.wav", tts)
        choices = {engine: build_voices_payload(engine) for engine in ("chatterbox", "turbo")}
        return {"id": vid, "voices": choices[tts], "by_engine": choices}

    @application.get("/api/voices/{voice_id}/sample")
    def api_voice_sample(
        voice_id: str, tts: catalog.TtsId = "qwen3", profile: catalog.Profile = "balanced",
        exaggeration: float = Query(0.5, ge=0.25, le=1),
        cfg_weight: float = Query(0.5, ge=0.1, le=1),
    ) -> FileResponse:
        try:
            cached = mgr.ensure_voice_sample(voice_id, tts, exaggeration, cfg_weight, profile)
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        return FileResponse(cached, media_type="audio/mpeg", headers={"Cache-Control": "no-cache"})

    @application.get("/api/system-prompt")
    def api_get_system_prompt(
        style: gen_mod.SessionStyle = Query(default="classic"),
        variant: Literal["full", "compact"] = Query(default="full"),
    ) -> dict[str, Any]:
        path = gen_mod.resolve_prompt_path(style, variant == "compact")
        if not path.is_file():
            raise HTTPException(status_code=404, detail=f"System prompt file not found for {style}/{variant}.")
        is_local = path.parent.resolve() == gen_mod.PROMPTS_DIR.resolve()
        return {
            "style": style,
            "variant": variant,
            "path": str(path),
            "filename": path.name,
            "source": "local" if is_local else "default",
            "content": path.read_text(encoding="utf-8"),
        }

    @application.put("/api/system-prompt")
    def api_save_system_prompt(req: SaveSystemPromptRequest) -> dict[str, Any]:
        if not req.content.strip():
            raise HTTPException(status_code=400, detail="System prompt cannot be empty.")
        path = gen_mod.local_prompt_path(req.style, req.variant == "compact")
        if path.is_symlink() or path.parent.resolve() != gen_mod.PROMPTS_DIR.absolute():
            raise HTTPException(400, "Invalid local prompt path.")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(req.content.rstrip() + "\n", encoding="utf-8")
        return {
            "saved": True,
            "style": req.style,
            "variant": req.variant,
            "path": str(path),
            "filename": path.name,
            "source": "local",
        }

    @application.get("/api/prompts")
    def api_list_prompts() -> dict[str, Any]:
        return {"prompts": list_saved_prompts()}

    @application.get("/api/prompts/{filename}")
    def api_load_prompt(filename: str) -> dict[str, Any]:
        if not filename.lower().endswith(".json"):
            raise HTTPException(status_code=400, detail="Invalid prompt filename.")
        path = resolve_safe_child(SAVED_PROMPTS_DIR, filename)
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise HTTPException(status_code=500, detail=f"Failed to read saved prompt: {exc}") from exc
        if not isinstance(raw, dict):
            raise HTTPException(status_code=500, detail="Saved prompt file is malformed.")
        return _normalize_saved_prompt_payload(path, raw)

    @application.post("/api/prompts/save")
    def api_save_prompt(req: SavePromptRequest) -> dict[str, Any]:
        prompt_text = req.prompt.strip()
        if not prompt_text:
            raise HTTPException(status_code=400, detail="Prompt cannot be empty.")
        display_name = req.name.strip()
        stem = sanitize_prompt_stem(display_name)
        SAVED_PROMPTS_DIR.mkdir(parents=True, exist_ok=True)
        target = (SAVED_PROMPTS_DIR / f"{stem}.json").resolve()
        root = SAVED_PROMPTS_DIR.resolve()
        try:
            target.relative_to(root)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid prompt name.") from exc

        length_key, _ = gen_mod.resolve_length_preset(
            length=req.length,
            max_tokens=req.max_tokens,
        )
        updated_at = datetime.now().isoformat(timespec="seconds")
        payload = {
            "name": display_name,
            "prompt": req.prompt.rstrip() + "\n",
            "style": req.style,
            "mode": req.mode,
            "max_tokens": req.max_tokens,
            "length": length_key,
            "parts": req.parts,
            "no_intro_outro": req.no_intro_outro,
            "updated_at": updated_at,
        }
        tmp_path = target.with_suffix(".tmp")
        tmp_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        tmp_path.replace(target)
        return {
            "saved": True,
            "filename": target.name,
            "stem": target.stem,
            "name": display_name,
            "style": req.style,
            "mode": req.mode,
            "max_tokens": req.max_tokens,
            "length": length_key,
            "parts": req.parts,
            "no_intro_outro": req.no_intro_outro,
            "updated_at": updated_at,
            "prompts": list_saved_prompts(),
        }

    @application.delete("/api/prompts/{filename}")
    def api_delete_prompt(filename: str) -> dict[str, Any]:
        if not filename.lower().endswith(".json"):
            raise HTTPException(status_code=400, detail="Invalid prompt filename.")
        path = resolve_safe_child(SAVED_PROMPTS_DIR, filename)
        path.unlink()
        return {
            "deleted": True,
            "filename": path.name,
            "prompts": list_saved_prompts(),
        }

    @application.get("/api/briefs")
    def api_list_briefs() -> dict[str, Any]:
        return {"briefs": list_briefs()}

    @application.get("/api/briefs/{filename}")
    def api_load_brief(filename: str) -> dict[str, Any]:
        path = resolve_safe_child(BRIEFS_DIR, filename, example_suffix=".md")
        if path.suffix.lower() != ".md" or path.is_symlink():
            raise HTTPException(status_code=400, detail="Invalid template filename.")
        examples, locals_ = _brief_entries_by_lower()
        key = path.name.lower()
        ex = examples.get(key)
        loc = locals_.get(key)
        canonical = ex.name if ex is not None else path.name
        is_example = ex is not None
        has_local = loc is not None
        is_overridden = is_example and has_local
        content = path.read_text(encoding="utf-8")
        return {
            "filename": canonical,
            "stem": Path(canonical).stem,
            "content": content,
            "style": gen_mod.parse_brief_style(content),
            "is_example": is_example,
            "has_local": has_local,
            "is_overridden": is_overridden,
            "source": "override" if is_overridden else ("local" if has_local else "example"),
        }

    @application.post("/api/briefs")
    def api_create_brief(req: CreateBriefRequest) -> dict[str, Any]:
        stem = sanitize_brief_stem(req.name)
        filename = f"{stem}.md"
        examples, locals_ = _brief_entries_by_lower()
        key = filename.lower()
        if key in examples or key in locals_:
            existing = (examples.get(key) or locals_[key]).name
            raise HTTPException(
                status_code=409,
                detail=f"A template named '{existing}' already exists. Choose a different name or edit it directly.",
            )
        target = _write_local_brief(filename, req.content)
        content = target.read_text(encoding="utf-8")
        return {
            "saved": True,
            "filename": target.name,
            "stem": target.stem,
            "content": content,
            "style": gen_mod.parse_brief_style(content),
            "is_example": False,
            "has_local": True,
            "is_overridden": False,
            "source": "local",
            "briefs": list_briefs(),
        }

    @application.put("/api/briefs/{filename}")
    def api_update_brief(filename: str, req: UpdateBriefRequest) -> dict[str, Any]:
        _validate_brief_filename(filename)
        examples, locals_ = _brief_entries_by_lower()
        key = filename.lower()
        if key not in examples and key not in locals_:
            raise HTTPException(status_code=404, detail=f"Template not found: {filename}")
        ex = examples.get(key)
        canonical = ex.name if ex is not None else locals_[key].name
        target = _write_local_brief(canonical, req.content)
        content = target.read_text(encoding="utf-8")
        is_example = ex is not None
        return {
            "saved": True,
            "filename": canonical,
            "stem": Path(canonical).stem,
            "content": content,
            "style": gen_mod.parse_brief_style(content),
            "is_example": is_example,
            "has_local": True,
            "is_overridden": is_example,
            "source": "override" if is_example else "local",
            "briefs": list_briefs(),
        }

    @application.delete("/api/briefs/{filename}")
    def api_delete_brief(filename: str) -> dict[str, Any]:
        _validate_brief_filename(filename)
        examples, locals_ = _brief_entries_by_lower()
        key = filename.lower()
        ex = examples.get(key)
        loc = locals_.get(key)
        if loc is None:
            if ex is not None:
                raise HTTPException(
                    status_code=400,
                    detail="Built-in example templates cannot be deleted. Edit it first to save a local override.",
                )
            raise HTTPException(status_code=404, detail=f"Template not found: {filename}")
        root = BRIEFS_DIR.resolve()
        if loc.is_symlink():
            raise HTTPException(status_code=400, detail="Invalid template path.")
        resolved_loc = loc.resolve()
        try:
            resolved_loc.relative_to(root)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid template path.") from exc
        resolved_loc.unlink()
        if ex is not None:
            content = ex.read_text(encoding="utf-8")
            return {
                "deleted": False,
                "reset": True,
                "filename": ex.name,
                "stem": ex.stem,
                "content": content,
                "style": gen_mod.parse_brief_style(content),
                "is_example": True,
                "has_local": False,
                "is_overridden": False,
                "source": "example",
                "briefs": list_briefs(),
            }
        return {
            "deleted": True,
            "reset": False,
            "filename": loc.name,
            "stem": loc.stem,
            "briefs": list_briefs(),
        }

    @application.get("/api/scripts/{filename}")
    def api_load_script(filename: str) -> dict[str, Any]:
        path = resolve_safe_child(SCRIPTS_DIR, filename, example_suffix=".txt")
        if path.suffix.lower() != ".txt":
            raise HTTPException(400, "Expected a text script.")
        content = path.read_text(encoding="utf-8")
        return {
            "filename": path.name,
            "stem": path.stem,
            "content": content,
            "original_prompt": read_prompt_source(path),
            "stats": compute_script_stats(content),
        }

    @application.post("/api/scripts/save")
    def api_save_script(req: SaveScriptRequest) -> dict[str, Any]:
        cleaned = INVALID_FILENAME_CHARS_RE.sub("_", req.filename.strip()).strip(" .")
        if not cleaned:
            raise HTTPException(status_code=400, detail="Filename cannot be empty.")
        if not cleaned.lower().endswith(".txt"):
            cleaned = f"{cleaned}.txt"
        SCRIPTS_DIR.mkdir(parents=True, exist_ok=True)
        stem = available_stem(Path(cleaned).stem, SCRIPTS_DIR)
        path = SCRIPTS_DIR / f"{stem}.txt"
        try:
            with tempfile.TemporaryDirectory(prefix=".studio-", dir=SCRIPTS_DIR) as tmp:
                staged = Path(tmp) / path.name
                staged.write_text(req.script.rstrip() + "\n", encoding="utf-8")
                with publish_files(script_files(staged, SCRIPTS_DIR, req.original_prompt)):
                    pass
        except FileExistsError as exc:
            raise HTTPException(409, "That script name was just taken. Save again.") from exc
        return {
            "saved": True,
            "filename": path.name,
            "path": str(path),
            "scripts": list_files_sorted(SCRIPTS_DIR, ".txt"),
        }

    @application.post("/api/lint")
    def api_lint(req: LintRequest) -> dict[str, Any]:
        fixed, fixes, warnings, errors = lint_mod.lint_script(req.script, style=req.style)
        return {
            "fixed_script": fixed,
            "changed": fixed != req.script,
            "fixes": fixes,
            "warnings": warnings,
            "errors": errors,
            "stats": compute_script_stats(fixed),
        }

    @application.post("/api/rescripting/retime")
    def api_rescripting_retime(req: ScriptUpdate):
        if not rescripting.MARKER.search(req.script):
            raise HTTPException(400, "Generate a Rescripting script before applying pauses.")
        lines = req.script.split("\n")
        fixes, warnings = [], []
        rescripting.repair_pauses(lines, fixes, warnings)
        return {"script": "\n".join(lines), "fixes": fixes, "warnings": warnings}

    def start_writing(request: Request, req: WritingJob) -> dict[str, Any]:
        if (isinstance(req, (ReviseScriptRequest, ScriptReviewRequest)) and req.style != "rescripting"
                and rescripting.MARKER.search(req.script)):
            raise HTTPException(400, "Select Rescripting to edit just the imagined response in this script.")
        if isinstance(req, (DevelopPromptRequest, GenerateRequest)):
            is_rescript = req.style == "rescripting"
            if gen_mod.parse_brief_style(req.prompt) == "rescripting" and not is_rescript:
                raise HTTPException(400, "Select Rescripting to use this prompt.")
            if is_rescript:
                develop = isinstance(req, DevelopPromptRequest)
                try:
                    rescripting.parse(req.prompt, main=develop or "main" in req.parts, develop=develop)
                except ValueError as exc:
                    raise HTTPException(400, str(exc)) from exc
        if local_writer(request):
            req._global_rules = mgr.preferences.read().rules
        job = mgr.start_generate_job(req)
        return {"job_id": job.id, "kind": job.kind}

    @application.post("/api/generate")
    def api_generate(request: Request, req: GenerateRequest) -> dict[str, Any]:
        return start_writing(request, req)

    @application.post("/api/prompts/develop")
    def api_develop_prompt(request: Request, req: DevelopPromptRequest) -> dict[str, Any]:
        return start_writing(request, req)

    @application.post("/api/scripts/revise")
    def api_revise_script(request: Request, req: ReviseScriptRequest) -> dict[str, Any]:
        return start_writing(request, req)

    @application.post("/api/scripts/review")
    def api_review_script(request: Request, req: ScriptReviewRequest) -> dict[str, Any]:
        return start_writing(request, req)

    @application.post("/api/render")
    def api_render(req: RenderRequest) -> dict[str, Any]:
        job = mgr.start_render_job(req)
        return {"job_id": job.id, "kind": job.kind}

    @application.post("/api/render/name")
    def api_export_name(req: ExportNameRequest) -> dict[str, Any]:
        try:
            _, stem, renamed = export_name(req.filename, req.output_dir)
        except (ValueError, OSError) as exc:
            raise HTTPException(400, "Check the output folder and filename.") from exc
        return {"filename": f"{stem}.mp3", "renamed": renamed}

    @application.post("/api/preview")
    def api_preview(req: PreviewRequest) -> dict[str, Any]:
        job = mgr.start_render_job(req)
        return {"job_id": job.id, "kind": job.kind}

    @application.get("/api/preview/{token}")
    def api_play_preview(token: str) -> Response:
        preview = mgr._preview
        if not preview or preview[0] != token:
            raise HTTPException(404, "Preview expired. Preview the selection again.")
        return Response(preview[1], media_type="audio/mpeg")

    @application.put("/api/audio-options/default")
    def api_set_default_audio_layers(req: AudioLayerSettings) -> dict[str, Any]:
        return {"default_audio_layers": set_default_audio_layers(req)}

    @application.delete("/api/audio-options/default")
    def api_reset_default_audio_layers() -> dict[str, Any]:
        clear_default_audio_layers()
        return {"default_audio_layers": None}

    @application.post("/api/audio-options/preview")
    def api_audio_options_preview(req: AudioOptionsPreviewRequest) -> Response:
        try:
            wav = audio_layers.render_preview_wav(
                bed=req.bed,
                bed_db=req.bed_db,
                binaural=audio_layers.binaural_from_options(req),
                pulse=audio_layers.pulse_from_options(req),
                duration_s=req.duration_s,
                loop=req.loop,
            )
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return Response(wav, media_type="audio/wav", headers={"Cache-Control": "no-store"})

    @application.get("/api/builder")
    def api_builder():
        return builder.library()

    @application.post("/api/builder/sections")
    def api_add_section(req: builder.NewSection):
        return {"job_id": mgr.start_section(req).id}

    @application.get("/api/builder/sections/{section_id}")
    def api_listen_section(section_id: builder.Id):
        path = builder.recording(section_id)
        if not path.is_file() or path.is_symlink():
            raise HTTPException(404, "Recording unavailable.")
        return FileResponse(path, media_type="audio/wav")

    @application.post("/api/builder/projects")
    def api_save_project(req: builder.SaveProject):
        try:
            return builder.save_project(req)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        except OSError as exc:
            raise HTTPException(500, "Could not save this project. Check free disk space.") from exc

    @application.post("/api/builder/mix")
    def api_mix_session(req: builder.MixRequest):
        return {"job_id": mgr.start_session(req).id}

    @application.get("/api/builder/preview/{token}")
    def api_transition_preview(token: str):
        preview = mgr._transition_preview
        if not preview or preview[0] != token:
            raise HTTPException(404, "Preview expired. Preview the transitions again.")
        return Response(preview[1], media_type="audio/mpeg")

    @application.get("/api/reviews")
    def api_reviews() -> dict[str, Any]:
        return {"reviews": list_reviews(SAVED_REVIEWS_DIR)}

    @application.get("/api/reviews/{review_id}")
    def api_open_review(review_id: str) -> dict[str, Any]:
        return mgr.reopen_review(review_id)

    @application.put("/api/reviews/{review_id}/selection")
    def api_select_take(review_id: str, choice: TakeChoice) -> dict[str, bool]:
        mgr.select_take(review_id, choice)
        return {"saved": True}

    @application.put("/api/reviews/{review_id}/dismiss")
    def api_dismiss_flag(review_id: str, choice: TakeDismissal) -> dict[str, Any]:
        dismissed = mgr.set_flag_dismissed(review_id, choice)
        return {"saved": True, "dismissed": dismissed}

    @application.post("/api/reviews/{review_id}")
    def api_review(review_id: str, edit: ReviewEdit) -> dict[str, Any]:
        job = mgr.start_review_job(review_id, edit)
        return {"job_id": job.id, "kind": job.kind}

    @application.post("/api/reviews/{review_id}/changes")
    def api_script_changes(review_id: str, edit: ScriptUpdate):
        return mgr.update_session(review_id, edit, preview=True)

    @application.post("/api/reviews/{review_id}/update")
    def api_update_session(review_id: str, edit: ScriptUpdate):
        return mgr.update_session(review_id, edit, preview=False)

    @application.post("/api/jobs/{job_id}/cancel")
    def api_cancel_job(job_id: str) -> dict[str, Any]:
        cancelled = mgr.cancel_job(job_id)
        return {"cancelled": cancelled}

    @application.get("/api/jobs/{job_id}/events")
    async def api_job_events(job_id: str) -> StreamingResponse:
        job = mgr.get_job(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Job not found.")

        backlog, q, already_done = job.subscribe()

        async def event_stream():
            try:
                for evt in backlog:
                    yield f"event: {evt['type']}\ndata: {json.dumps(evt['data'])}\n\n"
                if already_done:
                    return
                while True:
                    try:
                        evt = await asyncio.to_thread(q.get, True, 15.0)
                    except queue.Empty:
                        yield ": keepalive\n\n"
                        continue
                    if evt is None:
                        break
                    yield f"event: {evt['type']}\ndata: {json.dumps(evt['data'])}\n\n"
            finally:
                job.unsubscribe(q)

        return StreamingResponse(
            event_stream(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    @application.post("/api/llm/stop")
    def api_stop_llm() -> dict[str, Any]:
        with mgr._lock:
            if mgr.get_active_job() or mgr._sampling:
                raise HTTPException(409, "Wait for the current job before unloading a model.")
            had_speech = bool(mgr.speech.engine)
            if had_speech:
                mgr.speech.stop()
            vram = mgr.get_vram() if had_speech and not mgr.owns_llm() else mgr.stop_llama()
            return {"stopped": True, "llm_running": mgr.is_llm_running(), "vram": vram}

    @application.post("/api/pick-folder")
    async def api_pick_folder(req: PickFolderRequest) -> dict[str, Any]:
        chosen = await asyncio.to_thread(open_native_folder_dialog, req.initial_dir)
        return {"path": chosen, "cancelled": chosen is None}

    @application.post("/api/open-folder")
    def api_open_folder(req: OpenFolderRequest) -> dict[str, Any]:
        target = Path(req.path).resolve()
        if not target.exists():
            raise HTTPException(status_code=404, detail="Target path does not exist.")
        if os.name == "nt":
            if target.is_file():
                subprocess.Popen(["explorer", f"/select,{target}"])
            else:
                subprocess.Popen(["explorer", str(target)])
        return {"opened": True}

    @application.get("/api/audio/{token}")
    def api_serve_audio(token: str) -> FileResponse:
        path = mgr.resolve_audio(token)
        if path is None or not path.is_file():
            raise HTTPException(status_code=404, detail="Audio file not found.")
        if path.suffix.lower() == ".wav":
            return FileResponse(path, media_type="audio/wav")
        return FileResponse(path, media_type="audio/mpeg", filename=path.name)

    if WEB_DIR.exists():
        application.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")

    @application.get("/")
    def api_index() -> FileResponse:
        index_path = WEB_DIR / "index.html"
        if not index_path.exists():
            raise HTTPException(status_code=500, detail="Frontend assets missing in web/.")
        return FileResponse(index_path)

    return application


app = create_app()


def main() -> int:
    parser = argparse.ArgumentParser(description="Launch the Hypno Studio local web app.")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=7860, help="Web UI port (default: 7860)")
    parser.add_argument("--llm-port", type=int, default=8080, help="llama-server port (default: 8080)")
    parser.add_argument("--ngl", type=int, default=None, help="Override GPU layers (-ngl) for llama-server")
    parser.add_argument("--tts-idle-seconds", type=int, default=300, help="Keep speech in GPU or system memory between jobs (0 disables)")
    parser.add_argument("--no-browser", action="store_true", help="Do not auto-open the web browser")
    args = parser.parse_args()

    if not 0 <= args.tts_idle_seconds <= 86400:
        parser.error("--tts-idle-seconds must be between 0 and 86400")
    mgr = PipelineManager(llm_port=args.llm_port, ngl=args.ngl, tts_idle_seconds=args.tts_idle_seconds)
    application = create_app(mgr)

    url = f"http://{args.host}:{args.port}"
    print(f"Hypno Studio running at {url}")
    if not args.no_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()

    uvicorn.run(application, host=args.host, port=args.port, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
