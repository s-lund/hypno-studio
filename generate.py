#!/usr/bin/env python3
"""Generate a tagged hypnosis script section by section from a markdown brief via llama-server."""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, get_args

import requests

import rescripting

PROJECT_ROOT = Path(__file__).resolve().parent
PROMPTS_DIR = PROJECT_ROOT / "prompts"
DEFAULTS_DIR = PROJECT_ROOT / "defaults"
SessionStyle = Literal["classic", "mantra", "identity", "rescripting"]
SESSION_STYLES = get_args(SessionStyle)
SCRIPTS_DIR = PROJECT_ROOT / "scripts"

LENGTH_PRESETS: dict[str, dict[str, Any]] = {
    "short": {
        "label": "Short",
        "max_tokens": 1536,
        "target_words": 240,
        "min_words": 160,
        "max_words": 310,
        "line_range": "25 to 35",
        "duration_hint": "2 to 3 minutes",
        "brief_scale": 0.5,
    },
    "standard": {
        "label": "Standard",
        "max_tokens": 3072,
        "target_words": 550,
        "min_words": 400,
        "max_words": 700,
        "line_range": "55 to 75",
        "duration_hint": "5 to 6 minutes",
        "brief_scale": 1.0,
    },
    "long": {
        "label": "Long",
        "max_tokens": 6144,
        "target_words": 1150,
        "min_words": 850,
        "max_words": 1450,
        "line_range": "110 to 150",
        "duration_hint": "10 to 12 minutes",
        "brief_scale": 2.0,
    },
    "extended": {
        "label": "Extended",
        "max_tokens": 12288,
        "target_words": 2900,
        "min_words": 2400,
        "max_words": 3400,
        "line_range": "275 to 360",
        "duration_hint": "25 to 30 minutes",
        "brief_scale": 5.0,
    },
}

LengthKey = Literal["short", "standard", "long", "extended"]
MULTI_SECTION_LENGTHS: tuple[str, ...] = ("long", "extended")
MAX_SCALED_SECTION_WORDS = 380

SessionPart = Literal["induction", "main", "awakener"]
SESSION_PARTS: tuple[SessionPart, ...] = ("induction", "main", "awakener")
MAIN_CONTENT = {
    "classic": "deepening, core suggestions and reinforcement",
    "mantra": "explicitly cued, concise first-person mantras ('I'/'my', max 10 words each) with scaled repetition pauses only after each mantra or standalone repeat cue, distinct from brief second-person narrator cues and praise",
    "identity": "rhythmic second-person 'you are' declarations without repetition cues",
}


def resolve_parts(parts: list[SessionPart] | None = None, no_intro_outro: bool = False) -> list[SessionPart]:
    """Accept legacy chain mode and always return the selected parts in playback order."""
    if parts is None:
        return ["main"] if no_intro_outro else list(SESSION_PARTS)
    if not isinstance(parts, list) or not parts or any(part not in SESSION_PARTS for part in parts):
        raise ValueError("Choose one or more of induction, main and awakener.")
    if len(set(parts)) != len(parts):
        raise ValueError("Choose each session part only once.")
    return [part for part in SESSION_PARTS if part in parts]


def section_part(name: str) -> SessionPart:
    """Map brief headings, including the original style-specific names, to session parts."""
    heading = re.sub(r"[^a-z]+", " ", name.lower()).strip()
    if re.match(r"^(?:intro(?:duction)?|opening|framing|priming|induction)\b", heading):
        return "induction"
    if re.match(r"^(?:awakener|awakening|outro|closing|emergence|wake(?: ?up)?|wrap ?up|return to alertness)\b", heading):
        return "awakener"
    return "main"


def parts_directive(parts: list[SessionPart], style: str) -> str:
    lines = ["Session parts in order (include only these): " + ", ".join(parts) + "."]
    if style == "rescripting":
        return "\n".join(lines + [
            "Rescripting keeps the original cue separate from an explicitly imagined response. "
            "Respect the listener's choice to skip, deliberate silence, reminders of the present and "
            "a return to the room even for Main alone. Preserve the cue and quoted words exactly. "
            "Never suggest new facts, hidden memories, stronger recall or a guaranteed change."
        ])
    if parts == ["main"]:
        lines.append("Seamless chain mode. Omit the intro and outro.")
    if "induction" in parts:
        if style == "mantra":
            lines.append("Induction: settle into relaxed, awake attention and introduce the rhythm of repetition, keeping narrator pauses brief (2s max).")
        else:
            lines.append("Induction: guide attention inward with breath and relaxation, settling into focused calm.")
    else:
        if style == "mantra":
            lines.append("Omit induction, greetings, framing and priming. Begin directly in the first selected part, while still giving an explicit repetition cue before the first mantra.")
        else:
            lines.append("Omit induction, greetings, framing and priming. Begin directly in the first selected part.")
    if "main" in parts:
        lines.append(f"Main: {MAIN_CONTENT[style]}.")
        if style == "mantra":
            lines.append(
                "Mantra cues & pacing: precede every new mantra round and the first occurrence of every new mantra "
                "with an explicit repetition cue ('Repeat after me...', 'Say these words...') before speaking it, "
                "reserving 'Say it again'/'Once more' for repeats; keep repeatable mantras strictly first-person "
                "('I'/'my') and concise (4–10 words, strictly at most 10 words so they stay effortless to repeat "
                "rather than a memorization exercise) without drifting into passive body narration; rely on natural "
                "line and blank-line gaps for narrator flow (optional 1s cue beat, 2s max for a breath or round "
                "break) and place scaled repetition pauses (2.5–8s, roughly 1s + 0.4s per word divided by speed; "
                "multiply by ~1.5x when asking the listener to repeat slower, or ~1.75x for 'even slower' / "
                "word-by-word, up to 10s) only directly after repeatable mantras or standalone repeat cues."
            )
    else:
        lines.append("Omit the main material entirely, including suggestions, mantras and identity statements.")
    if "awakener" in parts:
        lines.append("Awakener: gradually reorient to the room and finish fully alert at normal speed.")
    else:
        lines.append("Omit the awakener, emergence, closing and farewells. End on a natural pause for the next track.")
    return "\n".join(lines)


def check_script_parts(script: str, expected: list[SessionPart]) -> None:
    """Retry a draft if its section headings contradict the requested structure."""
    headings = re.findall(r"^\s*#+[ \t]*([^\r\n]+)", script, re.MULTILINE)
    if not headings and len(expected) == 1:
        # A single passage can be returned without a heading.
        return
    actual = []
    for heading in headings:
        part = section_part(heading)
        if not actual or actual[-1] != part:
            actual.append(part)
    if actual != expected:
        raise ValueError(f"Expected sections {', '.join(expected)}. Received {', '.join(actual) or 'no headings'}.")


def resolve_length_preset(
    length: str | None = None,
    max_tokens: int | None = None,
) -> tuple[str, dict[str, Any]]:
    """Resolve a canonical length key ('short'|'standard'|'long'|'extended') and preset dict."""
    if length:
        norm = length.strip().lower()
        if norm in LENGTH_PRESETS:
            return norm, LENGTH_PRESETS[norm]
        raise ValueError(
            f"Unsupported length '{length}'. Choose from: {', '.join(LENGTH_PRESETS)}."
        )
    if max_tokens is not None:
        if max_tokens <= 2048:
            return "short", LENGTH_PRESETS["short"]
        if max_tokens <= 3840:
            return "standard", LENGTH_PRESETS["standard"]
        if max_tokens <= 7168:
            return "long", LENGTH_PRESETS["long"]
        return "extended", LENGTH_PRESETS["extended"]
    return "standard", LENGTH_PRESETS["standard"]


def is_intro_or_outro_section(name: str) -> bool:
    """Return True if a section heading represents an opening intro or closing outro."""
    return section_part(name) != "main"


def local_prompt_path(style: str = "classic", use_compact_prompt: bool = False) -> Path:
    normalized = style.strip().lower()
    if normalized not in SESSION_STYLES:
        raise ValueError(
            f"Unsupported session style '{style}'. Choose from: {', '.join(SESSION_STYLES)}."
        )
    suffix = "" if normalized == "classic" else f"_{normalized}"
    variant = "_compact" if use_compact_prompt else ""
    return PROMPTS_DIR / f"system_prompt{suffix}{variant}.txt"


def resolve_prompt_path(style: str = "classic", use_compact_prompt: bool = False) -> Path:
    """Read a local override first. Never use the fallback as a save target."""
    local = local_prompt_path(style, use_compact_prompt)
    return local if local.is_file() else DEFAULTS_DIR / local.name


SAMPLING_PARAMS: dict[str, Any] = {
    "temperature": 1.0,
    "top_k": 64,
    "top_p": 0.95,
    "min_p": 0.05,
    "repeat_penalty": 1.08,
}
TEMPERATURE_MIN = 0.0
TEMPERATURE_MAX = 2.0
DEFAULT_TEMPERATURE = float(SAMPLING_PARAMS["temperature"])

LOOP_WINDOW_WORDS = 60
LOOP_MIN_DISTINCT = 8
MAX_RETRIES = 3
MAX_CONTEXT_CHARS = 12000  # Keeps cumulative prompt well under 32k tokens


@dataclass
class BriefSection:
    name: str
    target_words: int
    instructions: str


@dataclass
class SessionBrief:
    title: str
    overall_notes: str
    sections: list[BriefSection]
    style: str | None = None


_STYLE_ALIASES: dict[str, str] = {
    "classic": "classic",
    "trance": "classic",
    "classic trance": "classic",
    "mantra": "mantra",
    "mantras": "mantra",
    "mantra & affirmations": "mantra",
    "mantra and affirmations": "mantra",
    "identity": "identity",
    "identity imprint": "identity",
    "rescripting": "rescripting",
    "imagery rescripting": "rescripting",
}
_STYLE_META_RE = re.compile(r"^\s*[-*]?\s*(?:session\s+)?style\s*[:=]\s*(.+?)\s*$", re.IGNORECASE)


def normalize_session_style(raw: str | None) -> str | None:
    """Map a session style label or ID to a canonical SESSION_STYLES key, or None."""
    if not raw:
        return None
    cleaned = re.sub(r"\s*\([^)]*\)\s*$", "", raw.strip()).strip().strip("\"'`")
    cleaned = re.sub(r"\s+", " ", cleaned).lower()
    return _STYLE_ALIASES.get(cleaned)


def _split_frontmatter(lines: list[str]) -> tuple[str | None, list[str]]:
    """Strip optional YAML frontmatter and extract its session style if present."""
    if not lines or lines[0].strip() != "---":
        return None, lines
    end_idx: int | None = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break
    if end_idx is None:
        return None, lines
    style: str | None = None
    for fm_line in lines[1:end_idx]:
        m_style = _STYLE_META_RE.match(fm_line)
        if m_style:
            candidate = normalize_session_style(m_style.group(1))
            if candidate and style is None:
                style = candidate
    return style, lines[end_idx + 1 :]


def _clean_overall_notes(lines: list[str]) -> str:
    """Drop empty headings left behind after stripping header metadata."""
    cleaned = "\n".join(lines).strip()
    if not cleaned:
        return ""
    nonempty = [ln.strip() for ln in cleaned.splitlines() if ln.strip()]
    if nonempty and all(re.match(r"^##\s+", ln) for ln in nonempty):
        return ""
    return cleaned


def strip_brief_metadata(text: str) -> str:
    """Remove session-style frontmatter or header lines from brief/prompt text."""
    lines = text.splitlines()
    _, body_lines = _split_frontmatter(lines)
    kept: list[str] = []
    in_sections = False
    for line in body_lines:
        stripped = line.strip()
        if re.match(r"^##\s+sections?\b", stripped, re.IGNORECASE):
            in_sections = True
        if not in_sections:
            m_style = _STYLE_META_RE.match(line)
            if m_style and normalize_session_style(m_style.group(1)) is not None:
                continue
        kept.append(line)
    return "\n".join(kept).strip()


def parse_brief_style(source: str | Path) -> str | None:
    """Extract the intended Session style declared in a brief's frontmatter or header."""
    text = source.read_text(encoding="utf-8") if isinstance(source, Path) else source
    lines = text.splitlines()
    style, body_lines = _split_frontmatter(lines)
    if style is not None:
        return style
    for line in body_lines:
        stripped = line.strip()
        if re.match(r"^##\s+sections?\b", stripped, re.IGNORECASE):
            break
        m_style = _STYLE_META_RE.match(line)
        if m_style:
            candidate = normalize_session_style(m_style.group(1))
            if candidate is not None:
                return candidate
    return None


def parse_brief_text(text: str, default_title: str = "Session", source_label: str = "brief") -> SessionBrief:
    raw_lines = text.splitlines()
    style, lines = _split_frontmatter(raw_lines)

    title = default_title
    overall_lines: list[str] = []
    sections: list[BriefSection] = []

    in_sections = False
    current_name: str | None = None
    current_body: list[str] = []

    def flush_section() -> None:
        nonlocal current_name, current_body
        if not current_name:
            return
        target_words = 150
        # Check heading like "### induction (120 words)"
        m_head = re.search(r"\((\d+)\s*words?\)", current_name, re.IGNORECASE)
        clean_name = current_name
        if m_head:
            target_words = int(m_head.group(1))
            clean_name = re.sub(r"\s*\(\d+\s*words?\)", "", clean_name, flags=re.IGNORECASE).strip()

        instr_lines: list[str] = []
        for bl in current_body:
            m_tw = re.match(
                r"^\s*[-*]?\s*(?:target\s*word(?:\s*count|s)?|words?)\s*[:=]\s*(\d+)",
                bl,
                re.IGNORECASE,
            )
            if m_tw:
                target_words = int(m_tw.group(1))
                continue
            m_ins = re.match(r"^\s*[-*]?\s*instructions?\s*[:=]\s*(.+)$", bl, re.IGNORECASE)
            if m_ins:
                instr_lines.append(m_ins.group(1).strip())
            elif bl.strip():
                instr_lines.append(bl.strip())

        sections.append(
            BriefSection(
                name=clean_name,
                target_words=target_words,
                instructions="\n".join(instr_lines).strip() or f"Write the {clean_name} section.",
            )
        )
        current_name = None
        current_body = []

    for line in lines:
        stripped = line.strip()
        if stripped.startswith("# ") and not stripped.startswith("##"):
            title = stripped[2:].strip()
            continue

        if re.match(r"^##\s+sections?\b", stripped, re.IGNORECASE):
            in_sections = True
            continue

        if in_sections and stripped.startswith("### "):
            flush_section()
            current_name = stripped[4:].strip()
            continue

        if in_sections and stripped.startswith("## "):
            # Another H2 after Sections
            flush_section()
            in_sections = False
            overall_lines.append(line)
            continue

        if in_sections and current_name is not None:
            current_body.append(line)
        else:
            m_style = _STYLE_META_RE.match(line)
            if m_style:
                candidate = normalize_session_style(m_style.group(1))
                if candidate is not None:
                    if style is None:
                        style = candidate
                    continue
            overall_lines.append(line)

    flush_section()

    # Fallback: if no "## Sections" block was used, treat "## <name>" headings as sections
    if not sections:
        overall_lines = []
        for line in lines:
            stripped = line.strip()
            if stripped.startswith("# ") and not stripped.startswith("##"):
                title = stripped[2:].strip()
                continue
            if stripped.startswith("## "):
                flush_section()
                current_name = stripped[3:].strip()
                continue
            if current_name is not None:
                current_body.append(line)
            else:
                m_style = _STYLE_META_RE.match(line)
                if m_style:
                    candidate = normalize_session_style(m_style.group(1))
                    if candidate is not None:
                        if style is None:
                            style = candidate
                        continue
                overall_lines.append(line)
        flush_section()

    if not sections:
        raise ValueError(
            f"No sections found in brief {source_label}. Add '## Sections' with '### <section name>' headings."
        )

    overall_notes = _clean_overall_notes(overall_lines)
    return SessionBrief(title=title, overall_notes=overall_notes, sections=sections, style=style)


def parse_brief(path: Path) -> SessionBrief:
    text = path.read_text(encoding="utf-8")
    return parse_brief_text(text, default_title=path.stem.replace("_", " ").title(), source_label=str(path))


def wait_for_server(base_url: str, timeout_s: float = 180.0, poll_interval: float = 2.0) -> None:
    """Wait until llama-server reports healthy on /health or /v1/models."""
    base = base_url.rstrip("/")
    deadline = time.monotonic() + timeout_s
    last_err = ""

    while time.monotonic() < deadline:
        try:
            r = requests.get(f"{base}/health", timeout=5)
            if r.status_code == 200:
                try:
                    data = r.json()
                    if data.get("status") in ("ok", "no slot available"):
                        return
                except ValueError:
                    return
            elif r.status_code == 503:
                last_err = f"server loading model (HTTP 503: {r.text[:120]})"
            else:
                # Fallback check on /v1/models
                rm = requests.get(f"{base}/v1/models", timeout=5)
                if rm.status_code == 200:
                    return
                last_err = f"HTTP {r.status_code}"
        except requests.RequestException as exc:
            last_err = str(exc)

        time.sleep(poll_interval)

    raise RuntimeError(
        f"llama-server at {base_url} did not become healthy within {timeout_s:.0f}s (last error: {last_err})."
    )


def summarize_previous_sections(generated: list[tuple[str, str]]) -> str:
    """Return full prior sections when short, or compact summary + latest section when long."""
    full_text = "\n\n".join(text for _, text in generated)
    if len(full_text) <= MAX_CONTEXT_CHARS or len(generated) <= 1:
        return full_text

    # Summarize all sections except the most recent one, keep the latest section verbatim
    parts: list[str] = ["[Summary of earlier sections]"]
    for name, sec_text in generated[:-1]:
        lines = [ln.strip() for ln in sec_text.splitlines() if ln.strip()]
        spoken = [ln for ln in lines if not ln.startswith("#") and not ln.startswith("[")]
        tags = [ln for ln in lines if ln.startswith("[style:") or ln.startswith("[speed")]
        last_tags = tags[-2:] if tags else []
        preview = spoken[:2] + (["..."] if len(spoken) > 4 else []) + spoken[-2:]
        summary_block = f"# {name}\n" + "\n".join(last_tags + preview)
        parts.append(summary_block)

    parts.append("\n[Most recent section verbatim]")
    parts.append(generated[-1][1])
    return "\n\n".join(parts)


def check_loop_guard(text: str) -> tuple[bool, int]:
    """Return (loop_detected, distinct_word_count) over the last 60 words."""
    words = re.findall(r"[a-zA-Z0-9']+", text.lower())
    if len(words) < LOOP_WINDOW_WORDS:
        return False, len(set(words))
    window = words[-LOOP_WINDOW_WORDS:]
    distinct = len(set(window))
    return distinct < LOOP_MIN_DISTINCT, distinct


def split_oversized_sections(
    sections: list[BriefSection],
    max_words: int = MAX_SCALED_SECTION_WORDS,
) -> list[BriefSection]:
    """Split very large sections into balanced parts so each LLM call stays in its sweet spot."""
    result: list[BriefSection] = []
    for sec in sections:
        if sec.target_words <= max_words:
            result.append(sec)
            continue
        part_count = max(2, math.ceil(sec.target_words / 340))
        base, rem = divmod(sec.target_words, part_count)
        for idx in range(part_count):
            words = base + (1 if idx < rem else 0)
            if idx == 0:
                stage_note = (
                    f"(Part 1 of {part_count} of this section: open and develop the first stage calmly "
                    "without rushing ahead.)"
                )
            elif idx == part_count - 1:
                stage_note = (
                    f"(Part {part_count} of {part_count} of this section: deepen and smoothly complete "
                    "this section's arc without repeating earlier parts.)"
                )
            else:
                stage_note = (
                    f"(Part {idx + 1} of {part_count} of this section: continue seamlessly from the "
                    "previous part with fresh imagery and deeper pacing, without repeating earlier lines.)"
                )
            result.append(
                BriefSection(
                    name=f"{sec.name} - part {idx + 1}",
                    target_words=words,
                    instructions=f"{sec.instructions}\n{stage_note}",
                )
            )
    return result


def scale_brief_to_target(
    brief: SessionBrief,
    target_total: int,
    *,
    split_oversized: bool = False,
) -> SessionBrief:
    """Proportionally rescale a brief's section word budgets to match target_total."""
    current = sum(s.target_words for s in brief.sections)
    if current <= 0:
        return brief
    ratio = target_total / float(current)
    scaled = [
        BriefSection(
            name=s.name,
            target_words=max(50, int(round(s.target_words * ratio))),
            instructions=s.instructions,
        )
        for s in brief.sections
    ]
    if split_oversized:
        scaled = split_oversized_sections(scaled)
    return SessionBrief(title=brief.title, overall_notes=brief.overall_notes, sections=scaled, style=brief.style)


def apply_brief_options(
    brief: SessionBrief,
    length_key: str = "standard",
    no_intro_outro: bool = False,
    parts: list[SessionPart] | None = None,
) -> SessionBrief:
    """Scale the brief and group selected sections in playback order."""
    _, preset = resolve_length_preset(length=length_key)
    scale = float(preset["brief_scale"])
    sections = brief.sections
    if parts is not None or no_intro_outro:
        sections = []
        for part in resolve_parts(parts, no_intro_outro):
            matching = [s for s in brief.sections if section_part(s.name) == part]
            if not matching:
                raise ValueError(f"No {part} section in this brief. Add a '### {part}' heading or deselect it.")
            sections.extend(matching)

    scaled = [
        BriefSection(
            name=s.name,
            target_words=max(50, int(round(s.target_words * scale))),
            instructions=s.instructions,
        )
        for s in sections
    ]
    if scale > 2.0:
        scaled = split_oversized_sections(scaled)
    return SessionBrief(title=brief.title, overall_notes=brief.overall_notes, sections=scaled, style=brief.style)


Expansion = Literal["light", "balanced", "creative", "unlimited"]
EXPANSIONS = {
    "light": "Aim for 5 short sentences (4–6). Clarify and organize only the ideas already present.",
    "balanced": "Aim for 10 short, clear sentences (8–12). Develop only closely related ideas.",
    "creative": "Aim for 16 short sentences (15–20). Explore a few new angles within the original goal.",
    "unlimited": (
        "Write with no sentence or word limit. Expand the notes thoroughly and richly across the full "
        "arc of the session, exploring vivid sensory details, atmosphere, pacing, transitions, and "
        "varied angles within the original goal."
    ),
}


def build_development_prompts(prompt: str, directions: str, style: str, length_key: str,
                              no_intro_outro: bool, structured: bool,
                              parts: list[SessionPart] | None = None,
                              expansion: Expansion = "balanced") -> tuple[str, str]:
    """Develop notes for the writer, keeping script generation a separate decision."""
    if style == "rescripting":
        raise ValueError("Develop only the imagined actions with rescripting.draft_actions.")
    system = (
        "You are a creative editor planning a narrated session for one speaker. "
        "Return only a standalone writing prompt for a scriptwriter, in the language of the notes. "
        "Focus on session-specific topic, imagery, themes and content goals. "
        "The scriptwriter's system prompt already defines the speaker persona, perspective rules, "
        "and TTS delivery tags or speed and pause mechanics — do not repeat those rules in the notes. "
        "The listener hears a spoken voice. Describe how the narrator should evoke any sounds "
        "and imagery through words and pacing. Leave out audio production instructions. "
        "Never write the spoken script, delivery tags, a preamble, commentary or code fences. "
        "Keep the user's intent, boundaries and specific details. Follow their new directions "
        "where they change the notes. Do not invent personal circumstances, unrelated goals, "
        "restrictions or commitments. Avoid generic filler."
    )
    if structured:
        system += (
            " Write a Markdown brief with '# Session Brief: <title>', "
            f"'Session style: {style}' on the next line, '## Overall Tone and Notes', "
            "'## Sections', then '### <name>' per section, each with '- Target words: <number>' "
            "and '- Instructions: <details>'. Keep notes and section instructions focused on topic, "
            "imagery and section goals — never include [style: ...], [speed ...], [pause ...] tags "
            "or global persona definitions. Preserve existing section names and word targets "
            "unless directed otherwise. New sections should total about 550 words before length scaling."
        )
    elif expansion == "unlimited":
        system += (
            " Write plain text without headings or lists. " + EXPANSIONS[expansion]
            + " Write clear instructions to the writer with as much detail and as many sentences "
            "as the concept warrants, without padding or repetition."
        )
    else:
        system += (
            " Write plain text without headings or lists. " + EXPANSIONS[expansion]
            + " Each sentence is a short instruction to the writer. Use one idea and about 6 to 12 "
            "words per sentence. The session duration does not change this target."
        )
    styles = {
        "classic": "classic guided trance with relaxation and suggestions",
        "mantra": "first-person mantras with explicit repetition cues and scaled pauses for repetition",
        "identity": "identity statements addressed to 'you', without asking for repetition",
    }
    clean_notes = strip_brief_metadata(prompt)
    user = f"Session style: {styles[style]}. Length: {length_key}."
    user += "\n" + parts_directive(resolve_parts(parts, no_intro_outro), style)
    if structured:
        user += "\nPrefix each section heading with its part name. Preserve only selected sections."
    user += f"\n\nNotes:\n{clean_notes}"
    if directions.strip():
        user += f"\n\nNew directions:\n{directions.strip()}"
    if not structured:
        if expansion == "unlimited":
            user += (
                "\n\nReturn only the expanded notes for the writer. " + EXPANSIONS[expansion]
                + " Put each sentence on its own line without numbering. Start with editing verbs "
                "such as Describe, Emphasize, Keep, Mention or Avoid. Example of the requested style: "
                "'Describe the setting in simple terms. Keep the tone warm.' "
                "Never address the listener or write dialogue."
            )
        else:
            user += (
                "\n\nReturn only the expanded notes for the writer. " + EXPANSIONS[expansion]
                + " Put each short sentence on its own line without numbering. Start with editing verbs "
                "such as Describe, Emphasize, Keep, Mention or Avoid. Example of the requested style: "
                "'Describe the setting in simple terms. Keep the tone warm.' "
                "Never address the listener or write dialogue. Limit each sentence to 12 words."
            )
    return system, user


def build_revision_prompt(script: str, directions: str, no_intro_outro: bool,
                          parts: list[SessionPart] | None = None, style: str = "classic") -> str:
    return (
        "Revise the following existing script. Return the complete revised script, including "
        "unchanged passages. Keep the wording, length, order, section headings and delivery tags "
        "wherever the requested changes allow. Do not summarize or describe edits.\n\n"
        f"Existing script:\n{script.strip()}\n\n"
        f"Requested changes:\n{directions.strip()}\n"
        + parts_directive(resolve_parts(parts, no_intro_outro), style)
    )


def with_directions(prompt: str, directions: str | None) -> str:
    if not directions:
        return prompt
    return (
        f"{prompt}\n\nNew creative directions for this session (override conflicting details "
        f"in the original prompt, keep the selected session parts and required output format):\n{directions.strip()}"
    )


def build_freeform_user_prompt(
    prompt: str,
    style: str = "classic",
    length_key: str = "standard",
    no_intro_outro: bool = False,
    parts: list[SessionPart] | None = None,
) -> str:
    """Wrap a freeform prompt with the desired length and session structure."""
    key, preset = resolve_length_preset(length=length_key)
    norm_style = style.strip().lower() if style else "classic"
    if norm_style == "rescripting":
        raise ValueError("Use the structured Rescripting fields instead of a freeform prompt.")

    lines = [
        strip_brief_metadata(prompt),
        "",
        "[Length & Structure Directive]",
        (
            f"- Target length: {preset['label'].upper()} — aim for approximately "
            f"{preset['target_words']} spoken words (acceptable range: {preset['min_words']}–{preset['max_words']} "
            f"spoken words, roughly {preset['line_range']} spoken lines, ~{preset['duration_hint']} of audio)."
        ),
    ]

    selected = resolve_parts(parts, no_intro_outro)
    if key == "short":
        lines.append("Keep each selected part compact, with crisp pauses.")
    else:
        lines.append("Flesh out the selected material with cohesive sensory imagery, natural pacing and varied detail.")

    lines.append(parts_directive(selected, norm_style))
    lines.append("Use exactly these section headings in order: " + ", ".join(f"# {p}" for p in selected)
                 + ". Begin each section with [style: ...] and [speed ...] tags.")

    return "\n".join(lines)


def build_long_outline_prompts(
    prompt: str,
    style: str = "classic",
    no_intro_outro: bool = False,
    parts: list[SessionPart] | None = None,
    length_key: str = "long",
) -> tuple[str, str]:
    """Plan against the same section names and budgets used if planning fails."""
    key, preset = resolve_length_preset(length=length_key)
    if key not in MULTI_SECTION_LENGTHS:
        key, preset = "long", LENGTH_PRESETS["long"]
    norm_style = style.strip().lower() if style else "classic"
    selected = resolve_parts(parts, no_intro_outro)
    template = build_fallback_long_brief(prompt, norm_style, parts=selected, length_key=key)
    section_count = len(template.sections)
    arc_hint = ", ".join(f"### {s.name} (~{s.target_words} words)" for s in template.sections)
    target_words = int(preset["target_words"])

    planner_system = (
        "You are a structured hypnosis session planner. Output ONLY a Markdown session brief "
        "using exact headings '# Session Brief: <Title>', '## Overall Tone and Notes', and "
        "'## Sections' with '### <section name>' subsections. Each subsection must include "
        "'- Target words: <number>' and '- Instructions: <2-4 concrete sentences expanding on the user prompt>'. "
        "Focus only on session-specific topic, imagery, themes and section goals. "
        "The scriptwriter's system prompt already handles speaker persona, perspective rules, "
        "and TTS delivery tags or speed and pause mechanics — do not repeat those rules. "
        "Do not write any script lines or tags; write only the planning brief."
    )
    planner_user = (
        f"Expand this user prompt into a rich, cohesive {section_count}-section Markdown brief for an "
        f"{preset['label'].upper()} (~{preset['duration_hint']}, ~{target_words:,} spoken words total) "
        f"audio session in '{norm_style}' style.\n"
        f"{parts_directive(selected, norm_style)}\nUse these exact headings in order: {arc_hint}.\n"
        "Actively fill in the blanks: invent complementary sensory imagery, concrete psychological angles, "
        "and distinct escalating themes across sections so they build naturally without repeating each other.\n\n"
        f"User prompt:\n{strip_brief_metadata(prompt)}"
    )
    return planner_system, planner_user


def _build_extended_sections(clean_prompt: str, norm_style: str, selected: list[SessionPart]) -> list[BriefSection]:
    """Build an 8–10 section arc (~2900 words total) keeping every section in the ~240–370 word sweet spot."""
    if norm_style == "mantra":
        core = [
            BriefSection("mantra cycle one", 290, f"Explicitly cue the listener before introducing two concise first-person mantras (max 10 words each) derived from ({clean_prompt}), establishing a calm, unhurried rhythm without passive body narration."),
            BriefSection("mantra cycle two", 300, f"Explicitly cue each new concise first-person mantra (max 10 words each) exploring a fresh angle of ({clean_prompt})."),
            BriefSection("mantra cycle three", 300, f"Explicitly cue two grounded first-person mantras (max 10 words each) connecting ({clean_prompt}) to calm, familiar everyday moments."),
            BriefSection("mantra cycle four", 300, f"Explicitly cue two deeper first-person mantras (max 10 words each) reinforcing ease, steadiness, and trust around ({clean_prompt})."),
            BriefSection("mantra cycle five", 300, f"Explicitly cue fresh variations of concise first-person mantras (max 10 words each) deepening emotional resonance with ({clean_prompt})."),
            BriefSection("reinforcement one", 290, f"Cue each repetition round clearly as you return to the key concise first-person mantras (max 10 words each) of ({clean_prompt}) with slower, steadier cadence."),
            BriefSection("reinforcement two", 290, f"Cue another calm round linking the central short first-person mantras (max 10 words each) of ({clean_prompt}) to realistic daily situations."),
            BriefSection("deep echo", 280, f"Lead the final cued mantra round bringing the core short first-person phrases (max 10 words each) of ({clean_prompt}) together calmly so the mindset lingers effortlessly afterward."),
        ]
    elif norm_style == "identity":
        core = [
            BriefSection("identity foundation", 290, f"Establish the core qualities and grounded mindset around: {clean_prompt}."),
            BriefSection("identity deepening", 300, f"Deepen the felt sense of embodying ({clean_prompt}) with calm, steady conviction."),
            BriefSection("identity practice", 300, f"Explore varied angles and realistic everyday situations that naturally express: {clean_prompt}."),
            BriefSection("everyday presence", 300, f"Describe ordinary daily moments where ({clean_prompt}) shows up effortlessly in posture, voice, and attention."),
            BriefSection("behavioral imprint", 300, f"Connect concrete everyday choices and calm reflexes to: {clean_prompt}."),
            BriefSection("inner steadiness", 290, f"Reinforce quiet resilience and composure around ({clean_prompt}) even during busy or demanding moments."),
            BriefSection("deep reinforcement", 290, f"Layer the strongest traits of ({clean_prompt}) together into an unhurried, unified perspective."),
            BriefSection("lasting integration", 280, f"Bring every thread of ({clean_prompt}) into a calm, natural, enduring sense of self."),
        ]
    else:
        core = [
            BriefSection("deepener one", 290, f"Guide an unhurried initial deepening descent (such as slow breaths, gentle heaviness, or quiet steps) preparing the listener for: {clean_prompt}."),
            BriefSection("deepener two", 290, f"Deepen stillness further with a peaceful sensory sanctuary where thoughts settle softly around: {clean_prompt}."),
            BriefSection("core suggestions one", 310, f"Introduce the primary hypnotic suggestions around: {clean_prompt}, using vivid sensory imagery and unhurried pacing."),
            BriefSection("core suggestions two", 310, f"Approach ({clean_prompt}) from fresh emotional and perceptual angles, layering ease, mental quiet, and steady attention."),
            BriefSection("core suggestions three", 310, f"Deepen absorption into ({clean_prompt}) through immersive metaphors and gentle somatic cues."),
            BriefSection("reinforcement one", 300, f"Connect ({clean_prompt}) to realistic, familiar everyday situations where the mindset surfaces naturally."),
            BriefSection("reinforcement two", 290, f"Strengthen quiet confidence and lasting calm around ({clean_prompt}), revisiting key feelings from a fresh angle without repeating lines."),
            BriefSection("deep integration", 290, f"Bring all threads of ({clean_prompt}) together into calm, lingering stillness so the suggestions settle deeply."),
        ]

    sections: list[BriefSection] = []
    if "induction" in selected:
        if "main" in selected:
            if norm_style == "mantra":
                sections.extend([
                    BriefSection("framing", 220, "Introduce the extended mantra session and settle into relaxed, awake attention."),
                    BriefSection("priming", 220, "Settle breathing and establish the calm rhythm of cued repetition."),
                ])
            else:
                sections.extend([
                    BriefSection("induction - settling", 220, "Settle comfortably and notice the slow, unhurried rhythm of breathing."),
                    BriefSection("induction - relaxation", 240, "Release tension gradually from head to toe, guiding attention gently inward."),
                ])
        elif selected == ["induction"]:
            sections.extend([
                BriefSection("induction - settling", 350, "Find a comfortable position and let outside concerns wait."),
                BriefSection("induction - breath", 360, "Follow the slow, steady rhythm of each inhale and exhale."),
                BriefSection("induction - upper body", 370, "Soften the forehead, jaw, neck, shoulders, and arms."),
                BriefSection("induction - lower body", 370, "Let warmth and ease move gently through the torso, legs, and feet."),
                BriefSection("induction - quiet mind", 360, "Allow passing thoughts to drift like distant clouds without holding onto them."),
                BriefSection("induction - sensory focus", 370, "Narrow attention gently to a single calm, grounding sensory image."),
                BriefSection("induction - gentle drift", 360, "Notice how effortlessly awareness softens into deeper quiet."),
                BriefSection("induction - deep stillness", 360, "Rest comfortably in steady, receptive stillness ready for what follows."),
            ])
        else:
            sections.extend([
                BriefSection("induction - settling", 360, "Find a comfortable position and notice the breath."),
                BriefSection("induction - relaxation", 370, "Slowly relax the body from head to toe."),
                BriefSection("induction - focus", 360, "Narrow attention gently to a quiet sensory image."),
                BriefSection("induction - stillness", 360, "Rest calmly in steady, focused stillness."),
            ])

    if "main" in selected:
        if len(selected) == 3:
            sections.extend([*core[:6], core[-1]])
        elif len(selected) == 2:
            sections.extend([*core[:6], core[-1]])
        else:
            sections.extend(core)

    if "awakener" in selected:
        if "main" in selected:
            sections.append(
                BriefSection(
                    "awakener",
                    240,
                    "Count up unhurriedly from one to five, returning gradually and comfortably to clear, grounded alertness.",
                )
            )
        elif selected == ["awakener"]:
            sections.extend([
                BriefSection("awakener - breath", 360, "Invite a slightly deeper breath and notice the gentle rise of the chest."),
                BriefSection("awakener - warmth", 360, "Feel quiet energy returning slowly to the center of the body."),
                BriefSection("awakener - fingers and toes", 360, "Bring light, easy awareness to fingers, hands, ankles, and feet."),
                BriefSection("awakener - body awareness", 370, "Notice the solid support of the chair or surface beneath you."),
                BriefSection("awakener - sounds", 360, "Let familiar sounds in the room come back into clear, calm focus."),
                BriefSection("awakener - clarity", 370, "Feel the mind brightening gently, carrying forward calm and focus."),
                BriefSection("awakener - count up", 360, "Count unhurriedly from one to five, growing lighter and clearer on each number."),
                BriefSection("awakener - full alertness", 360, "Open the eyes comfortably and finish refreshed, grounded, and fully alert."),
            ])
        else:
            sections.extend([
                BriefSection("awakener - awareness", 360, "Gently bring attention back to breathing and physical sensations."),
                BriefSection("awakener - sensation", 360, "Notice the weight and warmth of the body resting in the room."),
                BriefSection("awakener - movement", 360, "Invite gentle movement into fingers, shoulders, and posture."),
                BriefSection("awakener - alertness", 370, "Count up from one to five, returning smoothly to clear, comfortable alertness."),
            ])

    return sections


def build_fallback_long_brief(
    prompt: str,
    style: str = "classic",
    no_intro_outro: bool = False,
    parts: list[SessionPart] | None = None,
    length_key: str = "long",
) -> SessionBrief:
    """Deterministic fallback multi-section brief totaling ~1150 (long) or ~2900 (extended) words."""
    key, preset = resolve_length_preset(length=length_key)
    if key not in MULTI_SECTION_LENGTHS:
        key, preset = "long", LENGTH_PRESETS["long"]
    target_total = int(preset["target_words"])
    norm_style = style.strip().lower() if style else "classic"
    if norm_style == "rescripting":
        raise ValueError("Rescripting uses timed pauses and a single pass through the cue.")
    clean_prompt = strip_brief_metadata(prompt)
    selected = resolve_parts(parts, no_intro_outro)

    if key == "extended":
        sections = _build_extended_sections(clean_prompt, norm_style, selected)
        scale = target_total / sum(s.target_words for s in sections)
        for section in sections:
            section.target_words = round(section.target_words * scale)
        return SessionBrief(
            title="Extended Deep Session",
            overall_notes=f"User prompt:\n{clean_prompt}",
            sections=sections,
            style=norm_style,
        )

    if norm_style == "mantra":
        core = [
            BriefSection("mantra cycle one", 290, f"Explicitly cue the listener before introducing two concise first-person mantras (max 10 words each) derived from the topic ({clean_prompt}), building smoothly from the main theme without drifting into passive body narration."),
            BriefSection("mantra cycle two", 300, f"Explicitly cue each new first-person mantra (max 10 words each) as you offer two fresh mantras exploring another angle of ({clean_prompt}) and connect them to familiar everyday situations."),
            BriefSection("reinforcement", 290, f"Cue each repetition round clearly as you return to the key concise first-person mantras (max 10 words each) of ({clean_prompt}) with deeper, steadier focus so the ideas sink in naturally."),
            BriefSection("deep echo", 270, f"Lead the final cued mantra round bringing the central short first-person phrases (max 10 words each) of ({clean_prompt}) together calmly so the mindset lingers easily afterward."),
        ]
    elif norm_style == "identity":
        core = [
            BriefSection("identity foundation", 290, f"Establish the core qualities and mindset around: {clean_prompt}."),
            BriefSection("identity practice", 300, f"Explore varied angles and everyday situations that embody: {clean_prompt}."),
            BriefSection("behavioral imprint", 290, f"Connect concrete everyday actions and reflexes to: {clean_prompt}."),
            BriefSection("deep reinforcement", 270, f"Bring the main traits of ({clean_prompt}) together into a steady, lasting sense of self."),
        ]
    else:
        core = [
            BriefSection("deepener", 280, f"Guide a slow, unhurried deepening descent (such as a quiet staircase or waves of warmth) preparing the listener for: {clean_prompt}."),
            BriefSection("core suggestions one", 300, f"Introduce the primary hypnotic suggestions around: {clean_prompt}, using vivid sensory imagery and unhurried pacing."),
            BriefSection("core suggestions two", 300, f"Approach ({clean_prompt}) from fresh angles, layering emotional ease, mental quiet, and steady attention."),
            BriefSection("reinforcement", 270, f"Connect ({clean_prompt}) to a small, realistic habit the listener can practice."),
        ]

    sections = []
    if "induction" in selected:
        if "main" in selected:
            induction_instr = (
                "Settle the listener into relaxed, awake attention and introduce the rhythm of repetition."
                if norm_style == "mantra"
                else "Settle the listener into relaxed, focused attention."
            )
            sections.append(BriefSection("induction", 200, induction_instr))
        else:
            sections.extend([
                BriefSection("induction - settling", 350, "Find a comfortable position and notice the breath."),
                BriefSection("induction - relaxation", 400, "Slowly relax the body from head to toe."),
                BriefSection("induction - focus", 400, "Narrow attention gently to a quiet sensory image."),
            ])
    if "main" in selected:
        if len(selected) == 3:
            core = [core[0], core[1], core[-1]]
        sections.extend(core)
    if "awakener" in selected:
        if "main" not in selected:
            sections.extend([
                BriefSection("awakener - awareness", 400, "Gently bring attention back to breathing and physical sensations."),
                BriefSection("awakener - movement", 400, "Gradually notice the room and invite gentle movement."),
            ])
        sections.append(BriefSection("awakener", 160 if "main" in selected else 350,
                                     "Count up from one to five, returning smoothly to clear, comfortable alertness."))

    # The length preset applies to the whole selected piece, even for one part.
    scale = target_total / sum(s.target_words for s in sections)
    for section in sections:
        section.target_words = round(section.target_words * scale)

    return SessionBrief(
        title="Extended Session",
        overall_notes=f"User prompt:\n{clean_prompt}",
        sections=sections,
        style=norm_style,
    )


def build_section_user_prompt(
    brief: SessionBrief,
    section: BriefSection,
    section_index: int,
    total_sections: int,
    prior_sections: list[tuple[str, str]],
    no_intro_outro: bool = False,
    parts: list[SessionPart] | None = None,
    style: str = "classic",
) -> str:
    selected = resolve_parts(parts, no_intro_outro)
    context = [f"Session: {brief.title}"]
    if brief.overall_notes:
        context.append(f"Overall session notes:\n{brief.overall_notes}")

    context.append(
        f"Section {section_index + 1} of {total_sections}: #{section.name}\n"
        f"Target spoken word count: approximately {section.target_words} words.\n"
        f"Section instructions:\n{section.instructions}"
    )
    context.append(parts_directive(selected, style))
    context.append(f"Write only this section of the {section_part(section.name)} part. "
                   "Do not include material from other parts, even if the notes request it.")
    if style == "mantra" and section_part(section.name) == "main":
        context.append(
            "Make this mantra section self-contained for the listener: give an explicit repetition cue before "
            "each new first-person ('I'/'my') mantra, keep every repeatable mantra to at most 10 words so it is "
            "effortless to echo without memorizing, use continuation cues ('Say it again...', 'Now say the words "
            "slower.') only after a mantra is introduced, and place scaled [pause 2.5]–[pause 8] repetition "
            "windows (extended by ~1.5x–1.75x, up to [pause 10], whenever asking the listener to say the words "
            "slower) only after repeatable mantras or standalone repeat cues (no [pause 3]+ on narrator lines)."
        )
    if section_index < total_sections - 1:
        context.append("Leave the session open. No closing or final wake-up yet.")

    if prior_sections:
        ctx = summarize_previous_sections(prior_sections)
        context.append(
            "Previously written sections (continue smoothly from here; do NOT repeat earlier sections):\n"
            f"---\n{ctx}\n---"
        )

    context.append(
        f"Write ONLY the '# {section.name}' section now. "
        f"Start with '# {section.name}' followed by appropriate [style: ...] and [speed ...] tags. "
        "Follow every format rule strictly."
    )
    return "\n\n".join(context)


def stream_section(
    base_url: str,
    system_prompt: str,
    user_prompt: str,
    max_tokens: int,
    enable_thinking: bool = False,
    echo_stream: bool = False,
    temperature: float | None = None,
) -> tuple[str, int, float]:
    """
    Stream one section from llama-server with loop guard.
    Returns: (text, approx_chunks, elapsed_seconds)
    Raises ValueError on loop detection or empty output.
    """
    url = f"{base_url.rstrip('/')}/v1/chat/completions"
    sampling = dict(SAMPLING_PARAMS)
    if temperature is not None:
        sampling["temperature"] = round(float(temperature), 2)
    payload: dict[str, Any] = {
        "model": "local",
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "stream": True,
        "max_tokens": max_tokens,
        **sampling,
    }
    if not enable_thinking:
        payload["chat_template_kwargs"] = {"enable_thinking": False, "reasoning_effort": "off"}

    t0 = time.monotonic()
    collected: list[str] = []
    chunk_count = 0

    with requests.post(url, json=payload, stream=True, timeout=(15, 600)) as resp:
        resp.raise_for_status()
        # SSE is UTF-8 even when requests defaults text/event-stream to Latin-1.
        resp.encoding = "utf-8"
        for raw_line in resp.iter_lines(decode_unicode=True):
            if not raw_line:
                continue
            if not raw_line.startswith("data:"):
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
            if echo_stream:
                print(piece, end="", flush=True)

            # Check loop guard periodically as words accumulate
            current_text = "".join(collected)
            is_loop, distinct = check_loop_guard(current_text)
            if is_loop:
                if echo_stream:
                    print()
                raise ValueError(
                    f"Loop guard triggered: last {LOOP_WINDOW_WORDS} words had only {distinct} distinct words (< {LOOP_MIN_DISTINCT})."
                )

    if echo_stream:
        print()

    elapsed = time.monotonic() - t0
    final_text = "".join(collected).strip()

    # Strip any accidental thought tags if present
    final_text = re.sub(r"<\|thought\|>.*?<\|/thought\|>", "", final_text, flags=re.DOTALL).strip()
    final_text = re.sub(r"<thought>.*?</thought>", "", final_text, flags=re.DOTALL).strip()
    final_text = re.sub(r"<think>.*?</think>", "", final_text, flags=re.DOTALL).strip()
    if not final_text:
        raise ValueError("Model returned an empty response.")

    return final_text, chunk_count, elapsed


def default_script_name(brief: Path, style: str, parts: list[SessionPart] | None) -> str:
    if parts is None:
        return f"{brief.stem}.txt"
    return f"{brief.stem}_{style}_{'-'.join(resolve_parts(parts))}.txt"


def generate_script(
    brief_path: Path,
    output_path: Path,
    base_url: str = "http://127.0.0.1:8080",
    style: str | None = None,
    use_compact_prompt: bool = False,
    only_sections: list[str] | None = None,
    server_timeout: float = 180.0,
    enable_thinking: bool = False,
    echo_stream: bool = False,
    length: str = "standard",
    no_intro_outro: bool = False,
    parts: list[SessionPart] | None = None,
    temperature: float | None = None,
) -> Path:
    if temperature is not None and (
        not math.isfinite(temperature) or not (TEMPERATURE_MIN <= temperature <= TEMPERATURE_MAX)
    ):
        raise ValueError(f"Temperature must be between {TEMPERATURE_MIN:g} and {TEMPERATURE_MAX:g}.")
    effective_style = style or parse_brief_style(brief_path) or "classic"
    prompt_path = resolve_prompt_path(style=effective_style, use_compact_prompt=use_compact_prompt)
    system_prompt = prompt_path.read_text(encoding="utf-8").strip()
    if effective_style == "rescripting":
        selected = resolve_parts(parts, no_intro_outro)
        if only_sections:
            selected = resolve_parts([p for p in selected if p in only_sections])
        plan = rescripting.parse(brief_path.read_text(encoding="utf-8"), main="main" in selected)
        draft = ""
        if "main" in selected:
            wait_for_server(base_url, timeout_s=server_timeout)
            draft, _, _ = stream_section(base_url, system_prompt, plan.model_input(), 256,
                                         enable_thinking, temperature=0.3 if temperature is None else temperature)
        script, warning = rescripting.compose(plan, selected, draft)
        if warning:
            print(warning, file=sys.stderr)
        if echo_stream:
            print(script)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(script, encoding="utf-8")
        return output_path
    parsed_brief = parse_brief(brief_path)
    brief = apply_brief_options(parsed_brief, length_key=length, no_intro_outro=no_intro_outro, parts=parts)

    selected_sections = brief.sections
    if only_sections:
        wanted = {s.strip().lower() for s in only_sections}
        selected_sections = [s for s in brief.sections if s.name.lower() in wanted]
        if not selected_sections:
            available = ", ".join(s.name for s in brief.sections)
            raise ValueError(f"Requested section(s) {only_sections} not found. Available: {available}")

    selected_parts = list(dict.fromkeys(section_part(s.name) for s in selected_sections))
    print(f"Checking llama-server health at {base_url} ...")
    wait_for_server(base_url, timeout_s=server_timeout)
    print("llama-server is ready.")

    generated: list[tuple[str, str]] = []

    for idx, section in enumerate(selected_sections):
        # Generous token budget: ~3x target words plus tags, min 512, max 3072
        max_tokens = min(max(int(section.target_words * 3.0) + 256, 512), 3072)
        user_prompt = build_section_user_prompt(
            brief=brief,
            section=section,
            section_index=idx,
            total_sections=len(selected_sections),
            prior_sections=generated,
            parts=selected_parts,
            style=effective_style,
        )

        section_text: str | None = None
        last_error: Exception | None = None

        for attempt in range(1, MAX_RETRIES + 2):
            print(
                f"[{idx + 1}/{len(selected_sections)}] Generating section '# {section.name}' "
                f"(target ~{section.target_words} words, attempt {attempt}/{MAX_RETRIES + 1})..."
            )
            try:
                stream_kwargs: dict[str, Any] = {
                    "base_url": base_url,
                    "system_prompt": system_prompt,
                    "user_prompt": user_prompt,
                    "max_tokens": max_tokens,
                    "enable_thinking": enable_thinking,
                    "echo_stream": echo_stream,
                }
                if temperature is not None:
                    stream_kwargs["temperature"] = temperature
                text, chunks, elapsed = stream_section(**stream_kwargs)
                check_script_parts(text, [section_part(section.name)])
                spoken_words = len(
                    [
                        w
                        for ln in text.splitlines()
                        if ln.strip() and not ln.strip().startswith(("#", "["))
                        for w in ln.split()
                    ]
                )
                tps = chunks / elapsed if elapsed > 0 else 0.0
                print(
                    f"  Done '# {section.name}': ~{spoken_words} spoken words, "
                    f"{chunks} chunks in {elapsed:.1f}s ({tps:.2f} tok/s)."
                )
                section_text = text
                break
            except ValueError as exc:
                last_error = exc
                print(f"  [RETRY] Section '# {section.name}' discarded: {exc}", file=sys.stderr)
            except requests.RequestException as exc:
                last_error = exc
                print(f"  [RETRY] Request error on '# {section.name}': {exc}", file=sys.stderr)
                time.sleep(2.0)

        if section_text is None:
            raise RuntimeError(
                f"Failed to generate section '# {section.name}' after {MAX_RETRIES + 1} attempts. "
                f"Last error: {last_error}"
            )

        # Ensure section header comment is present
        first_nonempty = next((ln.strip() for ln in section_text.splitlines() if ln.strip()), "")
        if not first_nonempty.startswith("#"):
            section_text = f"# {section.name}\n{section_text}"

        generated.append((section.name, section_text))

    output_path.parent.mkdir(parents=True, exist_ok=True)
    full_script = "\n\n".join(text.strip() for _, text in generated) + "\n"
    output_path.write_text(full_script, encoding="utf-8")
    print(f"Wrote generated script to {output_path}")
    return output_path


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Generate a tagged hypnosis script from a markdown brief using llama-server."
    )
    parser.add_argument("brief", type=Path, help="Path to markdown brief in briefs/")
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=None,
        help="Output script path (default: scripts/<brief-name>.txt)",
    )
    parser.add_argument(
        "--style",
        choices=list(SESSION_STYLES),
        default=None,
        help="Session style. Defaults to the brief's Session style header, or classic. Rescripting uses the meeting_pause.md fields.",
    )
    parser.add_argument(
        "--length",
        choices=list(LENGTH_PRESETS),
        default="standard",
        help="Scale target length: short, standard, long, or extended (default: standard)",
    )
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--parts", nargs="+", choices=SESSION_PARTS,
                           help="Select one or more session parts in playback order")
    selection.add_argument(
        "--no-intro-outro",
        action="store_true",
        help="Omit intro and outro sections for seamless chaining",
    )
    parser.add_argument(
        "--compact",
        action="store_true",
        help="Use the compact system prompt for the selected style",
    )
    parser.add_argument(
        "--section",
        action="append",
        default=None,
        help="Generate only the named section(s). Can be passed multiple times or comma-separated.",
    )
    parser.add_argument(
        "--base-url",
        default="http://127.0.0.1:8080",
        help="llama-server base URL (default: http://127.0.0.1:8080)",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=180.0,
        help="Seconds to wait for llama-server /health (default: 180)",
    )
    parser.add_argument(
        "--enable-thinking",
        action="store_true",
        help="Allow thinking tokens (disabled by default)",
    )
    parser.add_argument(
        "--stream-print",
        action="store_true",
        help="Echo generated text live to stdout while streaming",
    )
    parser.add_argument(
        "--temperature",
        type=float,
        default=None,
        help=f"Model sampling temperature ({TEMPERATURE_MIN:g} to {TEMPERATURE_MAX:g}, default: {DEFAULT_TEMPERATURE:g})",
    )
    args = parser.parse_args()

    if not args.brief.exists():
        print(f"ERROR: Brief not found: {args.brief}", file=sys.stderr)
        return 1

    parts = ["main"] if args.no_intro_outro else args.parts
    effective_style = args.style or parse_brief_style(args.brief) or "classic"
    try:
        output_path = args.output or (SCRIPTS_DIR / default_script_name(args.brief, effective_style, parts))
    except ValueError as exc:
        parser.error(str(exc))
    only_sections: list[str] | None = None
    if args.section:
        only_sections = []
        for item in args.section:
            only_sections.extend([p.strip() for p in item.split(",") if p.strip()])

    try:
        generate_script(
            brief_path=args.brief,
            output_path=output_path,
            base_url=args.base_url,
            style=effective_style,
            use_compact_prompt=args.compact,
            only_sections=only_sections,
            server_timeout=args.timeout,
            enable_thinking=args.enable_thinking,
            echo_stream=args.stream_print,
            length=args.length,
            parts=parts,
            temperature=args.temperature,
        )
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
