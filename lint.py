#!/usr/bin/env python3
"""Validate and auto-fix tagged hypnosis scripts before TTS rendering."""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Literal

from num2words import num2words

from model_catalog import QWEN_VOICES
import rescripting

DEFAULT_STYLE = "[style: Speak softly and slowly, calm and soothing.]"
DEFAULT_SPEED = "[speed 0.9]"

PAUSE_MIN, PAUSE_MAX = 0.5, 10.0
SPEED_MIN, SPEED_MAX = 0.6, 1.0
MAX_WORDS_PER_LINE = 25
MAX_CONSECUTIVE_REPEATS = 3

MANTRA_MAX_WORDS = 10
MANTRA_REP_PAUSE_MIN = 2.5
MANTRA_REP_PAUSE_MAX = 8.0
MANTRA_SLOWER_PAUSE_MAX = PAUSE_MAX
MANTRA_SLOWER_PACE_SCALE = 1.5
MANTRA_EXTRA_SLOW_PACE_SCALE = 1.75
MANTRA_PACE_SCALE_MAX = 2.0
MANTRA_NARRATOR_PAUSE_MAX = 2.0
MANTRA_CUE_PAUSE_MAX = 1.0

VALID_SPEAKERS = frozenset(QWEN_VOICES)

# Only replace known misdecoded punctuation, leaving other Unicode text intact.
PUNCTUATION_REPAIRS = {
    char.encode("utf-8").decode(encoding, errors="replace"): char
    for char in "–—‘’“”…"
    for encoding in ("latin-1", "cp1252")
}

# Match any bracketed token [...]
BRACKET_RE = re.compile(r"\[[^\]]+\]")
STYLE_RE = re.compile(r"^\[\s*style\s*:\s*(.+?)\s*\]$", re.IGNORECASE)
PAUSE_RE = re.compile(r"^\[\s*pause\s*:?\s*(-?\d+(?:\.\d+)?)\s*s?\s*\]$", re.IGNORECASE)
SPEED_RE = re.compile(r"^\[\s*speed\s*:?\s*(-?\d+(?:\.\d+)?)\s*x?\s*\]$", re.IGNORECASE)
VOICE_RE = re.compile(r"^\[\s*voice\s*:?\s*([A-Za-z0-9_]+)\s*\]$", re.IGNORECASE)

# Emoji and pictograph ranges
EMOJI_RE = re.compile(
    "["
    "\U0001F300-\U0001FAFF"
    "\U00002600-\U000027BF"
    "\U0001F1E0-\U0001F1FF"
    "\u200d\ufe0f\ufe0e"
    "]+",
    flags=re.UNICODE,
)

# Numbers in spoken text (ordinals, decimals, integers)
ORDINAL_RE = re.compile(r"\b(\d+)(st|nd|rd|th)\b", re.IGNORECASE)
NUMBER_RE = re.compile(r"\b(\d+(?:\.\d+)?)\b")

_WORD_RE = re.compile(r"[A-Za-z0-9']+")
_ENGLISH_MARKERS_RE = re.compile(
    r"\b(?:the|and|you|your|my|i|am|is|are|to|of|in|a|it|with|this|that|not|for|be|can|will|repeat|say|let|now|again)\b",
    re.IGNORECASE,
)
_FIRST_PERSON_RE = re.compile(r"\b(?:I|I'm|I've|I'll|I'd|my|myself|mine|me)\b", re.IGNORECASE)
_FIRST_PERSON_LEAD_RE = re.compile(r"^\s*(?:I|I'm|I've|I'll|I'd|my)\b", re.IGNORECASE)
_SECOND_PERSON_RE = re.compile(
    r"\b(?:you|your|yours|yourself|yourselves|you're|you've|you'll|you'd)\b",
    re.IGNORECASE,
)
_REFLECTIVE_REPEAT_RE = re.compile(
    r"\b(?:every\s+time|each\s+time|whenever|when|while|because|how|that|once|before|after|as)\s+you\b"
    r"[^.!?;,]*\b(?:repeat|say|speak|echo|whisper)\b",
    re.IGNORECASE,
)
_NEW_PHRASE_RE = re.compile(r"\b(?:next|new)\s+(?:phrase|mantra|line|one|words?|affirmation)\b", re.IGNORECASE)
_PLURAL_CUE_RE = re.compile(
    r"\b(?:these\s+(?:words|phrases|mantras|lines|affirmations)|"
    r"each\s+(?:phrase|mantra|line|one|word|affirmation)|"
    r"the\s+following(?:\s+(?:words|phrases|mantras|lines))?)\b",
    re.IGNORECASE,
)
_CONTINUATION_CUE_RE = re.compile(
    r"(?:\b(?:say|speak|repeat|echo|whisper)\s+(?:it|that|this|them|those(?:\s+(?:words?|phrases?|mantras?|lines?))?|the\s+(?:words?|phrase|mantra|line))?"
    r"(?:\s+\w+){0,3}\s+(?:again|once\s+more|one\s+more\s+time)\b"
    r"|\b(?:say|speak|repeat|echo|whisper)\s+(?:it|them|those(?:\s+(?:words?|phrases?|mantras?|lines?))?)\b"
    r"|\b(?:say|speak|repeat|echo|whisper)\b[^.!?;]*\b(?:slower|more\s+slowly|half\s+speed|half\s+as\s+fast)\b"
    r"|\b(?:once\s+more|one\s+more\s+time)\b"
    r"|^\s*(?:(?:good|yes|lovely|wonderful|that\s+is\s+it|that's\s+it|now|and)\s*[.,!…]*\s*)*again\b)",
    re.IGNORECASE,
)
_BARE_SLOWER_CUE_RE = re.compile(
    r"^\s*(?:(?:good|yes|lovely|wonderful|that\s+is\s+it|that's\s+it|now|and)\s*[.,!…]*\s*)*"
    r"(?:(?:even|much|still|a\s+little)\s+)?slower"
    r"(?:\s+(?:now|this\s+time))?"
    r"(?:\s*[.,!…]+(?:\s*(?:and\s+)?(?:mean\s+it|feel\s+(?:it|every\s+word|each\s+word)|let\s+(?:it|each\s+word|every\s+word)\s+sink\s+in)[^.!?;]*[.,!…]*)?)?\s*$",
    re.IGNORECASE,
)
_ANAPHORIC_TARGET_RE = re.compile(
    r"\b(?:say|speak|repeat|echo|whisper)\s+(?:it|that|them|those(?:\s+(?:words?|phrases?|mantras?|lines?))?|"
    r"the\s+(?:words?|phrase|mantra|line))\b",
    re.IGNORECASE,
)
_EXTRA_SLOW_CUE_RE = re.compile(
    r"(?:\b(?:even|much|still|far|way)\s+slower\b"
    r"|\b(?:very|extra|super|deliberately|painfully|agonizingly)\s+slow(?:ly)?\b"
    r"|\b(?:half\s+(?:speed|as\s+fast)|twice\s+as\s+slow)\b"
    r"|\b(?:word\s+by\s+word|one\s+word\s+at\s+a\s+time|syllable\s+by\s+syllable|each\s+syllable)\b"
    r"|\b(?:draw(?:n|ing)?\s+out|stretch(?:ed|ing)?\s+(?:out|each\s+word|the\s+words?|every\s+word)|"
    r"drag(?:ged|ging)?\s+out|linger(?:ing)?\s+on\s+(?:each|every)\s+word|space\s+(?:each|every)\s+(?:word|syllable))\b)",
    re.IGNORECASE,
)
_COMPARATIVE_SLOW_CUE_RE = re.compile(
    r"(?:\bslower\b"
    r"|\bmore\s+slowly\b"
    r"|\bslow\s+(?:it|them|that|this|the\s+(?:words?|phrase|mantra|line))?\s*down\b)",
    re.IGNORECASE,
)
_DELIBERATE_SLOW_CUE_RE = re.compile(
    r"(?:\btake\s+your\s+time\b"
    r"|\blet\s+(?:each|every)\s+(?:word|syllable)\s+(?:sink|settle|linger|echo|land)\b"
    r"|\bfeel\s+(?:each|every)\s+word\b"
    r"|\bin\s+slow\s+motion\b)",
    re.IGNORECASE,
)
_REPEAT_SLOW_CUE_RE = re.compile(
    r"(?:\bslowly\b|\bnice\s+and\s+slow\b|\bso\s+slow\b|\bunhurried(?:ly)?\b)",
    re.IGNORECASE,
)
_KEEP_SLOW_CUE_RE = re.compile(
    r"\b(?:just\s+as\s+slow(?:ly)?|keep\s+it\s+slow|stay\s+slow)\b",
    re.IGNORECASE,
)
_INITIAL_CUE_RE = re.compile(
    r"(?:\brepeat\b"
    r"|\b(?:say|speak|echo|whisper)\s+(?:this|these|the\s+(?:next|following|words?|phrase|mantra|line)|"
    r"after\s+me|with\s+me|aloud|out\s+loud|quietly|softly|slowly|firmly|clearly|to\s+yourself|in\s+your\s+(?:head|mind))\b"
    r"|\btell\s+yourself\b"
    r"|\byour\s+turn\b"
    r"|\b(?:let\s+yourself|hear\s+yourself|now)\s+say\b"
    r"|\btry\s+(?:this|these)\s+(?:phrase|mantra|words?|line)\b)",
    re.IGNORECASE,
)


def _mantra_section_part(heading_line: str) -> Literal["induction", "main", "awakener"]:
    name = heading_line.lstrip("#").strip()
    heading = re.sub(r"[^a-z]+", " ", name.lower()).strip()
    if re.match(r"^(?:intro(?:duction)?|opening|framing|priming|induction)\b", heading):
        return "induction"
    if re.match(r"^(?:awakener|awakening|outro|closing|emergence|wake(?: ?up)?|wrap ?up|return to alertness)\b", heading):
        return "awakener"
    return "main"


def cue_pace_scale(
    text: str,
    *,
    is_repeat: bool = False,
    prev_pace_scale: float = 1.0,
) -> float:
    """Return the repetition pause multiplier requested by a cue line (1.0 = normal)."""
    cleaned = _REFLECTIVE_REPEAT_RE.sub("", text.strip())
    if not cleaned.strip():
        return 1.0
    if _EXTRA_SLOW_CUE_RE.search(cleaned):
        if is_repeat and prev_pace_scale >= MANTRA_EXTRA_SLOW_PACE_SCALE:
            return min(prev_pace_scale + 0.25, MANTRA_PACE_SCALE_MAX)
        return MANTRA_EXTRA_SLOW_PACE_SCALE
    if _COMPARATIVE_SLOW_CUE_RE.search(cleaned):
        if is_repeat and prev_pace_scale >= MANTRA_SLOWER_PACE_SCALE:
            return min(prev_pace_scale + 0.25, MANTRA_PACE_SCALE_MAX)
        return MANTRA_SLOWER_PACE_SCALE
    if _DELIBERATE_SLOW_CUE_RE.search(cleaned):
        return MANTRA_SLOWER_PACE_SCALE
    if is_repeat and _REPEAT_SLOW_CUE_RE.search(cleaned):
        return MANTRA_SLOWER_PACE_SCALE
    if is_repeat and _KEEP_SLOW_CUE_RE.search(cleaned):
        return max(prev_pace_scale, MANTRA_SLOWER_PACE_SCALE)
    return 1.0


def mantra_repetition_pause(
    text: str,
    speed: float = 0.9,
    pace_scale: float = 1.0,
) -> float:
    """Compute a listener repetition window scaled to word count, speed, and cue pace.

    Formula: (1.0s buffer + 0.4s per word / speed) * pace_scale, rounded to 0.5s,
    clamped to 2.5–8.0s normally (up to 10.0s when a cue asks for slower repetition).
    """
    words = len(_WORD_RE.findall(text))
    effective_speed = min(max(speed, SPEED_MIN), SPEED_MAX)
    scale = max(pace_scale, 1.0)
    raw = (1.0 + words * (0.4 / effective_speed)) * scale
    rounded = round(raw * 2.0) / 2.0
    upper = MANTRA_SLOWER_PAUSE_MAX if scale > 1.0 else MANTRA_REP_PAUSE_MAX
    result = min(max(rounded, MANTRA_REP_PAUSE_MIN), upper)
    if scale > 1.0:
        base = mantra_repetition_pause(text, speed, 1.0)
        result = min(max(result, base + 0.5), upper)
    return result


def classify_repetition_cue(text: str) -> Literal["initial", "initial_plural", "continuation"] | None:
    """Classify a spoken line as an explicit initial repetition cue, continuation cue, or None."""
    stripped = text.strip()
    if not stripped:
        return None
    # A first-person sentence without second-person pronouns or "after/with me" is a mantra, not a cue.
    if (
        _FIRST_PERSON_LEAD_RE.search(stripped)
        and not _SECOND_PERSON_RE.search(stripped)
        and not re.search(r"\b(?:after|with)\s+me\b", stripped, re.IGNORECASE)
    ):
        return None
    cleaned = _REFLECTIVE_REPEAT_RE.sub("", stripped)
    if not cleaned.strip():
        return None
    if (_CONTINUATION_CUE_RE.search(cleaned) or _BARE_SLOWER_CUE_RE.search(cleaned)) and not _NEW_PHRASE_RE.search(cleaned):
        return "continuation"
    if _INITIAL_CUE_RE.search(cleaned):
        return "initial_plural" if _PLURAL_CUE_RE.search(cleaned) else "initial"
    return None


def is_first_person_mantra(text: str) -> bool:
    """Return True if a spoken line is a repeatable first-person ('I'/'my') mantra."""
    if classify_repetition_cue(text) is not None:
        return False
    if _SECOND_PERSON_RE.search(text):
        return False
    return bool(_FIRST_PERSON_RE.search(text))


def _is_spoken_line(line: str) -> bool:
    return bool(
        line
        and not line.startswith("#")
        and not STYLE_RE.match(line)
        and not SPEED_RE.match(line)
        and not PAUSE_RE.match(line)
        and not VOICE_RE.match(line)
    )


def _norm_phrase(text: str) -> str:
    return " ".join(_WORD_RE.findall(text.lower()))


def _looks_english(lines: list[str]) -> bool:
    spoken = [ln for ln in lines if _is_spoken_line(ln)]
    if not spoken:
        return False
    hits = sum(len(_ENGLISH_MARKERS_RE.findall(ln)) for ln in spoken)
    return hits >= (1 if len(spoken) <= 2 else 2)


def _apply_mantra_lint(
    lines: list[str],
    fixes: list[str],
    warnings: list[str],
) -> list[str]:
    """Normalize mantra pauses and validate explicit repetition cues in mantra scripts."""
    if not _looks_english(lines):
        return lines

    out: list[str] = []
    current_part: Literal["induction", "main", "awakener"] = "main"
    section_label = "main"
    section_spoken_count = 0
    section_first_person_mantras = 0

    current_speed = 0.9
    pending_cue: Literal["initial", "initial_plural", "continuation"] | None = None
    pending_cue_line = 0
    pending_cue_text: str | None = None
    active_round: Literal["initial", "initial_plural", "continuation"] | None = None
    last_mantra_text: str | None = None
    last_mantra_norm: str | None = None
    last_mantra_pace_scale = 1.0
    seen_mantras_in_section: set[str] = set()

    def finish_section() -> None:
        if pending_cue is not None:
            warnings.append(
                f"Output line {pending_cue_line}: repetition cue is not followed by a mantra."
            )
        if current_part == "main" and section_spoken_count > 0 and section_first_person_mantras == 0:
            warnings.append(
                f"Section '{section_label}' contains no first-person ('I'/'my') mantras."
            )

    def peek_next_spoken_in_section(start_idx: int) -> tuple[str | None, float | None]:
        """Return (next_spoken_line, first_pause_after_it) within the same section."""
        k = start_idx
        while k < n and not lines[k].startswith("#"):
            if _is_spoken_line(lines[k]):
                next_line = lines[k]
                p = k + 1
                next_pause: float | None = None
                while p < n and not lines[p].startswith("#") and not _is_spoken_line(lines[p]):
                    m_np = PAUSE_RE.match(lines[p])
                    if m_np:
                        next_pause = float(m_np.group(1))
                        break
                    p += 1
                return next_line, next_pause
            k += 1
        return None, None

    n = len(lines)
    i = 0
    while i < n:
        line = lines[i]

        if line == "":
            out.append(line)
            i += 1
            continue

        if line.startswith("#"):
            finish_section()
            current_part = _mantra_section_part(line)
            section_label = line
            section_spoken_count = 0
            section_first_person_mantras = 0
            pending_cue = None
            pending_cue_line = 0
            pending_cue_text = None
            active_round = None
            last_mantra_text = None
            last_mantra_norm = None
            last_mantra_pace_scale = 1.0
            seen_mantras_in_section = set()
            out.append(line)
            i += 1
            continue

        m_spd = SPEED_RE.match(line)
        if m_spd:
            current_speed = float(m_spd.group(1))
            out.append(line)
            i += 1
            continue

        if STYLE_RE.match(line) or VOICE_RE.match(line) or PAUSE_RE.match(line):
            out.append(line)
            i += 1
            continue

        # Spoken line: append it and inspect any trailing tags/pauses before the next spoken line or heading.
        section_spoken_count += 1
        out.append(line)
        spoken_line_no = len(out)

        # Look ahead over non-spoken, non-heading lines that immediately follow this spoken line.
        j = i + 1
        trailing_pause_offsets: list[int] = []
        while j < n and not lines[j].startswith("#") and not _is_spoken_line(lines[j]):
            if PAUSE_RE.match(lines[j]):
                trailing_pause_offsets.append(j)
            j += 1

        role: Literal["mantra", "cue", "narrator"] = "narrator"
        pause_target_text = line
        active_pace_scale = 1.0
        is_standalone_repeat = False
        if current_part == "main":
            cue_kind = classify_repetition_cue(line)
            if cue_kind is not None:
                # Distinguish a pre-mantra cue ("Say it again." -> speaker repeats mantra) from a
                # standalone repeat cue ("Say it again." / "Now say the words slower." -> listener
                # repeats last_mantra_text in silence).
                standalone_repeat = False
                can_standalone = last_mantra_text is not None and (
                    cue_kind == "continuation"
                    or (
                        cue_kind == "initial"
                        and bool(_ANAPHORIC_TARGET_RE.search(line))
                        and not bool(_NEW_PHRASE_RE.search(line))
                    )
                )
                if can_standalone:
                    next_spoken, next_pause = peek_next_spoken_in_section(j)
                    first_cue_pause = (
                        float(PAUSE_RE.match(lines[trailing_pause_offsets[0]]).group(1))  # type: ignore[union-attr]
                        if trailing_pause_offsets
                        else None
                    )
                    if next_spoken is None:
                        standalone_repeat = True
                    elif is_first_person_mantra(next_spoken):
                        standalone_repeat = False
                    elif classify_repetition_cue(next_spoken) is not None or _SECOND_PERSON_RE.search(next_spoken):
                        standalone_repeat = True
                    elif (
                        next_pause is not None
                        and next_pause >= MANTRA_REP_PAUSE_MIN
                        and (first_cue_pause is None or first_cue_pause <= MANTRA_NARRATOR_PAUSE_MAX)
                    ):
                        # Next line looks like an intended (non-first-person) mantra with its own long pause.
                        standalone_repeat = False
                    else:
                        standalone_repeat = True

                if standalone_repeat and last_mantra_text is not None:
                    role = "mantra"
                    is_standalone_repeat = True
                    pause_target_text = last_mantra_text
                    active_pace_scale = cue_pace_scale(
                        line,
                        is_repeat=True,
                        prev_pace_scale=last_mantra_pace_scale,
                    )
                    last_mantra_pace_scale = active_pace_scale
                    active_round = "continuation"
                    pending_cue = None
                    pending_cue_text = None
                else:
                    role = "cue"
                    pending_cue = cue_kind
                    pending_cue_line = spoken_line_no
                    pending_cue_text = line
            elif is_first_person_mantra(line):
                role = "mantra"
                section_first_person_mantras += 1
                norm = _norm_phrase(line)
                is_new = norm not in seen_mantras_in_section
                is_same_as_last = norm == last_mantra_norm
                if pending_cue_text is not None:
                    active_pace_scale = cue_pace_scale(
                        pending_cue_text,
                        is_repeat=(pending_cue == "continuation" or is_same_as_last),
                        prev_pace_scale=last_mantra_pace_scale if is_same_as_last else 1.0,
                    )
                if pending_cue in ("initial", "initial_plural"):
                    active_round = pending_cue
                    pending_cue = None
                    pending_cue_text = None
                elif pending_cue == "continuation":
                    if is_new:
                        warnings.append(
                            f"Output line {spoken_line_no}: new mantra is preceded only by a continuation cue; "
                            "add an explicit invitation (such as 'Repeat after me.') before introducing a new mantra."
                        )
                    active_round = "continuation"
                    pending_cue = None
                    pending_cue_text = None
                else:
                    if active_round == "initial_plural":
                        pass
                    elif active_round is not None and is_same_as_last:
                        pass
                    else:
                        warnings.append(
                            f"Output line {spoken_line_no}: mantra appears without a preceding repetition cue "
                            "(add a cue such as 'Repeat after me.' before it)."
                        )
                seen_mantras_in_section.add(norm)
                last_mantra_text = line
                last_mantra_norm = norm
                last_mantra_pace_scale = active_pace_scale
            elif pending_cue is not None:
                # Immediately follows a repetition cue, so the listener will treat it as a mantra.
                role = "mantra"
                norm = _norm_phrase(line)
                is_same_as_last = norm == last_mantra_norm
                if pending_cue_text is not None:
                    active_pace_scale = cue_pace_scale(
                        pending_cue_text,
                        is_repeat=(pending_cue == "continuation" or is_same_as_last),
                        prev_pace_scale=last_mantra_pace_scale if is_same_as_last else 1.0,
                    )
                warnings.append(
                    f"Output line {spoken_line_no}: line after repetition cue is not in first person ('I'/'my'): '{line}'."
                )
                if pending_cue == "continuation" and norm not in seen_mantras_in_section:
                    warnings.append(
                        f"Output line {spoken_line_no}: continuation cue used before this phrase was introduced."
                    )
                active_round = pending_cue
                pending_cue = None
                pending_cue_text = None
                seen_mantras_in_section.add(norm)
                last_mantra_text = line
                last_mantra_norm = norm
                last_mantra_pace_scale = active_pace_scale
            else:
                role = "narrator"
                active_round = None
        else:
            role = "narrator"
            pending_cue = None
            pending_cue_text = None
            active_round = None
            last_mantra_text = None
            last_mantra_norm = None
            last_mantra_pace_scale = 1.0

        # Emit trailing non-spoken block [i + 1 : j], normalizing or inserting pauses by role.
        if role == "mantra":
            if not is_standalone_repeat:
                spoken_words = len(_WORD_RE.findall(line))
                if spoken_words > MANTRA_MAX_WORDS:
                    warnings.append(
                        f"Output line {spoken_line_no}: mantra has {spoken_words} words "
                        f"(max {MANTRA_MAX_WORDS}; shorten so it can be repeated without memorizing): '{line}'."
                    )
            expected = mantra_repetition_pause(pause_target_text, current_speed, pace_scale=active_pace_scale)
            words = len(_WORD_RE.findall(pause_target_text))
            spd_str = format_float(current_speed, keep_decimal=True)
            exp_str = format_float(expected)
            pace_note = f", slower {format_float(active_pace_scale)}x" if active_pace_scale > 1.0 else ""
            if not trailing_pause_offsets:
                out.append(f"[pause {exp_str}]")
                fixes.append(
                    f"Output line {len(out)}: inserted mantra repetition pause [pause {exp_str}] "
                    f"({words} word{'s' if words != 1 else ''} at speed {spd_str}{pace_note})."
                )
                for k in range(i + 1, j):
                    m_tail_spd = SPEED_RE.match(lines[k])
                    if m_tail_spd:
                        current_speed = float(m_tail_spd.group(1))
                    out.append(lines[k])
            else:
                first_pause = trailing_pause_offsets[0]
                for k in range(i + 1, j):
                    m_tail_spd = SPEED_RE.match(lines[k])
                    if m_tail_spd:
                        current_speed = float(m_tail_spd.group(1))
                    if k == first_pause:
                        m_p = PAUSE_RE.match(lines[k])
                        assert m_p is not None
                        actual = float(m_p.group(1))
                        if abs(actual - expected) > 1e-6:
                            out.append(f"[pause {exp_str}]")
                            fixes.append(
                                f"Output line {len(out)}: normalized mantra repetition pause "
                                f"{format_float(actual)} -> {exp_str} "
                                f"({words} word{'s' if words != 1 else ''} at speed {spd_str}{pace_note})."
                            )
                        else:
                            out.append(lines[k])
                    else:
                        out.append(lines[k])
        else:
            max_allowed = MANTRA_CUE_PAUSE_MAX if role == "cue" else MANTRA_NARRATOR_PAUSE_MAX
            for k in range(i + 1, j):
                m_tail_spd = SPEED_RE.match(lines[k])
                if m_tail_spd:
                    current_speed = float(m_tail_spd.group(1))
                m_p = PAUSE_RE.match(lines[k])
                if m_p:
                    actual = float(m_p.group(1))
                    if actual > max_allowed + 1e-6:
                        cap_str = format_float(max_allowed)
                        out.append(f"[pause {cap_str}]")
                        if role == "cue":
                            fixes.append(
                                f"Output line {len(out)}: shortened pre-mantra cue pause "
                                f"{format_float(actual)} -> {cap_str}."
                            )
                        else:
                            fixes.append(
                                f"Output line {len(out)}: shortened non-mantra pause "
                                f"{format_float(actual)} -> {cap_str} "
                                "(long pauses are reserved for mantra repetition)."
                            )
                        continue
                out.append(lines[k])

        i = j

    finish_section()
    return out


def is_known_tag(token: str) -> bool:
    return bool(
        STYLE_RE.match(token)
        or PAUSE_RE.match(token)
        or SPEED_RE.match(token)
        or VOICE_RE.match(token)
    )


def format_float(val: float, keep_decimal: bool = False) -> str:
    if keep_decimal and val == int(val):
        return f"{val:.1f}"
    s = f"{val:.2f}".rstrip("0").rstrip(".")
    return s if s else "0"


def normalize_tag(token: str, line_no: int, fixes: list[str], warnings: list[str]) -> str | None:
    m = STYLE_RE.match(token)
    if m:
        instr = re.sub(r"\s+", " ", m.group(1)).strip()
        instr = EMOJI_RE.sub("", instr).strip()
        if not instr:
            warnings.append(f"Line {line_no}: empty [style: ...] tag removed.")
            return None
        words = instr.split()
        if len(words) > 15:
            warnings.append(
                f"Line {line_no}: style instruction has {len(words)} words (recommended < 15)."
            )
        normalized = f"[style: {instr}]"
        if normalized != token:
            fixes.append(f"Line {line_no}: normalized style tag.")
        return normalized

    m = PAUSE_RE.match(token)
    if m:
        raw_val = float(m.group(1))
        clamped = min(max(raw_val, PAUSE_MIN), PAUSE_MAX)
        if clamped != raw_val:
            fixes.append(
                f"Line {line_no}: clamped pause {raw_val} -> {format_float(clamped)} (range {PAUSE_MIN}-{PAUSE_MAX})."
            )
        normalized = f"[pause {format_float(clamped)}]"
        if normalized != token and clamped == raw_val:
            fixes.append(f"Line {line_no}: normalized pause tag '{token}' -> '{normalized}'.")
        return normalized

    m = SPEED_RE.match(token)
    if m:
        raw_val = float(m.group(1))
        clamped = min(max(raw_val, SPEED_MIN), SPEED_MAX)
        if clamped != raw_val:
            fixes.append(
                f"Line {line_no}: clamped speed {raw_val} -> {format_float(clamped)} (range {SPEED_MIN}-{SPEED_MAX})."
            )
        normalized = f"[speed {format_float(clamped, keep_decimal=True)}]"
        if normalized != token and clamped == raw_val:
            fixes.append(f"Line {line_no}: normalized speed tag '{token}' -> '{normalized}'.")
        return normalized

    m = VOICE_RE.match(token)
    if m:
        speaker = m.group(1).lower()
        if speaker not in VALID_SPEAKERS:
            warnings.append(
                f"Line {line_no}: unknown speaker '{speaker}' (supported: {', '.join(sorted(VALID_SPEAKERS))})."
            )
        normalized = f"[voice {speaker}]"
        if normalized != token:
            fixes.append(f"Line {line_no}: normalized voice tag '{token}' -> '{normalized}'.")
        return normalized

    return None


def spell_out_numbers(text: str, line_no: int, fixes: list[str]) -> str:
    original = text

    def repl_ordinal(match: re.Match[str]) -> str:
        n = int(match.group(1))
        return num2words(n, to="ordinal")

    def repl_number(match: re.Match[str]) -> str:
        raw = match.group(1)
        if "." in raw:
            return num2words(float(raw))
        return num2words(int(raw))

    text = ORDINAL_RE.sub(repl_ordinal, text)
    text = NUMBER_RE.sub(repl_number, text)
    if text != original:
        fixes.append(f"Line {line_no}: spelled out digits as words.")
    return text


def lowercase_all_caps(text: str, line_no: int, fixes: list[str]) -> str:
    changed = False

    def repl(match: re.Match[str]) -> str:
        nonlocal changed
        word = match.group(0)
        if len(word) >= 2 and word.isupper():
            changed = True
            if match.start() == 0:
                return word.capitalize()
            return word.lower()
        return word

    result = re.sub(r"\b[A-Z]{2,}\b", repl, text)
    if changed:
        fixes.append(f"Line {line_no}: lowercased ALL CAPS word(s).")
    return result


def clean_spoken_text(text: str, line_no: int, fixes: list[str]) -> str:
    # Remove parenthetical stage directions (including nested simple cases)
    prev = text
    while True:
        cleaned = re.sub(r"\([^()]*\)", "", text)
        if cleaned == text:
            break
        text = cleaned
    if text != prev:
        fixes.append(f"Line {line_no}: removed parenthetical text.")

    # Remove any remaining unknown bracketed tags
    prev = text
    text = BRACKET_RE.sub("", text)
    if text != prev:
        fixes.append(f"Line {line_no}: removed unknown bracket tag(s).")

    # Remove stray brackets or parens
    prev = text
    text = text.replace("[", "").replace("]", "").replace("(", "").replace(")", "")
    if text != prev:
        fixes.append(f"Line {line_no}: removed stray bracket/parenthesis.")

    # Strip markdown formatting (*, **, _, `, # inside spoken line)
    prev = text
    text = re.sub(r"\*{1,3}([^*]+)\*{1,3}", r"\1", text)
    text = re.sub(r"_{1,2}([^_]+)_{1,2}", r"\1", text)
    text = text.replace("*", "").replace("`", "").replace("#", "")
    if text != prev:
        fixes.append(f"Line {line_no}: stripped markdown characters.")

    # Strip emojis
    prev = text
    text = EMOJI_RE.sub("", text)
    if text != prev:
        fixes.append(f"Line {line_no}: stripped emoji/symbol characters.")

    # Spell out digits
    text = spell_out_numbers(text, line_no, fixes)

    # Lowercase ALL CAPS words
    text = lowercase_all_caps(text, line_no, fixes)

    # Normalize whitespace and punctuation spacing
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"\s+([,.;:!?])", r"\1", text)
    return text


def split_long_line(text: str, line_no: int, fixes: list[str], warnings: list[str]) -> list[str]:
    words = text.split()
    if len(words) <= MAX_WORDS_PER_LINE:
        return [text]

    warnings.append(
        f"Line {line_no}: spoken line has {len(words)} words (> {MAX_WORDS_PER_LINE})."
    )

    # Try splitting at a comma (or semicolon) closest to the midpoint
    parts: list[str] = []
    remaining = text
    while len(remaining.split()) > MAX_WORDS_PER_LINE:
        mid = len(remaining) // 2
        candidates = [m.start() for m in re.finditer(r"[,;]", remaining)]
        if not candidates:
            break
        split_idx = min(candidates, key=lambda idx: abs(idx - mid))
        left = remaining[: split_idx + 1].strip()
        right = remaining[split_idx + 1 :].strip()
        if not left or not right:
            break
        parts.append(left)
        remaining = right

    if remaining:
        parts.append(remaining)

    if len(parts) > 1:
        fixes.append(f"Line {line_no}: split long spoken line into {len(parts)} lines at comma.")
    return parts


def lint_script(
    content: str,
    style: str | None = None,
) -> tuple[str, list[str], list[str], list[str]]:
    """
    Validate and auto-fix a hypnosis script.
    Returns: (fixed_content, fixes, warnings, errors)
    """
    fixes: list[str] = []
    warnings: list[str] = []
    errors: list[str] = []

    # A misdecoded ellipsis ends in U+0085, which splitlines treats as a newline.
    original = content
    for broken, correct in PUNCTUATION_REPAIRS.items():
        content = content.replace(broken, correct)
    if content != original:
        fixes.append("Repaired incorrectly encoded punctuation.")

    raw_lines = content.splitlines()
    processed_lines: list[str] = []

    for line_no, raw in enumerate(raw_lines, start=1):
        stripped = raw.strip()

        # Strip markdown code fences if the LLM emitted them
        if stripped.startswith("```"):
            fixes.append(f"Line {line_no}: removed markdown code fence.")
            continue

        # Empty line -> paragraph pause
        if not stripped:
            processed_lines.append("")
            continue

        # Section comment line
        if stripped.startswith("#"):
            # Normalize '## section' -> '# section'
            normalized_comment = re.sub(r"^#+\s*", "# ", stripped).strip()
            if normalized_comment != stripped:
                fixes.append(f"Line {line_no}: normalized section comment.")
            processed_lines.append(normalized_comment)
            continue

        # First remove unknown bracket tags so surrounding spoken text stays intact
        unknown_removed = False

        def strip_unknown_brackets(match: re.Match[str]) -> str:
            nonlocal unknown_removed
            tok = match.group(0)
            if is_known_tag(tok):
                return tok
            unknown_removed = True
            fixes.append(f"Line {line_no}: removed unknown bracket tag '{tok}'.")
            return ""

        stripped_known = BRACKET_RE.sub(strip_unknown_brackets, stripped).strip()
        if unknown_removed and not stripped_known:
            continue

        # Check for known bracket tags on the line (could be multiple tags or tag + text)
        tokens = list(BRACKET_RE.finditer(stripped_known))
        if tokens:
            segments: list[tuple[str, str]] = []  # ("tag"|"text", value)
            pos = 0
            for match in tokens:
                before = stripped_known[pos : match.start()].strip()
                if before:
                    segments.append(("text", before))
                segments.append(("tag", match.group(0)))
                pos = match.end()
            after = stripped_known[pos:].strip()
            if after:
                segments.append(("text", after))

            if len(segments) > 1:
                fixes.append(f"Line {line_no}: split tag(s) and text onto separate lines.")

            for kind, seg in segments:
                if kind == "tag":
                    norm = normalize_tag(seg, line_no, fixes, warnings)
                    if norm:
                        processed_lines.append(norm)
                else:
                    cleaned = clean_spoken_text(seg, line_no, fixes)
                    if cleaned:
                        processed_lines.extend(
                            split_long_line(cleaned, line_no, fixes, warnings)
                        )
            continue

        # Plain spoken line
        cleaned = clean_spoken_text(stripped_known, line_no, fixes)
        if cleaned:
            processed_lines.extend(split_long_line(cleaned, line_no, fixes, warnings))

    # Second pass: ensure style & speed exist before the first spoken line,
    # check consecutive identical spoken lines, and tidy excessive blank lines.
    final_lines: list[str] = []
    seen_style = False
    seen_speed = False
    seen_first_spoken = False

    last_spoken_norm: str | None = None
    repeat_count = 0

    for idx, line in enumerate(processed_lines, start=1):
        if line == "":
            # Collapse >2 consecutive empty lines to 1
            if final_lines and final_lines[-1] == "":
                continue
            final_lines.append("")
            continue

        if line.startswith("#"):
            final_lines.append(line)
            continue

        if STYLE_RE.match(line):
            seen_style = True
            final_lines.append(line)
            continue

        if SPEED_RE.match(line):
            seen_speed = True
            final_lines.append(line)
            continue

        if PAUSE_RE.match(line) or VOICE_RE.match(line):
            final_lines.append(line)
            continue

        # Spoken line
        if not seen_first_spoken:
            if not seen_style:
                final_lines.append(DEFAULT_STYLE)
                fixes.append(
                    f"Output line {len(final_lines)}: inserted default style tag before first spoken line."
                )
                seen_style = True
            if not seen_speed:
                final_lines.append(DEFAULT_SPEED)
                fixes.append(
                    f"Output line {len(final_lines)}: inserted default speed tag before first spoken line."
                )
                seen_speed = True
            seen_first_spoken = True

        norm_spoken = re.sub(r"\s+", " ", line.strip().lower())
        if norm_spoken == last_spoken_norm:
            repeat_count += 1
            if repeat_count > MAX_CONSECUTIVE_REPEATS:
                warnings.append(
                    f"Output line {len(final_lines) + 1}: identical line repeated {repeat_count} times in a row ('{line}')."
                )
        else:
            last_spoken_norm = norm_spoken
            repeat_count = 1

        final_lines.append(line)

    if not seen_first_spoken:
        errors.append("Script contains no spoken lines.")

    # Trim leading/trailing blank lines, end with a single newline
    while final_lines and final_lines[0] == "":
        final_lines.pop(0)
    while final_lines and final_lines[-1] == "":
        final_lines.pop()

    if style and style.strip().lower() == "mantra" and not errors:
        final_lines = _apply_mantra_lint(final_lines, fixes, warnings)
    if not errors and (style is None or style.strip().lower() == "rescripting"):
        rescripting.repair_pauses(final_lines, fixes, warnings)

    fixed_content = "\n".join(final_lines) + ("\n" if final_lines else "")
    return fixed_content, fixes, warnings, errors


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Validate and auto-fix a tagged hypnosis script."
    )
    parser.add_argument("script", type=Path, help="Path to the script file (.txt)")
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=None,
        help="Output path (default: overwrite input script in place)",
    )
    parser.add_argument(
        "--check-only",
        action="store_true",
        help="Report issues without writing changes",
    )
    parser.add_argument(
        "--style",
        choices=["classic", "mantra", "identity", "rescripting"],
        default=None,
        help="Optional session style for style-aware checks (e.g. mantra cue and pause rules)",
    )
    args = parser.parse_args()

    if not args.script.exists():
        print(f"ERROR: Script file not found: {args.script}", file=sys.stderr)
        return 1

    original = args.script.read_text(encoding="utf-8")
    fixed, fixes, warnings, errors = lint_script(original, style=args.style)

    for f in fixes:
        print(f"[FIX] {f}")
    for w in warnings:
        print(f"[WARN] {w}")
    for e in errors:
        print(f"[ERROR] {e}", file=sys.stderr)

    if not args.check_only:
        out_path = args.output or args.script
        out_path.write_text(fixed, encoding="utf-8")
        print(
            f"Lint complete: {len(fixes)} auto-fix(es), {len(warnings)} warning(s), {len(errors)} error(s). Wrote {out_path}"
        )
    else:
        print(
            f"Lint check: {len(fixes)} fixable issue(s), {len(warnings)} warning(s), {len(errors)} error(s)."
        )

    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
