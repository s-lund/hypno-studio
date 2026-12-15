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


_CONTRACTIONS: dict[str, str] = {
    "i'm": "i am",
    "you're": "you are",
    "we're": "we are",
    "they're": "they are",
    "isn't": "is not",
    "aren't": "are not",
    "wasn't": "was not",
    "weren't": "were not",
    "don't": "do not",
    "doesn't": "does not",
    "didn't": "did not",
    "can't": "can not",
    "cannot": "can not",
    "won't": "will not",
    "wouldn't": "would not",
    "couldn't": "could not",
    "shouldn't": "should not",
    "mustn't": "must not",
    "haven't": "have not",
    "hasn't": "has not",
    "hadn't": "had not",
    "i'll": "i will",
    "you'll": "you will",
    "we'll": "we will",
    "they'll": "they will",
    "it'll": "it will",
    "that'll": "that will",
    "he'll": "he will",
    "she'll": "she will",
    "i've": "i have",
    "you've": "you have",
    "we've": "we have",
    "they've": "they have",
    "could've": "could have",
    "would've": "would have",
    "should've": "should have",
    "let's": "let us",
    "it's": "it is",
    "that's": "that is",
    "there's": "there is",
    "here's": "here is",
    "what's": "what is",
    "who's": "who is",
    "he's": "he is",
    "she's": "she is",
}

_SPELLING_EQUIVALENTS: dict[str, str] = {
    "ok": "okay",
    "alright": "allright",
    "grey": "gray",
    "towards": "toward",
    "forwards": "forward",
    "backwards": "backward",
    "upwards": "upward",
    "downwards": "downward",
    "inwards": "inward",
    "outwards": "outward",
    "dreamt": "dreamed",
    "leant": "leaned",
    "colour": "color",
    "colours": "colors",
    "centre": "center",
    "favour": "favor",
    "favourite": "favorite",
    "realise": "realize",
    "realised": "realized",
    "realising": "realizing",
    "recognise": "recognize",
    "recognised": "recognized",
    "emphasise": "emphasize",
    "visualise": "visualize",
    "visualising": "visualizing",
    "hypnotise": "hypnotize",
    "hypnotised": "hypnotized",
    "theatre": "theater",
}

_ONES = (
    "zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine",
    "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen",
    "seventeen", "eighteen", "nineteen",
)
_TENS = ("", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety")
_ORDINALS: dict[int, str] = {
    1: "first", 2: "second", 3: "third", 4: "fourth", 5: "fifth",
    6: "sixth", 7: "seventh", 8: "eighth", 9: "ninth", 10: "tenth",
    11: "eleventh", 12: "twelfth", 13: "thirteenth", 14: "fourteenth", 15: "fifteenth",
    16: "sixteenth", 17: "seventeenth", 18: "eighteenth", 19: "nineteenth", 20: "twentieth",
}
_ORDINAL_RE = re.compile(r"^(\d+)(?:st|nd|rd|th)$")


def _number_to_words(n: int) -> list[str]:
    if n < 20:
        return [_ONES[n]]
    if n < 100:
        tens, rem = divmod(n, 10)
        return [_TENS[tens]] if rem == 0 else [_TENS[tens], _ONES[rem]]
    if n < 1000:
        hundreds, rem = divmod(n, 100)
        parts = [_ONES[hundreds], "hundred"]
        if rem:
            parts.extend(_number_to_words(rem))
        return parts
    return [str(n)]


def _normalize_tokens(text: str) -> list[str]:
    cleaned = text.lower().replace("’", "'").replace("‘", "'")
    # Expand common English contractions before stripping punctuation so
    # Whisper outputs like "you are" match scripted "you're".
    cleaned = re.sub(
        r"\b[a-z]+(?:'[a-z]+)?\b",
        lambda m: _CONTRACTIONS.get(m.group(0), m.group(0)),
        cleaned,
    )
    cleaned = cleaned.replace("'", "")
    raw_tokens = re.findall(r"[a-z0-9]+", cleaned)
    result: list[str] = []
    for tok in raw_tokens:
        if tok.isdigit():
            val = int(tok)
            if 0 <= val <= 999:
                result.extend(_number_to_words(val))
            else:
                result.append(tok)
            continue
        m_ord = _ORDINAL_RE.match(tok)
        if m_ord:
            val = int(m_ord.group(1))
            if val in _ORDINALS:
                result.append(_ORDINALS[val])
                continue
        result.append(_SPELLING_EQUIVALENTS.get(tok, tok))
    return result


def signal_issues(audio, sr, text, speed):
    duration = len(audio) / sr
    if not duration or not np.isfinite(audio).all():
        return ["Missing or invalid audio"]
    issues = []
    peak = np.max(np.abs(audio))
    if peak < 0.01 or np.sqrt(np.mean(audio**2)) < 0.002:
        issues.append("Very quiet or silent")
    words = len(text.split())
    min_duration = 0.2 if words <= 1 else 0.3
    if duration < min_duration:
        issues.append("Unusually short")
    if np.count_nonzero(np.abs(audio) >= 0.999) >= max(3, sr // 1000):
        issues.append("Possible clipping")
    if words >= 4:
        rate = 60 * words / (duration * speed)
        if rate > 260 or rate < 25:
            issues.append("Unusually fast" if rate > 260 else "Unusually slow")
    # Inspect pauses within speech only. Script pauses and gaps are added separately.
    frame = max(1, sr // 50)
    blocks = len(audio) // frame
    if blocks >= 85:
        levels = np.max(np.abs(audio[:blocks * frame].reshape(blocks, frame)), axis=1)
        active = np.flatnonzero(levels > max(0.003, peak * 0.01))
        if np.any(np.diff(active) > 85 / speed):
            issues.append("Long silence within the line")
    return issues


def word_issues(expected, heard):
    wanted, actual = _normalize_tokens(expected), _normalize_tokens(heard)
    if not wanted:
        return []
    if not actual:
        return ["No speech recognized"]
    if wanted == actual or "".join(wanted) == "".join(actual):
        return []
    # Keep even a one-word omission visible, while ignoring pure compound-word
    # boundary splits/merges (e.g. "in to" vs "into", "all right" vs "alright").
    changes: set[str] = set()
    for op, i1, i2, j1, j2 in SequenceMatcher(None, wanted, actual, autojunk=False).get_opcodes():
        if op == "equal":
            continue
        if op == "replace" and "".join(wanted[i1:i2]) == "".join(actual[j1:j2]):
            continue
        changes.add(op)
    if not changes:
        return []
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
