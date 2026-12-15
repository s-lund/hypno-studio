"""Local Studio export sets and resumable speech reviews."""
from __future__ import annotations

import hashlib
import os
import re
import uuid
from collections import defaultdict, deque
from contextlib import contextmanager
from difflib import SequenceMatcher
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

import audio_layers
import model_catalog as catalog
import vocal_echo


def available_stem(stem: str, scripts: Path, output: Path | None = None) -> str:
    """Keep the same suffix across directories, even for an MP3-only export."""
    candidate = stem
    version = 1
    while True:
        paths = [scripts / f"{candidate}.txt", scripts / f"{candidate}.prompt.json"]
        if output is not None:
            paths.extend(output / f"{candidate}.{ext}" for ext in ("mp3", "flac"))
        if not any(os.path.lexists(p) for p in paths):
            return candidate
        version += 1
        candidate = f"{stem}-{version}"


@contextmanager
def publish_files(files: list[tuple[Path, Path]]):
    """Publish complete files on their own volumes. Roll back only our new files."""
    for source, target in files:
        if not source.is_file() or not source.stat().st_size:
            raise RuntimeError(f"Render did not produce {target.name}.")
    published = []
    try:
        for source, target in files:
            # Unlike replace(), these operations fail if a file appeared during encoding.
            if os.name == "nt":
                source.rename(target)
            else:
                os.link(source, target)
            published.append(target)
        yield
    except Exception:
        for target in reversed(published):
            target.unlink(missing_ok=True)
        raise


class PromptSource(BaseModel):
    prompt: str = Field(min_length=1, pattern=r"\S")
    mode: Literal["auto", "freeform", "brief"] = "auto"


def script_files(staged: Path, directory: Path, source: PromptSource | None):
    """Keep the original prompt out of the spoken text and publish the pair together."""
    files = [(staged, directory / staged.name)]
    if source:
        metadata = staged.with_suffix(".prompt.json")
        metadata.write_text(source.model_dump_json(), encoding="utf-8")
        files.append((metadata, directory / metadata.name))
    return files


def read_prompt_source(script: Path) -> PromptSource | None:
    metadata = script.with_suffix(".prompt.json")
    try:
        if metadata.is_symlink():
            return None
        return PromptSource.model_validate_json(metadata.read_bytes())
    except (OSError, ValueError):
        return None


class RenderRequest(BaseModel):
    original_prompt: PromptSource | None = None
    review: Literal["off", "quick", "full"] = "off"
    profile: catalog.Profile = "balanced"
    tts: catalog.TtsId = "qwen3"
    exaggeration: float = Field(default=0.5, ge=0.25, le=1)
    cfg_weight: float = Field(default=0.5, ge=0.1, le=1)
    script: str = Field(..., min_length=1)
    output_dir: str = str(Path(__file__).resolve().parent / "output")
    filename: str = Field(..., min_length=1)
    voice: str | None = None
    auto_lint: bool = True
    reverb: bool = False
    echo: bool = False
    echo_delay_ms: int = Field(default=vocal_echo.LONG.delay_ms, ge=40, le=2000)
    echo_db: float = Field(default=vocal_echo.LONG.db, ge=-36, le=-6)
    echo_repeats: int = Field(default=vocal_echo.LONG.repeats, ge=1, le=6)
    bed: Literal["none", "pink", "binaural"] = "none"
    beat_hz: float = Field(default=6.0, ge=1.0, le=40.0)
    bed_db: float = Field(default=-24.0, ge=-45.0, le=-6.0)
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
    line_gap: float = Field(default=0.6, ge=0.0, le=5.0)
    para_gap: float = Field(default=1.2, ge=0.0, le=10.0)
    export_flac: bool = False


Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]


def file_hash(path: Path, memo: dict) -> str:
    if path not in memo:
        with path.open("rb") as stream:
            memo[path] = hashlib.file_digest(stream, "sha256").hexdigest()
    return memo[path]


def align_recordings(old: list[str], new: list[str], *,
                     old_source: tuple[str, list[int]], new_source: tuple[str, list[int]]
                     ) -> tuple[dict[int, int], dict[str, int]]:
    """Map new spoken positions to old ones by default synthesis key, one use per occurrence."""
    # Repeated speech can be distinguished by surrounding pauses, paragraphs and tags.
    # Keep positional matches when the entire spoken sequence is unchanged.
    matches = {}
    if old != new and (len(set(old)) < len(old) or len(set(new)) < len(new)):
        old_text, old_lines = old_source
        new_text, new_lines = new_source
        before = {line: i for i, line in enumerate(old_lines)}
        after = {line: j for j, line in enumerate(new_lines)}
        context = SequenceMatcher(None, old_text.splitlines(), new_text.splitlines(), autojunk=False)
        for a, b, size in context.get_matching_blocks():
            for k in range(1, size + 1):
                i, j = before.get(a + k), after.get(b + k)
                if i is not None and j is not None and old[i] == new[j]:
                    matches[j] = i

    # Match the spoken sequence independently of formatting, then pair moved lines.
    diff = SequenceMatcher(None, old, new, autojunk=False)
    used = set(matches.values())
    for a, b, size in diff.get_matching_blocks():
        for k in range(size):
            if a + k not in used and b + k not in matches:
                matches[b + k] = a + k
                used.add(a + k)
    remaining = defaultdict(deque)
    for i, key in enumerate(old):
        if i not in used:
            remaining[key].append(i)
    for j, key in enumerate(new):
        if j not in matches and remaining[key]:
            matches[j] = remaining[key].popleft()

    # Pair replacements within each edit, never across an unchanged passage.
    used = set(matches.values())
    modified = 0
    for op, a, end_a, b, end_b in diff.get_opcodes():
        if op == "replace":
            modified += min(sum(i not in used for i in range(a, end_a)),
                            sum(j not in matches for j in range(b, end_b)))
    unchanged = len(matches)
    return {j + 1: i + 1 for j, i in matches.items()}, {
        "unchanged": unchanged, "modified": modified,
        "added": len(new) - unchanged - modified, "removed": len(old) - unchanged - modified,
    }


class ReviewTake(BaseModel):
    # Preserve the renderer's timing, quality checks and transcript with the take.
    model_config = ConfigDict(extra="allow")
    chunk_index: int
    line_no: int
    text: str
    voice: str
    speed: float
    start_s: float
    final_duration_s: float
    issues: list[str]
    transcript: str | None
    take: str
    clip: Digest
    raw_key: Digest
    raw_hash: Digest
    preview_hash: Digest

    def problem(self, cache: Path, memo: dict) -> str | None:
        try:
            if (file_hash(cache / f"{self.raw_key}.wav", memo) != self.raw_hash
                    or file_hash(cache / "reviews" / f"{self.clip}.wav", memo) != self.preview_hash):
                return "Audio changed since review"
        except OSError:
            return "Missing or unreadable audio"
        return None


class AudioReview(BaseModel):
    version: Literal[1] = 1
    request: RenderRequest
    filename: str
    update_base: str | None = None
    takes: dict[int, list[ReviewTake]] = Field(default_factory=dict)
    selected: dict[int, str] = Field(default_factory=dict)
    exported: dict[int, str] = Field(default_factory=dict)
    dismissed: dict[int, list[str]] = Field(default_factory=dict)
    warning: str | None = None

    @property
    def allowed(self):
        return {i: {row.take: row.clip for row in rows} for i, rows in self.takes.items()}

    @model_validator(mode="after")
    def check_saved_review(self):
        if Path(self.filename).name != self.filename or not self.filename.endswith(".mp3"):
            raise ValueError("Invalid review filename.")
        if list(self.takes) != list(range(1, len(self.takes) + 1)):
            raise ValueError("Invalid line numbers.")
        if not (self.selected.keys() | self.exported.keys() | self.dismissed.keys()) <= self.takes.keys():
            raise ValueError("Unknown line.")
        cleaned_dismissed: dict[int, list[str]] = {}
        for i, rows in self.takes.items():
            if not rows or rows[0].take or any(row.chunk_index != i for row in rows):
                raise ValueError("Invalid review line.")
            valid_takes = {row.take for row in rows}
            for choice in (self.selected, self.exported):
                if choice.get(i, "") not in valid_takes:
                    raise ValueError("Unknown take.")
            if i in self.dismissed:
                deduped = list(dict.fromkeys(self.dismissed[i]))
                if any(take not in valid_takes for take in deduped):
                    raise ValueError("Unknown take.")
                if deduped:
                    cleaned_dismissed[i] = deduped
        self.dismissed = cleaned_dismissed
        return self

    def selected_rows(self, choices):
        return [next(row for row in rows if row.take == choices.get(i, ""))
                for i, rows in self.takes.items()]

    def save(self, directory: Path, review_id: str) -> None:
        directory.mkdir(parents=True, exist_ok=True)
        temp = directory / f"{uuid.uuid4().hex}.tmp"
        try:
            temp.write_text(self.model_dump_json(), encoding="utf-8")
            temp.replace(directory / f"{review_id}.json")
        finally:
            temp.unlink(missing_ok=True)


def list_reviews(directory: Path):
    entries = []
    for path in directory.glob("*.json"):
        if not re.fullmatch(r"[a-f0-9]{32}", path.stem):
            continue
        try:
            review = AudioReview.model_validate_json(path.read_bytes())
            entries.append({"id": path.stem, "filename": review.filename,
                            "updated": path.stat().st_mtime, "lines": len(review.takes)})
        except (OSError, ValueError):
            continue
    return sorted(entries, key=lambda entry: entry["updated"], reverse=True)
