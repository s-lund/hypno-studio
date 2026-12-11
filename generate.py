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
SESSION_STYLES = ("classic", "mantra")
PROMPT_FILES: dict[tuple[str, bool], Path] = {
    ("classic", False): DEFAULT_PROMPT,
    ("classic", True): COMPACT_PROMPT,
    ("mantra", False): MANTRA_PROMPT,
    ("mantra", True): MANTRA_COMPACT_PROMPT,
}
SCRIPTS_DIR = PROJECT_ROOT / "scripts"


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


def build_section_user_prompt(
    brief: SessionBrief,
    section: BriefSection,
    section_index: int,
    total_sections: int,
    prior_sections: list[tuple[str, str]],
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
        payload["chat_template_kwargs"] = {"enable_thinking": False}

    t0 = time.monotonic()
    collected: list[str] = []
    chunk_count = 0

    with requests.post(url, json=payload, stream=True, timeout=(15, 600)) as resp:
        resp.raise_for_status()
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

    # Strip any accidental Gemma thought tags if present
    final_text = re.sub(r"<\|thought\|>.*?<\|/thought\|>", "", final_text, flags=re.DOTALL).strip()
    final_text = re.sub(r"<thought>.*?</thought>", "", final_text, flags=re.DOTALL).strip()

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
) -> Path:
    prompt_path = resolve_prompt_path(style=style, use_compact_prompt=use_compact_prompt)
    system_prompt = prompt_path.read_text(encoding="utf-8").strip()
    brief = parse_brief(brief_path)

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
        # Generous token budget: ~2.5x target words plus tags, min 512, max 3072
        max_tokens = min(max(int(section.target_words * 3.0) + 256, 512), 3072)
        user_prompt = build_section_user_prompt(
            brief=brief,
            section=section,
            section_index=idx,
            total_sections=len(selected_sections),
            prior_sections=generated,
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
        help="Session style: classic (guided trance) or mantra (subconscious framing & repetition)",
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
        help="Allow Gemma thinking tokens (disabled by default)",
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
        )
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
