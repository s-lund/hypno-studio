"""Shared file layout, speech capabilities and interpreter selection. No GPU imports."""

from __future__ import annotations

import hashlib
import sys
from functools import lru_cache
from pathlib import Path
from typing import Literal

ROOT = Path(__file__).resolve().parent
MODELS = ROOT / "models"
LLAMA_SERVER = ROOT / "bin" / "llama" / "llama-server.exe"
GEMMA = MODELS / "gemma-4-31B-it-abliterated-Q4_K_M.gguf"
QWEN_REPO = "SC117/Qwen4-35B-A3B-abliterated-UD-GGUF"
QWEN_REVISION = "4506910f25535c114bb2139213518677e6c1335e"
QWEN_SHARDS = tuple(
    MODELS / "UD-Q4_K_M" / f"Qwen4-35B-A3B-abliterated-UD-Q4_K_M-{i:05d}-of-00002.gguf"
    for i in (1, 2)
)
CHATTERBOX_REPO = "ResembleAI/chatterbox"
CHATTERBOX_REVISION = "5bb1f6ee58e50c3b8d408bc82a6d3740c2db6e18"
CHATTERBOX_DIR = MODELS / "chatterbox"
CHATTERBOX_PYTHON = ROOT / ".venv-chatterbox" / "Scripts" / "python.exe"
CHATTERBOX_FILES = ("ve.safetensors", "t3_cfg.safetensors", "s3gen.safetensors", "tokenizer.json", "conds.pt")
TURBO_REPO = "ResembleAI/chatterbox-turbo"
TURBO_REVISION = "749d1c1a46eb10492095d68fbcf55691ccf137cd"
TURBO_DIR = MODELS / "chatterbox-turbo"
TURBO_FILES = ("ve.safetensors", "conds.pt", "merges.txt", "vocab.json", "tokenizer_config.json",
               "special_tokens_map.json", "added_tokens.json", "t3_turbo_v1.safetensors", "s3gen_meanflow.safetensors")
QWEN_TTS_REPO = "Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice"
VOICE_DIR = ROOT / "voices"
MAX_REFERENCE_BYTES = 12 * 1024 * 1024

LlmId = Literal["gemma4", "qwen4"]
DEFAULT_LLM: LlmId = "qwen4" if all(p.is_file() for p in QWEN_SHARDS) else "gemma4"
TtsId = Literal["qwen3", "chatterbox", "turbo"]
Profile = Literal["balanced", "speed", "background"]
PROFILES = ("balanced", "speed", "background")
LLMS = {"gemma4": "Gemma 4 · 31B", "qwen4": "Qwen4 · 35B A3B"}
TTS = {"qwen3": "Qwen3-TTS", "chatterbox": "Chatterbox", "turbo": "Chatterbox Turbo"}
DEFAULT_VOICES = {"qwen3": "serena", "chatterbox": "builtin", "turbo": "builtin"}
QWEN_VOICES = {
    "serena": ("Serena", "Warm and gentle"),
    "vivian": ("Vivian", "Bright with a slight edge"),
    "sohee": ("Sohee", "Warm and expressive"),
    "ono_anna": ("Ono Anna", "Light and playful"),
    "aiden": ("Aiden", "Clear and relaxed"),
    "dylan": ("Dylan", "Youthful and natural"),
    "eric": ("Eric", "Low and mellow"),
    "ryan": ("Ryan", "Dynamic and rhythmic"),
    "uncle_fu": ("Uncle Fu", "Seasoned and resonant"),
}


def llm_files(model: LlmId) -> tuple[Path, ...]:
    return QWEN_SHARDS if model == "qwen4" else (GEMMA,)


def chatterbox_installed(engine: TtsId = "chatterbox") -> bool:
    packages = CHATTERBOX_PYTHON.parents[1] / "Lib" / "site-packages"
    return CHATTERBOX_PYTHON.is_file() and all(
        (packages / name).is_file()
        for name in ("chatterbox/tts_turbo.py" if engine == "turbo" else "chatterbox/tts.py", "torch/__init__.py", "transformers/__init__.py")
    )


def render_python(engine: TtsId) -> str:
    if engine != "qwen3":
        if not chatterbox_installed(engine):
            raise FileNotFoundError(f"Run .\\setup_models.ps1 -Model {engine} first.")
        return str(CHATTERBOX_PYTHON)
    return sys.executable


def missing_chatterbox_files(engine: TtsId = "chatterbox") -> list[str]:
    if engine == "turbo":
        return [name for name in TURBO_FILES if not (TURBO_DIR / name).is_file()]
    return [name for name in CHATTERBOX_FILES if not (CHATTERBOX_DIR / name).is_file()]


def reference_id(data: bytes) -> str:
    return "ref_" + hashlib.sha256(data).hexdigest()[:24]


@lru_cache(maxsize=256)
def _wav_id(path: Path, size: int, modified_ns: int) -> str:
    # Metadata is part of the memoization key. Avoid re-reading every WAV on status refresh.
    return reference_id(path.read_bytes())


def turbo_compatible(path: Path) -> bool:
    import soundfile as sf

    try:
        return sf.info(path).duration > 5
    except (OSError, RuntimeError):
        return False


def reference_voices(engine: TtsId = "chatterbox") -> dict[str, Path]:
    """Resolve opaque voice IDs only from local WAV files. Changing audio invalidates caches."""
    voices = {}
    for path in sorted(VOICE_DIR.glob("*.wav")):
        try:
            stat = path.stat()
            if path.is_symlink() or not path.is_file() or stat.st_size > MAX_REFERENCE_BYTES:
                continue
            if engine == "turbo" and not turbo_compatible(path):
                continue
            voices.setdefault(_wav_id(path, stat.st_size, stat.st_mtime_ns), path)
        except OSError:
            continue  # Recording was moved or is still being written.
    return voices


def voice_choices(engine: TtsId) -> dict[str, tuple[str, str]]:
    if engine == "qwen3":
        return QWEN_VOICES
    return {
        "builtin": ("Original", "Built-in English voice"),
        **{key: (path.stem, "Local WAV reference") for key, path in reference_voices(engine).items()},
    }
