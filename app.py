#!/usr/bin/env python3
"""Local web application for the Hypno Pipeline (LLM script generation -> editing -> TTS MP3 render)."""

from __future__ import annotations

import argparse
import asyncio
import json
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
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

import requests
import uvicorn
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import generate as gen_mod
import lint as lint_mod
import run_session as session_mod

PROJECT_ROOT = Path(__file__).resolve().parent
WEB_DIR = PROJECT_ROOT / "web"
PROMPTS_DIR = PROJECT_ROOT / "prompts"
SAVED_PROMPTS_DIR = PROJECT_ROOT / "saved_prompts"
BRIEFS_DIR = PROJECT_ROOT / "briefs"
SCRIPTS_DIR = PROJECT_ROOT / "scripts"
DEFAULT_OUTPUT_DIR = PROJECT_ROOT / "output"
VOICE_SAMPLES_DIR = PROJECT_ROOT / "cache" / "voice_samples"
SETTINGS_PATH = PROJECT_ROOT / "studio_settings.json"
DEFAULT_VOICE_ID = "serena"
VOICE_SAMPLE_STYLE = "Speak softly and slowly, calm and soothing."

DEFAULT_SESSION_STYLE = "classic"
SESSION_STYLES: list[dict[str, str]] = [
    {
        "id": "classic",
        "name": "Classic Trance",
        "subtitle": "Induction, deepener, suggestions & emergence",
        "description": "Traditional guided hypnosis arc with progressive relaxation, deepener, direct suggestions, reinforcement, and emergence.",
        "placeholder": "Describe a topic, mood or setting for your session.",
    },
    {
        "id": "mantra",
        "name": "Mantra & Affirmations",
        "subtitle": "Subconscious framing & paced repetition",
        "description": "Focuses on framing how deliberate repetition reshapes the listener's subconscious over time, with short mantras and pauses to repeat.",
        "placeholder": "Describe a topic, mood or setting for your session.",
    },
    {
        "id": "identity",
        "name": "Identity Imprint",
        "subtitle": "Direct 'you are' identity statements",
        "description": "Reverses the mantra approach: no listener repetition. Directly defines the listener in second person ('you are...') to illustrate the requested qualities.",
        "placeholder": "Describe a topic, mood or setting for your session.",
    },
]
SESSION_STYLE_IDS: set[str] = {s["id"] for s in SESSION_STYLES}

SYSTEM_PROMPT_FILES: dict[str, Path] = {
    "full": PROMPTS_DIR / "system_prompt.txt",
    "compact": PROMPTS_DIR / "system_prompt_compact.txt",
    "mantra_full": PROMPTS_DIR / "system_prompt_mantra.txt",
    "mantra_compact": PROMPTS_DIR / "system_prompt_mantra_compact.txt",
    "identity_full": PROMPTS_DIR / "system_prompt_identity.txt",
    "identity_compact": PROMPTS_DIR / "system_prompt_identity_compact.txt",
}


def system_prompt_key(style: str, variant: str) -> str:
    norm_style = style.strip().lower()
    norm_variant = variant.strip().lower()
    if norm_style not in SESSION_STYLE_IDS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported style '{style}'. Allowed styles: {', '.join(sorted(SESSION_STYLE_IDS))}.",
        )
    if norm_variant not in ("full", "compact"):
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported variant '{variant}'. Allowed variants: full, compact.",
        )
    return norm_variant if norm_style == "classic" else f"{norm_style}_{norm_variant}"

FEMALE_VOICES: list[dict[str, str]] = [
    {
        "id": "serena",
        "name": "Serena",
        "description": "Warm, gentle young female voice",
        "sample_text": "Hello, I am Serena. Take a slow, gentle breath in, and let your shoulders soften into calm.",
    },
    {
        "id": "vivian",
        "name": "Vivian",
        "description": "Bright, slightly edgy young female voice",
        "sample_text": "Hello, I am Vivian. Take a slow, gentle breath in, and let your shoulders soften into calm.",
    },
    {
        "id": "sohee",
        "name": "Sohee",
        "description": "Warm female voice with rich emotion",
        "sample_text": "Hello, I am Sohee. Take a slow, gentle breath in, and let your shoulders soften into calm.",
    },
    {
        "id": "ono_anna",
        "name": "Ono Anna",
        "description": "Playful female voice with a light, nimble timbre",
        "sample_text": "Hello, I am Ono Anna. Take a slow, gentle breath in, and let your shoulders soften into calm.",
    },
]
FEMALE_VOICE_IDS: set[str] = {v["id"] for v in FEMALE_VOICES}
FEMALE_VOICES_BY_ID: dict[str, dict[str, str]] = {v["id"]: v for v in FEMALE_VOICES}
_SETTINGS_LOCK = threading.Lock()


def load_studio_settings() -> dict[str, Any]:
    """Load persisted studio settings from disk, falling back cleanly to defaults."""
    with _SETTINGS_LOCK:
        if not SETTINGS_PATH.is_file():
            return {"default_voice": DEFAULT_VOICE_ID}
        try:
            data = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {"default_voice": DEFAULT_VOICE_ID}
        if not isinstance(data, dict):
            return {"default_voice": DEFAULT_VOICE_ID}
        voice = str(data.get("default_voice", "")).strip().lower()
        if voice not in FEMALE_VOICE_IDS:
            voice = DEFAULT_VOICE_ID
        data["default_voice"] = voice
        return data


def save_studio_settings(settings: dict[str, Any]) -> None:
    """Persist studio settings atomically to SETTINGS_PATH."""
    with _SETTINGS_LOCK:
        SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = SETTINGS_PATH.with_suffix(".tmp")
        tmp_path.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")
        tmp_path.replace(SETTINGS_PATH)


def get_default_voice() -> str:
    return str(load_studio_settings().get("default_voice", DEFAULT_VOICE_ID))


def set_default_voice(voice_id: str) -> str:
    normalized = voice_id.strip().lower()
    if normalized not in FEMALE_VOICE_IDS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported voice '{voice_id}'. Allowed female voices: {', '.join(sorted(FEMALE_VOICE_IDS))}.",
        )
    settings = load_studio_settings()
    settings["default_voice"] = normalized
    save_studio_settings(settings)
    return normalized


def voice_sample_path(voice_id: str) -> Path:
    return VOICE_SAMPLES_DIR / f"{voice_id}.mp3"


def build_voices_payload() -> list[dict[str, Any]]:
    default_voice = get_default_voice()
    payload: list[dict[str, Any]] = []
    for v in FEMALE_VOICES:
        vid = v["id"]
        payload.append(
            {
                "id": vid,
                "name": v["name"],
                "description": v["description"],
                "is_default": vid == default_voice,
                "sample_ready": voice_sample_path(vid).is_file(),
                "sample_url": f"/api/voices/{vid}/sample",
            }
        )
    return payload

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

    with tempfile.NamedTemporaryFile(
        mode="w", suffix=".md", encoding="utf-8", delete=False
    ) as tmp:
        tmp.write(prompt_text)
        tmp_path = Path(tmp.name)
    try:
        return gen_mod.parse_brief(tmp_path)
    except ValueError:
        return None
    finally:
        tmp_path.unlink(missing_ok=True)


def sanitize_prompt_stem(raw_name: str) -> str:
    """Clean a user-supplied saved-prompt name into a safe filename stem."""
    cleaned = INVALID_FILENAME_CHARS_RE.sub("_", raw_name.strip())
    if cleaned.lower().endswith(".json"):
        cleaned = cleaned[:-5]
    cleaned = cleaned.strip(" .")
    if not cleaned or ".." in cleaned:
        raise HTTPException(status_code=400, detail="Prompt name cannot be empty.")
    return cleaned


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
    max_tokens = max(256, min(8192, max_tokens))
    raw_length = data.get("length")
    try:
        length_key, _ = gen_mod.resolve_length_preset(
            length=str(raw_length) if raw_length else None,
            max_tokens=max_tokens,
        )
    except ValueError:
        length_key, _ = gen_mod.resolve_length_preset(max_tokens=max_tokens)
    no_intro_outro = bool(data.get("no_intro_outro", False))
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
        "no_intro_outro": no_intro_outro,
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
                "no_intro_outro": norm["no_intro_outro"],
                "updated_at": norm["updated_at"],
            }
        )
    items.sort(key=lambda it: it["name"].lower())
    items.sort(key=lambda it: it["updated_at"], reverse=True)
    return items


def list_files_sorted(directory: Path, suffix: str) -> list[dict[str, Any]]:
    if not directory.exists():
        return []
    items = []
    for path in sorted(directory.glob(f"*{suffix}"), key=lambda p: p.name.lower()):
        if path.is_file():
            items.append(
                {
                    "filename": path.name,
                    "stem": path.stem,
                    "size_bytes": path.stat().st_size,
                }
            )
    return items


def resolve_safe_child(directory: Path, filename: str) -> Path:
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
        raise HTTPException(status_code=404, detail=f"File not found: {filename}")
    return target


def strip_thought_tags(text: str) -> str:
    text = re.sub(r"<\|thought\|>.*?<\|/thought\|>", "", text, flags=re.DOTALL)
    text = re.sub(r"<thought>.*?</thought>", "", text, flags=re.DOTALL)
    return text.strip()


def stream_chat_completion(
    base_url: str,
    system_prompt: str,
    user_prompt: str,
    max_tokens: int,
    cancel_event: threading.Event,
    on_token: Any,
    enable_thinking: bool = False,
) -> tuple[str, int, float]:
    """Stream one completion from llama-server with loop guard and cancellation."""
    url = f"{base_url.rstrip('/')}/v1/chat/completions"
    payload: dict[str, Any] = {
        "model": "local",
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "stream": True,
        "max_tokens": max_tokens,
        **gen_mod.SAMPLING_PARAMS,
    }
    if not enable_thinking:
        payload["chat_template_kwargs"] = {"enable_thinking": False}

    t0 = time.monotonic()
    collected: list[str] = []
    chunk_count = 0

    with requests.post(url, json=payload, stream=True, timeout=(15, 600)) as resp:
        resp.raise_for_status()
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


class PipelineManager:
    """Owns llama-server lifecycle, active job coordination, and rendered MP3 registry."""

    def __init__(self, llm_port: int = 8080, ngl: int | None = None) -> None:
        self.llm_port = llm_port
        self.ngl = ngl
        self.llm_base_url = f"http://127.0.0.1:{llm_port}"
        self._lock = threading.Lock()
        self._sample_lock = threading.Lock()
        self._llama_proc: subprocess.Popen[bytes] | None = None
        self._active_job_id: str | None = None
        self._jobs: dict[str, JobState] = {}
        self._audio_tokens: dict[str, Path] = {}

    def get_vram(self) -> dict[str, int] | None:
        vram = session_mod.query_vram_mib()
        if not vram:
            return None
        used, total = vram
        return {"used_mib": used, "total_mib": total, "free_mib": total - used}

    def is_llm_running(self) -> bool:
        return session_mod.is_server_healthy(self.llm_base_url)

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
        token = uuid.uuid4().hex
        with self._lock:
            self._audio_tokens[token] = mp3_path.resolve()
        return token

    def resolve_audio(self, token: str) -> Path | None:
        with self._lock:
            return self._audio_tokens.get(token)

    def _acquire_job(self, kind: Literal["generate", "render"]) -> JobState:
        with self._lock:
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

    def ensure_llama_running(self, job: JobState) -> None:
        if self.is_llm_running():
            job.stage = "Connected to running llama-server"
            job.emit("status", {"stage": job.stage, "log": f"Reusing llama-server at {self.llm_base_url}."})
            return

        job.stage = "Starting llama-server and loading Gemma 4 into VRAM..."
        job.emit("status", {"stage": job.stage, "log": "Starting llama-server (this can take ~15-40s on first run)..."})
        proc, log_path = session_mod.start_llama_server(port=self.llm_port, ngl=self.ngl)
        with self._lock:
            self._llama_proc = proc

        deadline = time.monotonic() + 240.0
        while time.monotonic() < deadline:
            if job.cancel_event.is_set():
                self.stop_llama(kill_any_running=False)
                raise InterruptedError("Generation cancelled while loading llama-server.")
            if proc.poll() is not None:
                raise RuntimeError(
                    f"llama-server exited prematurely (code {proc.returncode}). Check {log_path}."
                )
            if self.is_llm_running():
                job.stage = "llama-server ready"
                job.emit("status", {"stage": job.stage, "log": "llama-server is ready."})
                return
            time.sleep(1.5)

        raise RuntimeError(f"Timed out waiting for llama-server at {self.llm_base_url}.")

    def stop_llama(self, kill_any_running: bool = True) -> dict[str, int] | None:
        with self._lock:
            proc = self._llama_proc
            self._llama_proc = None
        if proc is not None or (kill_any_running and self.is_llm_running()):
            session_mod.stop_llama_server(proc, kill_any_running=kill_any_running)
        return self.get_vram()

    def start_generate_job(self, req: GenerateRequest) -> JobState:
        job = self._acquire_job("generate")
        thread = threading.Thread(target=self._run_generate, args=(job, req), daemon=True)
        thread.start()
        return job

    def _run_generate(self, job: JobState, req: GenerateRequest) -> None:
        try:
            self.ensure_llama_running(job)
            length_key, _ = gen_mod.resolve_length_preset(
                length=req.length,
                max_tokens=req.max_tokens,
            )

            brief: gen_mod.SessionBrief | None = None
            if req.mode == "brief":
                brief = try_parse_structured_brief(req.prompt)
                if brief is None:
                    raise ValueError(
                        "Brief mode requires '## Sections' with '### <section>' headings (or multiple '## ' sections). "
                        "Switch to Auto or Freeform mode for plain prompts."
                    )
            elif req.mode == "auto":
                brief = try_parse_structured_brief(req.prompt)

            if brief is not None:
                scaled_brief = gen_mod.apply_brief_options(
                    brief,
                    length_key=length_key,
                    no_intro_outro=req.no_intro_outro,
                )
                raw_script = self._generate_from_brief(
                    job,
                    req,
                    scaled_brief,
                    no_intro_outro=req.no_intro_outro,
                )
            elif length_key == "long":
                raw_script = self._generate_long_freeform(job, req)
            else:
                raw_script = self._generate_freeform(job, req, length_key=length_key)

            final_script = raw_script.strip() + "\n"
            lint_info: dict[str, Any] = {"fixes": [], "warnings": [], "errors": [], "applied": False}
            if req.auto_lint:
                job.stage = "Linting generated script..."
                job.emit("status", {"stage": job.stage, "log": "Running lint auto-fix on generated script..."})
                fixed, fixes, warnings, errors = lint_mod.lint_script(final_script)
                final_script = fixed
                lint_info = {
                    "fixes": fixes,
                    "warnings": warnings,
                    "errors": errors,
                    "applied": True,
                }

            stats = compute_script_stats(final_script)
            job.stage = "Generation complete"
            job.progress = 1.0
            job.finish(
                "done",
                result={
                    "script": final_script,
                    "mode_used": "brief" if brief is not None else "freeform",
                    "length_used": length_key,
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

    def _generate_freeform(
        self,
        job: JobState,
        req: GenerateRequest,
        length_key: str = "standard",
    ) -> str:
        _, preset = gen_mod.resolve_length_preset(length=length_key)
        job.stage = f"Generating {preset['label'].lower()} script..."
        job.progress = None
        chain_note = ", seamless chain" if req.no_intro_outro else ""
        job.emit(
            "status",
            {
                "stage": job.stage,
                "log": f"Streaming response from Gemma 4 ({preset['label'].lower()} freeform{chain_note}, target ~{preset['target_words']} words)...",
            },
        )

        user_prompt = gen_mod.build_freeform_user_prompt(
            prompt=req.prompt,
            style=req.style,
            length_key=length_key,
            no_intro_outro=req.no_intro_outro,
        )
        effective_max_tokens = req.max_tokens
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
                    system_prompt=req.system_prompt.strip(),
                    user_prompt=user_prompt,
                    max_tokens=effective_max_tokens,
                    cancel_event=job.cancel_event,
                    on_token=lambda tok: job.emit("token", {"text": tok}),
                )
                tps = chunks / elapsed if elapsed > 0 else 0.0
                job.emit(
                    "status",
                    {
                        "stage": "Script generated",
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

    def _generate_long_freeform(self, job: JobState, req: GenerateRequest) -> str:
        """Expand a freeform prompt into a multi-section plan (~1150 words) and stream section-by-section."""
        job.stage = "Planning long session structure..."
        job.progress = 0.03
        job.emit(
            "status",
            {
                "stage": job.stage,
                "progress": job.progress,
                "log": f"Expanding prompt into a multi-section long-session plan ({req.style}, chain={req.no_intro_outro})...",
            },
        )

        planner_sys, planner_user = gen_mod.build_long_outline_prompts(
            prompt=req.prompt,
            style=req.style,
            no_intro_outro=req.no_intro_outro,
        )
        planned_brief: gen_mod.SessionBrief | None = None
        try:
            outline_text, _, elapsed = stream_chat_completion(
                base_url=self.llm_base_url,
                system_prompt=planner_sys,
                user_prompt=planner_user,
                max_tokens=1024,
                cancel_event=job.cancel_event,
                on_token=lambda _tok: None,
            )
            parsed = try_parse_structured_brief(outline_text)
            if parsed is not None and len(parsed.sections) >= 3:
                planned_brief = gen_mod.apply_brief_options(
                    parsed,
                    length_key="standard",
                    no_intro_outro=req.no_intro_outro,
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
                    "stage": "Using fallback long-session plan...",
                    "log": f"Outline planner fallback ({exc}); using structured template.",
                },
            )

        if planned_brief is None:
            planned_brief = gen_mod.build_fallback_long_brief(
                prompt=req.prompt,
                style=req.style,
                no_intro_outro=req.no_intro_outro,
            )

        return self._generate_from_brief(
            job,
            req,
            planned_brief,
            no_intro_outro=req.no_intro_outro,
        )

    def _generate_from_brief(
        self,
        job: JobState,
        req: GenerateRequest,
        brief: gen_mod.SessionBrief,
        no_intro_outro: bool = False,
    ) -> str:
        total = len(brief.sections)
        generated: list[tuple[str, str]] = []
        job.emit(
            "status",
            {
                "stage": f"Generating {total} sections",
                "log": f"Generating '{brief.title}' section-by-section ({total} sections)...",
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
                no_intro_outro=no_intro_outro,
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
                        system_prompt=req.system_prompt.strip(),
                        user_prompt=user_prompt,
                        max_tokens=max_tokens,
                        cancel_event=job.cancel_event,
                        on_token=lambda tok: job.emit("token", {"text": tok}),
                    )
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

    def ensure_voice_sample(self, voice_id: str) -> Path:
        """Return the cached sample MP3 for voice_id, synthesizing it on-demand if missing."""
        vid = voice_id.strip().lower()
        if vid not in FEMALE_VOICE_IDS:
            raise HTTPException(
                status_code=400,
                detail=f"Unsupported voice '{voice_id}'. Allowed female voices: {', '.join(sorted(FEMALE_VOICE_IDS))}.",
            )
        target = voice_sample_path(vid)
        if target.is_file():
            return target

        with self._sample_lock:
            if target.is_file():
                return target

            active = self.get_active_job()
            if active is not None:
                raise HTTPException(
                    status_code=409,
                    detail=f"Cannot generate a voice sample while a {active.kind} job is running.",
                )

            if self._llama_proc is not None or self.is_llm_running():
                self.stop_llama(kill_any_running=True)

            VOICE_SAMPLES_DIR.mkdir(parents=True, exist_ok=True)
            voice_meta = FEMALE_VOICES_BY_ID[vid]
            sample_script = f"[style: {VOICE_SAMPLE_STYLE}]\n{voice_meta['sample_text']}\n"

            with tempfile.TemporaryDirectory(prefix=f"hypno_sample_{vid}_") as tmpdir:
                tmp_script = Path(tmpdir) / f"{vid}_sample.txt"
                tmp_mp3 = Path(tmpdir) / f"{vid}.mp3"
                tmp_script.write_text(sample_script, encoding="utf-8")

                cmd = [
                    sys.executable,
                    "-u",
                    str(PROJECT_ROOT / "render.py"),
                    str(tmp_script),
                    "-o",
                    str(tmp_mp3),
                    "--voice",
                    vid,
                    "--bed",
                    "none",
                ]
                proc = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    cwd=str(PROJECT_ROOT),
                    check=False,
                    timeout=300,
                )
                if proc.returncode != 0 or not tmp_mp3.is_file():
                    tail = (proc.stderr or proc.stdout or "").strip().splitlines()[-6:]
                    detail = "\n".join(tail) or f"render.py exited with code {proc.returncode}"
                    raise RuntimeError(f"Failed to generate voice sample for '{vid}': {detail}")

                final_tmp = target.with_suffix(".tmp.mp3")
                final_tmp.write_bytes(tmp_mp3.read_bytes())
                final_tmp.replace(target)

            return target

    def start_render_job(self, req: RenderRequest) -> JobState:
        voice = (req.voice or "").strip().lower() or get_default_voice()
        if voice not in FEMALE_VOICE_IDS:
            raise HTTPException(
                status_code=400,
                detail=f"Unsupported voice '{req.voice}'. Allowed female voices: {', '.join(sorted(FEMALE_VOICE_IDS))}.",
            )
        req.voice = voice
        job = self._acquire_job("render")
        thread = threading.Thread(target=self._run_render, args=(job, req), daemon=True)
        thread.start()
        return job

    def _run_render(self, job: JobState, req: RenderRequest) -> None:
        try:
            script_text = req.script.strip()
            if not script_text:
                raise ValueError("Script is empty. Generate or enter a script before rendering.")

            lint_info: dict[str, Any] = {"fixes": [], "warnings": [], "errors": [], "applied": False}
            if req.auto_lint:
                job.stage = "Linting script before render..."
                job.emit("status", {"stage": job.stage, "log": "Running lint auto-fix..."})
                fixed, fixes, warnings, errors = lint_mod.lint_script(script_text)
                lint_info = {
                    "fixes": fixes,
                    "warnings": warnings,
                    "errors": errors,
                    "applied": True,
                }
                if errors:
                    raise ValueError("Lint found blocking errors: " + "; ".join(errors))
                script_text = fixed
                if fixes:
                    job.emit("status", {"stage": job.stage, "log": f"Applied {len(fixes)} auto-fix(es)."})

            # Prepare output path & save working script copy
            out_dir = Path(req.output_dir.strip()) if req.output_dir.strip() else DEFAULT_OUTPUT_DIR
            out_dir.mkdir(parents=True, exist_ok=True)
            safe_filename = sanitize_mp3_filename(req.filename)
            output_mp3 = (out_dir / safe_filename).resolve()

            SCRIPTS_DIR.mkdir(parents=True, exist_ok=True)
            script_path = (SCRIPTS_DIR / f"{output_mp3.stem}.txt").resolve()
            script_path.write_text(script_text.rstrip() + "\n", encoding="utf-8")

            # Critical VRAM handoff: stop llama-server before loading Qwen3-TTS
            if self._llama_proc is not None or self.is_llm_running():
                job.stage = "Stopping llama-server to free VRAM for TTS..."
                job.emit("status", {"stage": job.stage, "log": "Stopping llama-server to release GPU VRAM..."})
                vram_after = self.stop_llama(kill_any_running=True)
                if vram_after:
                    job.emit(
                        "status",
                        {
                            "stage": "VRAM freed, launching Qwen3-TTS...",
                            "log": f"VRAM after stopping LLM: {vram_after['used_mib']} / {vram_after['total_mib']} MiB used.",
                        },
                    )

            if job.cancel_event.is_set():
                raise InterruptedError("Render cancelled by user.")

            voice = (req.voice or get_default_voice()).strip().lower()
            cmd = [
                sys.executable,
                "-u",
                str(PROJECT_ROOT / "render.py"),
                str(script_path),
                "-o",
                str(output_mp3),
                "--voice",
                voice,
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
            if req.export_flac:
                cmd.append("--flac")

            job.stage = f"Rendering MP3 ({voice})..."
            job.progress = 0.02
            job.emit(
                "status",
                {
                    "stage": job.stage,
                    "progress": job.progress,
                    "log": f"Starting Qwen3-TTS render -> {output_mp3}",
                },
            )

            env = os.environ.copy()
            env["PYTHONUNBUFFERED"] = "1"
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                cwd=str(PROJECT_ROOT),
                env=env,
            )
            with job.lock:
                job.subprocess = proc

            to_synthesize: int | None = None
            last_lines: list[str] = []

            assert proc.stdout is not None
            for raw_line in proc.stdout:
                line = raw_line.rstrip()
                if not line:
                    continue
                last_lines.append(line)
                if len(last_lines) > 25:
                    last_lines.pop(0)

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
                    job.stage = "Loading Qwen3-TTS onto GPU..."
                    job.progress = 0.06
                elif "Applying light vocal reverb" in line:
                    job.stage = "Applying vocal reverb..."
                    job.progress = 0.88
                elif "Mixing " in line and "background bed" in line:
                    job.stage = "Mixing background audio bed..."
                    job.progress = 0.91
                elif "Normalizing to -16 LUFS" in line:
                    job.stage = "Normalizing & encoding MP3..."
                    job.progress = 0.95

                job.emit("status", {"stage": job.stage, "progress": job.progress, "log": line})

            return_code = proc.wait()
            with job.lock:
                job.subprocess = None

            if job.cancel_event.is_set():
                raise InterruptedError("Render cancelled by user.")
            if return_code != 0:
                tail = "\n".join(last_lines[-8:])
                raise RuntimeError(f"render.py exited with code {return_code}.\n{tail}")
            if not output_mp3.exists():
                raise RuntimeError(f"Render finished but MP3 was not found at {output_mp3}.")

            audio_token = self.register_audio(output_mp3)
            file_size = output_mp3.stat().st_size
            job.stage = "MP3 ready"
            job.progress = 1.0
            job.finish(
                "done",
                result={
                    "output_mp3": str(output_mp3),
                    "filename": output_mp3.name,
                    "output_dir": str(output_mp3.parent),
                    "script_path": str(script_path),
                    "script": script_text,
                    "audio_url": f"/api/audio/{audio_token}",
                    "file_size_bytes": file_size,
                    "voice": voice,
                    "lint": lint_info,
                    "vram": self.get_vram(),
                },
            )
        except InterruptedError as exc:
            job.finish("cancelled", error=str(exc))
        except Exception as exc:
            job.finish("error", error=str(exc))
        finally:
            self._release_job(job)

    def cancel_job(self, job_id: str) -> bool:
        job = self.get_job(job_id)
        if job is None or job.status != "running":
            return False
        job.cancel_event.set()
        with job.lock:
            proc = job.subprocess
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
        return True

    def shutdown(self) -> None:
        if self._llama_proc is not None and self._llama_proc.poll() is None:
            self.stop_llama(kill_any_running=False)


# --- Pydantic Request Schemas ---


class SaveSystemPromptRequest(BaseModel):
    style: Literal["classic", "mantra", "identity"] = "classic"
    variant: Literal["full", "compact"] = "full"
    content: str


class GenerateRequest(BaseModel):
    prompt: str = Field(..., min_length=1)
    system_prompt: str = Field(..., min_length=1)
    style: Literal["classic", "mantra", "identity"] = "classic"
    mode: Literal["auto", "freeform", "brief"] = "auto"
    max_tokens: int = Field(default=3072, ge=256, le=8192)
    length: Literal["short", "standard", "long"] | None = None
    no_intro_outro: bool = False
    auto_lint: bool = True


class LintRequest(BaseModel):
    script: str


class SaveScriptRequest(BaseModel):
    filename: str = Field(..., min_length=1)
    script: str


class SavePromptRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    prompt: str = Field(..., min_length=1)
    style: Literal["classic", "mantra", "identity"] = "classic"
    mode: Literal["auto", "freeform", "brief"] = "auto"
    max_tokens: int = Field(default=3072, ge=256, le=8192)
    length: Literal["short", "standard", "long"] | None = None
    no_intro_outro: bool = False


class PickFolderRequest(BaseModel):
    initial_dir: str | None = None


class OpenFolderRequest(BaseModel):
    path: str = Field(..., min_length=1)


class SetDefaultVoiceRequest(BaseModel):
    voice: str = Field(..., min_length=1)


class RenderRequest(BaseModel):
    script: str = Field(..., min_length=1)
    output_dir: str = str(DEFAULT_OUTPUT_DIR)
    filename: str = Field(..., min_length=1)
    voice: str | None = None
    auto_lint: bool = True
    reverb: bool = False
    bed: Literal["none", "pink", "binaural"] = "none"
    beat_hz: float = Field(default=6.0, ge=1.0, le=40.0)
    bed_db: float = Field(default=-24.0, ge=-45.0, le=-6.0)
    line_gap: float = Field(default=0.6, ge=0.0, le=5.0)
    para_gap: float = Field(default=1.2, ge=0.0, le=10.0)
    export_flac: bool = False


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

    @application.get("/api/status")
    def api_status() -> dict[str, Any]:
        active = mgr.get_active_job()
        return {
            "vram": mgr.get_vram(),
            "llm_running": mgr.is_llm_running(),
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
            "female_voices": build_voices_payload(),
            "default_style": DEFAULT_SESSION_STYLE,
            "session_styles": SESSION_STYLES,
            "saved_prompts": list_saved_prompts(),
            "briefs": list_files_sorted(BRIEFS_DIR, ".md"),
            "scripts": list_files_sorted(SCRIPTS_DIR, ".txt"),
        }

    @application.put("/api/voices/default")
    def api_set_default_voice(req: SetDefaultVoiceRequest) -> dict[str, Any]:
        default_voice = set_default_voice(req.voice)
        return {
            "default_voice": default_voice,
            "female_voices": build_voices_payload(),
        }

    @application.get("/api/voices/{voice_id}/sample")
    async def api_voice_sample(voice_id: str) -> FileResponse:
        vid = voice_id.strip().lower()
        if vid not in FEMALE_VOICE_IDS:
            raise HTTPException(
                status_code=400,
                detail=f"Unsupported voice '{voice_id}'. Allowed female voices: {', '.join(sorted(FEMALE_VOICE_IDS))}.",
            )
        cached = voice_sample_path(vid)
        if not cached.is_file():
            try:
                cached = await asyncio.to_thread(mgr.ensure_voice_sample, vid)
            except HTTPException:
                raise
            except Exception as exc:
                raise HTTPException(status_code=500, detail=str(exc)) from exc
        return FileResponse(
            cached,
            media_type="audio/mpeg",
            filename=f"{vid}_sample.mp3",
            headers={"Cache-Control": "no-cache"},
        )

    @application.get("/api/system-prompt")
    def api_get_system_prompt(
        style: Literal["classic", "mantra", "identity"] = Query(default="classic"),
        variant: Literal["full", "compact"] = Query(default="full"),
    ) -> dict[str, Any]:
        key = system_prompt_key(style, variant)
        path = SYSTEM_PROMPT_FILES.get(key)
        if path is None or not path.exists():
            raise HTTPException(status_code=404, detail=f"System prompt file not found for {style}/{variant}.")
        return {
            "style": style,
            "variant": variant,
            "path": str(path),
            "content": path.read_text(encoding="utf-8"),
        }

    @application.put("/api/system-prompt")
    def api_save_system_prompt(req: SaveSystemPromptRequest) -> dict[str, Any]:
        if not req.content.strip():
            raise HTTPException(status_code=400, detail="System prompt cannot be empty.")
        key = system_prompt_key(req.style, req.variant)
        path = SYSTEM_PROMPT_FILES.get(key)
        if path is None:
            raise HTTPException(status_code=404, detail=f"System prompt file not configured for {req.style}/{req.variant}.")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(req.content.rstrip() + "\n", encoding="utf-8")
        return {"saved": True, "style": req.style, "variant": req.variant, "path": str(path)}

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

    @application.get("/api/briefs/{filename}")
    def api_load_brief(filename: str) -> dict[str, Any]:
        path = resolve_safe_child(BRIEFS_DIR, filename)
        return {
            "filename": path.name,
            "stem": path.stem,
            "content": path.read_text(encoding="utf-8"),
        }

    @application.get("/api/scripts/{filename}")
    def api_load_script(filename: str) -> dict[str, Any]:
        path = resolve_safe_child(SCRIPTS_DIR, filename)
        content = path.read_text(encoding="utf-8")
        return {
            "filename": path.name,
            "stem": path.stem,
            "content": content,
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
        path = (SCRIPTS_DIR / cleaned).resolve()
        path.write_text(req.script.rstrip() + "\n", encoding="utf-8")
        return {
            "saved": True,
            "filename": path.name,
            "path": str(path),
            "scripts": list_files_sorted(SCRIPTS_DIR, ".txt"),
        }

    @application.post("/api/lint")
    def api_lint(req: LintRequest) -> dict[str, Any]:
        fixed, fixes, warnings, errors = lint_mod.lint_script(req.script)
        return {
            "fixed_script": fixed,
            "changed": fixed != req.script,
            "fixes": fixes,
            "warnings": warnings,
            "errors": errors,
            "stats": compute_script_stats(fixed),
        }

    @application.post("/api/generate")
    def api_generate(req: GenerateRequest) -> dict[str, Any]:
        job = mgr.start_generate_job(req)
        return {"job_id": job.id, "kind": job.kind}

    @application.post("/api/render")
    def api_render(req: RenderRequest) -> dict[str, Any]:
        job = mgr.start_render_job(req)
        return {"job_id": job.id, "kind": job.kind}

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
        active = mgr.get_active_job()
        if active is not None and active.kind == "generate":
            raise HTTPException(
                status_code=409,
                detail="Cannot stop llama-server while text generation is running. Cancel the job first.",
            )
        vram = mgr.stop_llama(kill_any_running=True)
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
    parser.add_argument("--no-browser", action="store_true", help="Do not auto-open the web browser")
    args = parser.parse_args()

    mgr = PipelineManager(llm_port=args.llm_port, ngl=args.ngl)
    application = create_app(mgr)

    url = f"http://{args.host}:{args.port}"
    print(f"Hypno Studio running at {url}")
    if not args.no_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()

    uvicorn.run(application, host=args.host, port=args.port, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
