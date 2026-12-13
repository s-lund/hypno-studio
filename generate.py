#!/usr/bin/env python3
"""Generate a tagged hypnosis script section by section from a markdown brief via llama-server."""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import requests

PROJECT_ROOT = Path(__file__).resolve().parent
DEFAULT_PROMPT = PROJECT_ROOT / "prompts" / "system_prompt.txt"
COMPACT_PROMPT = PROJECT_ROOT / "prompts" / "system_prompt_compact.txt"
MANTRA_PROMPT = PROJECT_ROOT / "prompts" / "system_prompt_mantra.txt"
MANTRA_COMPACT_PROMPT = PROJECT_ROOT / "prompts" / "system_prompt_mantra_compact.txt"
IDENTITY_PROMPT = PROJECT_ROOT / "prompts" / "system_prompt_identity.txt"
IDENTITY_COMPACT_PROMPT = PROJECT_ROOT / "prompts" / "system_prompt_identity_compact.txt"
SESSION_STYLES = ("classic", "mantra", "identity")
PROMPT_FILES: dict[tuple[str, bool], Path] = {
    ("classic", False): DEFAULT_PROMPT,
    ("classic", True): COMPACT_PROMPT,
    ("mantra", False): MANTRA_PROMPT,
    ("mantra", True): MANTRA_COMPACT_PROMPT,
    ("identity", False): IDENTITY_PROMPT,
    ("identity", True): IDENTITY_COMPACT_PROMPT,
}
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
}

_INTRO_OUTRO_SECTION_RE = re.compile(
    r"^(?:intro(?:duction)?|opening|framing|priming|induction|outro|closing|emergence|wake(?:\s*up)?|wrap(?:\s*up)?)$",
    re.IGNORECASE,
)


def resolve_length_preset(
    length: str | None = None,
    max_tokens: int | None = None,
) -> tuple[str, dict[str, Any]]:
    """Resolve a canonical length key ('short'|'standard'|'long') and preset dict."""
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
        return "long", LENGTH_PRESETS["long"]
    return "standard", LENGTH_PRESETS["standard"]


def is_intro_or_outro_section(name: str) -> bool:
    """Return True if a section heading represents an opening intro or closing outro."""
    cleaned = re.sub(r"[^a-zA-Z\s]+", " ", name).strip()
    return bool(_INTRO_OUTRO_SECTION_RE.match(cleaned))


def resolve_prompt_path(style: str = "classic", use_compact_prompt: bool = False) -> Path:
    normalized = style.strip().lower()
    if normalized not in SESSION_STYLES:
        raise ValueError(
            f"Unsupported session style '{style}'. Choose from: {', '.join(SESSION_STYLES)}."
        )
    return PROMPT_FILES[(normalized, bool(use_compact_prompt))]

SAMPLING_PARAMS: dict[str, Any] = {
    "temperature": 1.0,
    "top_k": 64,
    "top_p": 0.95,
    "min_p": 0.05,
    "repeat_penalty": 1.08,
}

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


def parse_brief(path: Path) -> SessionBrief:
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()

    title = path.stem.replace("_", " ").title()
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
                overall_lines.append(line)
        flush_section()

    if not sections:
        raise ValueError(
            f"No sections found in brief {path}. Add '## Sections' with '### <section name>' headings."
        )

    overall_notes = "\n".join(overall_lines).strip()
    return SessionBrief(title=title, overall_notes=overall_notes, sections=sections)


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


def apply_brief_options(
    brief: SessionBrief,
    length_key: str = "standard",
    no_intro_outro: bool = False,
) -> SessionBrief:
    """Scale section word budgets by length preset and optionally drop intro/outro sections."""
    _, preset = resolve_length_preset(length=length_key)
    scale = float(preset["brief_scale"])

    sections = list(brief.sections)
    if no_intro_outro:
        core_only = [s for s in sections if not is_intro_or_outro_section(s.name)]
        if core_only:
            sections = core_only

    scaled = [
        BriefSection(
            name=s.name,
            target_words=max(50, int(round(s.target_words * scale))),
            instructions=s.instructions,
        )
        for s in sections
    ]
    return SessionBrief(title=brief.title, overall_notes=brief.overall_notes, sections=scaled)


def build_development_prompts(prompt: str, directions: str, style: str, length_key: str,
                              no_intro_outro: bool, structured: bool) -> tuple[str, str]:
    """Develop notes for the writer, keeping script generation a separate decision."""
    system = (
        "You are a creative editor planning a narrated session for one speaker. "
        "Return only a standalone writing prompt for a scriptwriter, in the language of the notes. "
        "The listener hears a spoken voice. Describe how the narrator should evoke any sounds "
        "and imagery through words and pacing. Leave out audio production instructions. "
        "Never write the spoken script, delivery tags, a preamble, commentary or code fences. "
        "Keep the user's intent, boundaries and specific details. Follow their new directions "
        "where they change the notes. Fill gaps with concrete imagery, tone, pacing and a coherent "
        "progression that fits this session. Avoid generic filler."
    )
    if structured:
        system += (
            " Write a Markdown brief with '# Session Brief: <title>', '## Overall Tone and Notes', "
            "'## Sections', then '### <name>' per section, each with '- Target words: <number>' "
            "and '- Instructions: <details>'. Preserve existing section names and word targets "
            "unless directed otherwise. New sections should total about 550 words before length scaling."
        )
    else:
        system += " Write one to three concise paragraphs of plain text, without headings."
    styles = {
        "classic": "classic guided trance with relaxation and suggestions",
        "mantra": "mantras and short affirmations with pauses for repetition",
        "identity": "identity statements addressed to 'you', without asking for repetition",
    }
    user = f"Session style: {styles[style]}. Length: {length_key}."
    if no_intro_outro:
        user += " This is part of a chain. Omit the intro and outro."
    user += f"\n\nNotes:\n{prompt.strip()}"
    if directions.strip():
        user += f"\n\nNew directions:\n{directions.strip()}"
    return system, user


def build_revision_prompt(script: str, directions: str, no_intro_outro: bool) -> str:
    return (
        "Revise the following existing script. Return the complete revised script, including "
        "unchanged passages. Keep the wording, length, order, section headings and delivery tags "
        "wherever the requested changes allow. Do not summarize or describe edits.\n\n"
        f"Existing script:\n{script.strip()}\n\n"
        f"Requested changes:\n{directions.strip()}\n"
        + ("Omit the intro and outro for a seamless chain.\n" if no_intro_outro else "")
    )


def with_directions(prompt: str, directions: str | None) -> str:
    if not directions:
        return prompt
    return (
        f"{prompt}\n\nNew creative directions for this session (override conflicting details "
        f"in the original prompt, keep the required output format):\n{directions.strip()}"
    )


def build_freeform_user_prompt(
    prompt: str,
    style: str = "classic",
    length_key: str = "standard",
    no_intro_outro: bool = False,
) -> str:
    """Wrap a freeform prompt with explicit length, elaboration, and chain-mode directives."""
    key, preset = resolve_length_preset(length=length_key)
    norm_style = style.strip().lower() if style else "classic"

    lines = [
        prompt.strip(),
        "",
        "[Length & Structure Directive]",
        (
            f"- Target length: {preset['label'].upper()} — aim for approximately "
            f"{preset['target_words']} spoken words (acceptable range: {preset['min_words']}–{preset['max_words']} "
            f"spoken words, roughly {preset['line_range']} spoken lines, ~{preset['duration_hint']} of audio)."
        ),
    ]

    if key == "short":
        lines.append(
            "- Concise pacing: keep every passage tight and focused. Combine phases into at most "
            "2 or 3 compact sections (or 1–2 tight core cycles in chain mode) with crisp pauses "
            "([pause 1] to [pause 3]) and wrap up once you reach ~240 spoken words."
        )
    elif key == "standard":
        lines.append(
            "- Elaborate creatively ('fill in the blanks'): do not just paraphrase the request briefly. "
            "Flesh out the theme with cohesive sensory imagery, somatic ease, complementary angles, "
            "and 2 to 3 distinct reinforcing rounds so the script reaches the full ~550-word target."
        )
    else:
        lines.append(
            "- Full-length expansion ('fill in the blanks'): develop each phase unhurriedly with rich "
            "imagery, cascading variations, and multiple escalating rounds to reach ~1,150 spoken words."
        )

    if no_intro_outro:
        lines.append(
            "- Seamless chain mode (NO intro, NO outro): omit ALL opening greetings, framing, induction, "
            "closing remarks, farewells, and wake-up emergence. Start straight in the core material "
            "(still beginning with [style: ...] and [speed ...] tags) and end cleanly on a core line "
            "and pause tag so multiple audio files can be chained back-to-back."
        )
    elif norm_style == "identity":
        lines.append(
            "- Identity Imprint mode: speak purely in second person ('you are...', 'your mind is...'). "
            "Do NOT ask the listener to repeat lines and do NOT use first-person 'I/my' mantras."
        )

    return "\n".join(lines)


def build_long_outline_prompts(
    prompt: str,
    style: str = "classic",
    no_intro_outro: bool = False,
) -> tuple[str, str]:
    """Build (system_prompt, user_prompt) to expand a brief freeform prompt into a ~1150-word plan."""
    norm_style = style.strip().lower() if style else "classic"
    if no_intro_outro:
        section_count = 4
        if norm_style == "mantra":
            arc_hint = (
                "4 core mantra sections (e.g. mantra cycle one, mantra cycle two, "
                "deliberate repetition, silent echo reinforcement) totaling ~1150 words. "
                "Do NOT include framing, priming, intro, or closing sections."
            )
        elif norm_style == "identity":
            arc_hint = (
                "4 core identity-imprint sections (e.g. core identity waves, deeper mindset imprint, "
                "daily practice, gentle reinforcement) totaling ~1150 words. "
                "Do NOT include framing, intro, or closing sections."
            )
        else:
            arc_hint = (
                "4 core trance sections (e.g. deepener, core suggestions wave one, "
                "core suggestions wave two, deep reinforcement) totaling ~1150 words. "
                "Do NOT include induction, intro, emergence, or closing sections."
            )
    else:
        section_count = 5
        if norm_style == "mantra":
            arc_hint = (
                "5 sections (# framing ~180w, # priming ~140w, # mantra cycle one ~300w, "
                "# mantra cycle two ~340w, # closing ~190w) totaling ~1150 words."
            )
        elif norm_style == "identity":
            arc_hint = (
                "5 sections (# framing ~160w, # identity foundation ~260w, # identity practice ~300w, "
                "# deep reinforcement ~280w, # closing ~150w) totaling ~1150 words."
            )
        else:
            arc_hint = (
                "5 sections (# induction ~200w, # deepener ~240w, # core suggestions ~290w, "
                "# reinforcement ~260w, # emergence ~160w) totaling ~1150 words."
            )

    planner_system = (
        "You are a structured hypnosis session planner. Output ONLY a Markdown session brief "
        "using exact headings '# Session Brief: <Title>', '## Overall Tone and Notes', and "
        "'## Sections' with '### <section name>' subsections. Each subsection must include "
        "'- Target words: <number>' and '- Instructions: <2-4 concrete sentences expanding on the user prompt>'. "
        "Do not write any script lines or tags; write only the planning brief."
    )
    planner_user = (
        f"Expand this user prompt into a rich, cohesive {section_count}-section Markdown brief for a LONG "
        f"(~10–12 minute, ~1,150 spoken words total) audio session in '{norm_style}' style.\n"
        f"Structure: {arc_hint}\n"
        "Actively fill in the blanks: invent complementary sensory imagery, concrete psychological angles, "
        "and distinct escalating themes across sections so they build naturally without repeating each other.\n\n"
        f"User prompt:\n{prompt.strip()}"
    )
    return planner_system, planner_user


def build_fallback_long_brief(
    prompt: str,
    style: str = "classic",
    no_intro_outro: bool = False,
) -> SessionBrief:
    """Deterministic fallback multi-section brief totaling ~1150 words when outline parsing fails."""
    norm_style = style.strip().lower() if style else "classic"
    clean_prompt = prompt.strip()

    if norm_style == "mantra":
        core = [
            BriefSection("mantra cycle one", 290, f"Introduce two core first-person mantras derived from the brief ({clean_prompt}), leaving [pause 4] after each mantra and giving the listener time to practice."),
            BriefSection("mantra cycle two", 300, f"Offer two more mantras about ({clean_prompt}) and connect them to familiar situations."),
            BriefSection("reinforcement", 290, f"Return to the key themes of ({clean_prompt}) at [speed 0.8] and leave space to repeat them."),
            BriefSection("deep echo", 270, f"Close the core flow (or deepen the final round) with calm, assured repetition around ({clean_prompt}) so the phrases linger automatically."),
        ]
        if not no_intro_outro:
            sections = [
                BriefSection("framing", 180, "Introduce the practice and invite a comfortable pace."),
                BriefSection("priming", 140, "Invite the listener to repeat each line during the pauses."),
                core[0],
                core[1],
                BriefSection("subconscious reinforcement", 260, core[2].instructions),
                BriefSection("closing", 160, "Invite the listener to return to the exercise another day."),
            ]
            # Keep to 5 sections (~1150w)
            sections = [
                sections[0],
                BriefSection("priming & mantra one", 280, f"Briefly settle attention, then lead the first mantra cycle around: {clean_prompt}."),
                BriefSection("mantra cycle two", 290, core[1].instructions),
                BriefSection("subconscious reinforcement", 240, core[2].instructions),
                sections[-1],
            ]
        else:
            sections = core
    elif norm_style == "identity":
        core = [
            BriefSection("identity foundation", 290, f"Begin defining the listener directly in second person ('you are...', 'your mind is...') based on: {clean_prompt}. No repetition cues."),
            BriefSection("identity practice", 300, f"Vary the rhythm of the second-person phrases about: {clean_prompt}."),
            BriefSection("behavioral imprint", 290, f"Describe concrete everyday actions tied to: {clean_prompt}, with tight [pause 1.5]–[pause 2.5] cadence."),
            BriefSection("deep reinforcement", 270, f"Revisit the main traits at [speed 0.8] and suggest how to practice them."),
        ]
        if not no_intro_outro:
            sections = [
                BriefSection("framing", 160, "Introduce the chosen traits and offer a moment to settle."),
                core[0],
                core[1],
                BriefSection("deep reinforcement", 250, core[3].instructions),
                BriefSection("closing", 150, "Close with a gentle reminder to practice these qualities."),
            ]
        else:
            sections = core
    else:
        core = [
            BriefSection("deepener", 280, f"Guide a slow, unhurried deepening descent (e.g. staircase or waves of warmth) preparing the listener for: {clean_prompt}."),
            BriefSection("core suggestions one", 300, f"Introduce the primary hypnotic suggestions around: {clean_prompt}, using vivid sensory imagery and unhurried pacing."),
            BriefSection("core suggestions two", 300, f"Approach ({clean_prompt}) from fresh angles, layering emotional ease, mental quiet, and steady attention."),
            BriefSection("reinforcement", 270, f"Connect ({clean_prompt}) to a small, realistic habit the listener can practice."),
        ]
        if not no_intro_outro:
            sections = [
                BriefSection("induction", 200, "Begin with a slow breath and a moment of quiet."),
                BriefSection("deepener", 240, core[0].instructions),
                BriefSection("core suggestions", 300, f"Develop rich, multi-layered suggestions around: {clean_prompt}."),
                BriefSection("reinforcement", 250, core[3].instructions),
                BriefSection("emergence", 160, "Count back up to five at normal speed and return attention to the room."),
            ]
        else:
            sections = core

    return SessionBrief(
        title="Extended Session",
        overall_notes=f"User prompt:\n{clean_prompt}",
        sections=sections,
    )


def build_section_user_prompt(
    brief: SessionBrief,
    section: BriefSection,
    section_index: int,
    total_sections: int,
    prior_sections: list[tuple[str, str]],
    no_intro_outro: bool = False,
) -> str:
    parts: list[str] = [
        f"Session: {brief.title}",
    ]
    if brief.overall_notes:
        parts.append(f"Overall session notes:\n{brief.overall_notes}")

    parts.append(
        f"Section {section_index + 1} of {total_sections}: #{section.name}\n"
        f"Target spoken word count: approximately {section.target_words} words.\n"
        f"Section instructions:\n{section.instructions}"
    )

    if no_intro_outro:
        if section_index == 0:
            parts.append(
                "Seamless chain mode: omit any opening greeting, intro, framing, or induction. "
                "Start directly in the core material after [style: ...] and [speed ...] tags."
            )
        elif section_index == total_sections - 1:
            parts.append(
                "Seamless chain mode: omit any closing remarks, goodbye, wrap-up, or wake-up emergence. "
                "End cleanly on a core spoken line and pause tag so another track can follow seamlessly."
            )
        else:
            parts.append("Seamless chain mode: stay purely in the core material with no intro or outro.")

    if prior_sections:
        ctx = summarize_previous_sections(prior_sections)
        parts.append(
            "Previously written sections (continue smoothly from here; do NOT repeat earlier sections):\n"
            f"---\n{ctx}\n---"
        )

    parts.append(
        f"Write ONLY the '# {section.name}' section now. "
        f"Start with '# {section.name}' followed by appropriate [style: ...] and [speed ...] tags. "
        "Follow every format rule strictly."
    )
    return "\n\n".join(parts)


def stream_section(
    base_url: str,
    system_prompt: str,
    user_prompt: str,
    max_tokens: int,
    enable_thinking: bool = False,
    echo_stream: bool = False,
) -> tuple[str, int, float]:
    """
    Stream one section from llama-server with loop guard.
    Returns: (text, approx_chunks, elapsed_seconds)
    Raises ValueError on loop detection or empty output.
    """
    url = f"{base_url.rstrip('/')}/v1/chat/completions"
    payload: dict[str, Any] = {
        "model": "local",
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "stream": True,
        "max_tokens": max_tokens,
        **SAMPLING_PARAMS,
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


def generate_script(
    brief_path: Path,
    output_path: Path,
    base_url: str = "http://127.0.0.1:8080",
    style: str = "classic",
    use_compact_prompt: bool = False,
    only_sections: list[str] | None = None,
    server_timeout: float = 180.0,
    enable_thinking: bool = False,
    echo_stream: bool = False,
    length: str = "standard",
    no_intro_outro: bool = False,
) -> Path:
    prompt_path = resolve_prompt_path(style=style, use_compact_prompt=use_compact_prompt)
    system_prompt = prompt_path.read_text(encoding="utf-8").strip()
    brief = apply_brief_options(parse_brief(brief_path), length_key=length, no_intro_outro=no_intro_outro)

    selected_sections = brief.sections
    if only_sections:
        wanted = {s.strip().lower() for s in only_sections}
        selected_sections = [s for s in brief.sections if s.name.lower() in wanted]
        if not selected_sections:
            available = ", ".join(s.name for s in brief.sections)
            raise ValueError(f"Requested section(s) {only_sections} not found. Available: {available}")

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
            no_intro_outro=no_intro_outro,
        )

        section_text: str | None = None
        last_error: Exception | None = None

        for attempt in range(1, MAX_RETRIES + 2):
            print(
                f"[{idx + 1}/{len(selected_sections)}] Generating section '# {section.name}' "
                f"(target ~{section.target_words} words, attempt {attempt}/{MAX_RETRIES + 1})..."
            )
            try:
                text, chunks, elapsed = stream_section(
                    base_url=base_url,
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    max_tokens=max_tokens,
                    enable_thinking=enable_thinking,
                    echo_stream=echo_stream,
                )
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
        default="classic",
        help="Session style: classic (guided trance), mantra (framing & repetition), or identity ('you are' statements)",
    )
    parser.add_argument(
        "--length",
        choices=list(LENGTH_PRESETS),
        default="standard",
        help="Scale target length: short, standard, or long (default: standard)",
    )
    parser.add_argument(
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
    args = parser.parse_args()

    if not args.brief.exists():
        print(f"ERROR: Brief not found: {args.brief}", file=sys.stderr)
        return 1

    output_path = args.output or (SCRIPTS_DIR / f"{args.brief.stem}.txt")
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
            style=args.style,
            use_compact_prompt=args.compact,
            only_sections=only_sections,
            server_timeout=args.timeout,
            enable_thinking=args.enable_thinking,
            echo_stream=args.stream_print,
            length=args.length,
            no_intro_outro=args.no_intro_outro,
        )
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
