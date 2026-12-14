"""Local checks on individual spoken lines before adding music or effects."""
from __future__ import annotations

import hashlib
import json
import re
import uuid
from difflib import SequenceMatcher
from pathlib import Path

import numpy as np
import soundfile as sf


def signal_issues(audio, sr, text, speed):
    duration = len(audio) / sr
    if not duration or not np.isfinite(audio).all():
        return ["Missing or invalid audio"]
    issues = []
    peak = np.max(np.abs(audio))
    if peak < 0.01 or np.sqrt(np.mean(audio**2)) < 0.002:
        issues.append("Very quiet or silent")
    if duration < 0.3:
        issues.append("Unusually short")
    if np.count_nonzero(np.abs(audio) >= 0.999) >= max(3, sr // 1000):
        issues.append("Possible clipping")
    words = len(text.split())
    if words >= 4:
        rate = 60 * words / (duration * speed)
        if rate > 260 or rate < 40:
            issues.append("Unusually fast" if rate > 260 else "Unusually slow")
    # Inspect pauses within speech only. Script pauses and gaps are added separately.
    frame = max(1, sr // 50)
    blocks = len(audio) // frame
    if blocks >= 75:
        levels = np.max(np.abs(audio[:blocks * frame].reshape(blocks, frame)), axis=1)
        active = np.flatnonzero(levels > max(0.003, peak * 0.01))
        if np.any(np.diff(active) > 75 / speed):
            issues.append("Long silence within the line")
    return issues


def word_issues(expected, heard):
    def tokens(text):
        return re.findall(r"[a-z0-9]+", text.lower().replace("’", "").replace("'", ""))

    wanted, actual = tokens(expected), tokens(heard)
    if not wanted:
        return []
    if not actual:
        return ["No speech recognized"]
    if wanted == actual:
        return []
    # Keep even a one-word omission visible. Recognition errors are possible.
    changes = {op for op, *_ in SequenceMatcher(None, wanted, actual, autojunk=False).get_opcodes()}
    if "replace" in changes:
        return ["Possible wording change"]
    issues = []
    if "delete" in changes:
        issues.append("Possibly missing words")
    if "insert" in changes:
        issues.append("Possible extra or repeated words")
    return issues


def clip_signature(audio, sr):
    return hashlib.sha256(str(sr).encode() + audio.astype("<f4", copy=False).tobytes()).hexdigest()


class Reviewer:
    """Load Whisper only on the first uncached clip. No network required."""

    def __init__(self, directory: Path, model_dir: Path, words: bool, prefer_cuda=False):
        self.directory = directory
        self.directory.mkdir(parents=True, exist_ok=True)
        self.model_dir = model_dir
        self.words = words
        self.prefer_cuda = prefer_cuda
        self.model = None
        self.warning = None

    def _transcribe(self, audio, sr):
        import soxr
        from faster_whisper import WhisperModel

        if self.model is None:
            device = "cpu"
            if self.prefer_cuda:
                import torch

                if torch.cuda.mem_get_info()[0] >= 2 * 1024**3:
                    device = "cuda"
            self.model = WhisperModel("base.en", device=device,
                                      compute_type="float16" if device == "cuda" else "int8",
                                      cpu_threads=4, local_files_only=True, download_root=str(self.model_dir))
        segments, _ = self.model.transcribe(soxr.resample(audio, sr, 16000), language="en",
                                           beam_size=1, condition_on_previous_text=False, temperature=0)
        return " ".join(s.text.strip() for s in segments).strip()

    def inspect(self, record, audio, sr):
        issues = signal_issues(audio, sr, record["text"], record["speed"])
        signature = clip_signature(audio, sr)
        wav = self.directory / f"{signature}.wav"
        if not wav.is_file():
            tmp = self.directory / f"{uuid.uuid4().hex}.wav"
            # Preview peaks may exceed PCM range before mastering. Keep their shape.
            sf.write(tmp, audio / max(1.0, float(np.max(np.abs(audio)))), sr, subtype="PCM_16")
            tmp.replace(wav)
        record.update(clip=signature, issues=issues, transcript=None)
        if not self.words:
            return
        path = wav.with_suffix(".base-en-v1.json")
        try:
            heard = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(heard, str):
                raise ValueError("Invalid transcript")
        except (OSError, ValueError):
            if self.warning:
                return
            try:
                try:
                    heard = self._transcribe(audio, sr)
                except RuntimeError:
                    if not self.prefer_cuda:
                        raise
                    self.model = None
                    self.prefer_cuda = False
                    print("Retrying transcription on CPU.")
                    heard = self._transcribe(audio, sr)
            except Exception as exc:
                print(f"[WARN] Local transcription unavailable ({exc}).")
                self.warning = "Some lines have audio checks only. Local Whisper base.en was unavailable."
                return
            try:
                tmp = self.directory / f"{uuid.uuid4().hex}.tmp"
                tmp.write_text(json.dumps(heard), encoding="utf-8")
                tmp.replace(path)
            except OSError as exc:
                print(f"[WARN] Could not cache transcript ({exc}).")
        record["transcript"] = heard
        issues.extend(word_issues(record["text"], heard))
