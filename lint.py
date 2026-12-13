#!/usr/bin/env python3
"""Validate and auto-fix tagged hypnosis scripts before TTS rendering."""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from num2words import num2words

from model_catalog import QWEN_VOICES

DEFAULT_STYLE = "[style: Speak softly and slowly, calm and soothing.]"
DEFAULT_SPEED = "[speed 0.9]"

PAUSE_MIN, PAUSE_MAX = 0.5, 10.0
SPEED_MIN, SPEED_MAX = 0.6, 1.0
MAX_WORDS_PER_LINE = 25
MAX_CONSECUTIVE_REPEATS = 3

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


def lint_script(content: str) -> tuple[str, list[str], list[str], list[str]]:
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
    args = parser.parse_args()

    if not args.script.exists():
        print(f"ERROR: Script file not found: {args.script}", file=sys.stderr)
        return 1

    original = args.script.read_text(encoding="utf-8")
    fixed, fixes, warnings, errors = lint_script(original)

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
