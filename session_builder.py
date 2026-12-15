"""Local, immutable dry recordings and editable session arrangements."""
from __future__ import annotations

import re
import tempfile
import threading
import uuid
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints, model_validator

import audio_layers
import vocal_echo
from studio_files import Digest, RenderRequest, file_hash, publish_files


ROOT = Path(__file__).resolve().parent / "saved_sessions"
Id = Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120, pattern=r"^[^\x00-\x1f]+$")]
_save_lock = threading.Lock()


class SectionLabel(BaseModel):
    name: Name
    kind: Literal["induction", "main", "awakener"]
    review_id: Id | None = None


class NewSection(SectionLabel):
    editor: RenderRequest | None = None

    @model_validator(mode="after")
    def one_source(self):
        if bool(self.editor) == bool(self.review_id):
            raise ValueError("Choose either an editor script or a saved review.")
        return self


class Section(SectionLabel):
    voice: str
    tts: str
    script: str
    duration: float = Field(gt=0, allow_inf_nan=False)
    digest: Digest

    def summary(self):
        return self.model_dump(exclude={"digest", "script"})


class Entry(BaseModel):
    section: Id
    repeats: int = Field(default=1, ge=1, le=99)
    pause: float = Field(default=2, ge=0, le=60)
    repeat_pause: float = Field(default=2, ge=0, le=60)


class Project(BaseModel):
    name: Name
    entries: list[Entry] = Field(min_length=1, max_length=200)
    bed: Literal["none", "pink", "binaural"] = "none"
    beat_hz: float = Field(default=6, ge=1, le=40)
    bed_db: float = Field(default=-24, ge=-45, le=-6)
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
    reverb: bool = False
    echo: Literal["off", "long", "short"] = "off"
    export_flac: bool = False
    output_dir: str = ""


class SaveProject(Project):
    id: Id | None = None
    revision: Id | None = None


class MixRequest(Project):
    preview: bool = False


def recording(key):
    return ROOT / "sections" / f"{key}.wav"


def save_section(source, req, script, wav):
    import soundfile as sf

    key = uuid.uuid4().hex
    dest = recording(key)
    section = Section(name=source.name, kind=source.kind, review_id=source.review_id,
                      voice=req.voice, tts=req.tts, script=script,
                      duration=sf.info(wav).duration, digest=file_hash(wav, {}))
    metadata = wav.with_suffix(".json")
    metadata.write_text(section.model_dump_json(), encoding="utf-8")
    with publish_files([(wav, dest), (metadata, dest.with_suffix(".json"))]):
        return {"id": key, **section.summary()}


def library():
    sections, projects = [], []
    for folder, model, items in (("sections", Section, sections), ("projects", SaveProject, projects)):
        for path in (ROOT / folder).glob("*.json"):
            if not re.fullmatch("[a-f0-9]{32}", path.stem) or path.is_symlink():
                continue
            try:
                item = model.model_validate_json(path.read_bytes())
                data = item.summary() if isinstance(item, Section) else item.model_dump()
                items.append({**data, "id": path.stem, "updated": path.stat().st_mtime})
            except (OSError, ValueError):
                continue
        items.sort(key=lambda i: i["updated"], reverse=True)
    return {"sections": sections, "projects": projects}


def sections_for(project):
    sections = {}
    for entry in project.entries:
        key = entry.section
        if key in sections:
            continue
        wav = recording(key)
        path = wav.with_suffix(".json")
        try:
            if wav.is_symlink() or path.is_symlink() or not wav.is_file():
                raise ValueError()
            sections[key] = Section.model_validate_json(path.read_bytes())
        except (OSError, ValueError) as exc:
            raise ValueError("A section is missing or unreadable. Replace it in the arrangement.") from exc
    return sections


def save_project(project):
    sections_for(project)
    directory = ROOT / "projects"
    directory.mkdir(parents=True, exist_ok=True)
    key = project.id or uuid.uuid4().hex
    path = directory / f"{key}.json"
    with _save_lock, tempfile.TemporaryDirectory(dir=directory) as tmp:
        if project.id:
            if not path.is_file() or path.is_symlink():
                raise ValueError("Project unavailable. Save a copy instead.")
            if SaveProject.model_validate_json(path.read_bytes()).revision != project.revision:
                raise ValueError("This project changed in another tab. Reopen it or save a copy.")
        saved = project.model_copy(update={"id": key, "revision": uuid.uuid4().hex})
        staged = Path(tmp) / path.name
        staged.write_text(saved.model_dump_json(), encoding="utf-8")
        staged.replace(path)
        return {**saved.model_dump(), "updated": path.stat().st_mtime}


def assemble(project, progress):
    """Include each distinct join once in previews, including joins between repeats."""
    import numpy as np
    import soundfile as sf
    import render

    sections = sections_for(project)
    sr = 24000
    entries = project.entries
    lengths = {key: round(s.duration * sr) for key, s in sections.items()}
    # Plan slices before allocating audio. Long repeats only need one source recording.
    parts = []
    if project.preview:
        for i, row in enumerate(entries):
            joins = []
            if row.repeats > 1:
                joins.append((row.section, row.repeat_pause))
            if i + 1 < len(entries):
                joins.append((entries[i + 1].section, row.pause))
            for other, pause in joins:
                if parts:
                    parts.append((None, 0, sr))
                end = lengths[row.section]
                parts.extend([(row.section, max(0, end - 5 * sr), end),
                              (None, 0, round(pause * sr)),
                              (other, 0, min(lengths[other], 5 * sr))])
        if not parts:
            raise ValueError("Add another section or repeat to preview a transition.")
    else:
        for i, row in enumerate(entries):
            for n in range(row.repeats):
                if n:
                    parts.append((None, 0, round(row.repeat_pause * sr)))
                parts.append((row.section, 0, lengths[row.section]))
            if i + 1 < len(entries):
                parts.append((None, 0, round(row.pause * sr)))

    size = sum(end - start for _, start, end in parts)
    if size > 7200 * sr:
        raise ValueError("This mix exceeds two hours. Reduce repeats or split it into smaller projects.")
    cursor = round(0.2 * sr)
    voice = np.zeros(cursor + size + round(0.5 * sr), dtype=np.float32)
    slices = {key: [] for key in sections}
    for key, start, end in parts:
        if key:
            slices[key].append((cursor, start, end))
        cursor += end - start

    for i, (key, section) in enumerate(sections.items()):
        progress(f"Adding {section.name}…", 0.05 + 0.5 * i / len(sections))
        wav = recording(key)
        if file_hash(wav, {}) != section.digest:
            raise ValueError(f"Audio changed for {section.name}. Replace this section.")
        audio, rate = sf.read(wav, dtype="float32")
        if rate != sr:
            import soxr
            audio = soxr.resample(audio, rate, sr)
        for offset, start, end in slices[key]:
            clip = audio[start:end]
            if project.preview and (start or end < len(audio)):
                clip = render.apply_fades(clip, sr)
            voice[offset:offset + end - start] = clip
    return voice, sr


def mix(project, output, progress):
    import render

    voice, sr = assemble(project, progress)
    progress("Mixing the session…", 0.6)
    ffmpeg = render.find_ffmpeg()
    delay = {"off": None, "long": vocal_echo.LONG, "short": vocal_echo.SHORT}[project.echo]
    binaural = audio_layers.binaural_from_options(project)
    pulse = audio_layers.pulse_from_options(project)
    audio = render.finish_mix(
        voice,
        sr,
        ffmpeg,
        project.reverb,
        delay,
        project.bed,
        project.beat_hz,
        project.bed_db,
        binaural=binaural,
        pulse=pulse,
    )
    progress("Normalizing and encoding audio…", 0.8)
    flac = output.with_suffix(".flac") if project.export_flac and not project.preview else None
    render.export_normalized(audio, sr, mp3_path=output, ffmpeg_bin=ffmpeg, flac_path=flac)
    return len(audio) / sr
