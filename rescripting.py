"""A single, listener-chosen cue and imagined response. Studio owns the timing."""
from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass


@dataclass(frozen=True)
class Plan:
    event: str = ""
    feeling: str = ""
    need: str = ""
    first: str = ""
    then: str = ""
    recall: int = 6
    settle: int = 8

    def response(self) -> list[str]:
        return [s for s in (self.first, self.then) if s]

    def model_input(self) -> str:
        return "\n".join(f"{key}: {value}" for key, value in zip(("First", "Then"), self.response()))

    def with_response(self, actions: list[str]) -> str:
        return (f"Session style: rescripting\n\nEvent: {self.event}\nFeeling: {self.feeling}\n"
                f"Need: {self.need}\nFirst: {actions[0]}\nThen: {actions[1] if len(actions) > 1 else ''}\n"
                f"Recall pause: {self.recall}\nSettling pause: {self.settle}")


def plain(text: str) -> str:
    if any(c in text for c in "[]#") or len(text.splitlines()) > 1:
        raise ValueError("Use plain words in each Rescripting field, without headings or delivery tags.")
    return text.strip()


def parse(text: str, *, main: bool = True, develop: bool = False) -> Plan:
    fields = {}
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, sep, value = line.partition(":")
        key = key.strip().lower()
        if key == "session style":
            continue
        if not sep or key not in {"event", "feeling", "need", "first", "then", "recall pause", "settling pause"}:
            raise ValueError("Use the Rescripting fields in the meeting example. Keep each field on one line.")
        if key in fields:
            raise ValueError(f"Only one {key} field is allowed.")
        fields[key] = plain(value)
    if main and not (fields.get("event") or fields.get("feeling")):
        raise ValueError("Enter an event or a feeling. A private label such as 'that moment' is enough.")
    if main and not fields.get("first") and not (develop and fields.get("need")):
        raise ValueError("Describe the first action or words of support you want to imagine.")
    for key, dest, default in (("recall pause", "recall", 6), ("settling pause", "settle", 8)):
        seconds = fields.pop(key, str(default))
        if not re.fullmatch(r"[1-9]|10", seconds):
            raise ValueError(f"Choose a {key} of 1 to 10 whole seconds.")
        fields[dest] = int(seconds)
    return Plan(**fields)


def sentence(value: str) -> str:
    return value if value.endswith((".", "!", "?", '"', "”")) else value + "."


def _words(text: str) -> list[str]:
    return re.findall(r"[\w'’-]+", text.casefold())


def checked_response(plan: Plan, draft: str) -> list[str]:
    """Only allow perspective changes outside quotations. Reject new details."""
    lines = [plain(line) for line in draft.splitlines() if line.strip()]
    source = plan.response()
    if len(lines) != len(source):
        raise ValueError("Expected one spoken line per imagined action.")
    replacements = {"i": "you", "me": "you", "my": "your", "myself": "yourself",
                    "mine": "yours", "am": "are", "was": "were", "i'm": "you're", "i'll": "you'll"}
    for original, line, prefix in zip(source, lines, ("Imagine ", "In this version, ")):
        words = _words(original)
        actual = _words(line[len(prefix):])
        quotes = r'["“]([^"”]+)["”]'
        if (not line.startswith(prefix) or len(words) != len(actual)
                or re.findall(quotes, original) != re.findall(quotes, line)
                or any(b not in (a, replacements.get(a)) for a, b in zip(words, actual))):
            raise ValueError("The model changed the imagined response.")
    return [sentence(line) for line in lines]


DELIVERY = "[style: Speak warmly in clear conversational English, unhurried and attentive.]"
MARKER = re.compile(r"^# main - rescripting \(recall ([1-9]|10)s, settle ([1-9]|10)s\)$", re.M)
PRESENT = "# main - here and now"
RESPONSE = "# main - imagined response"
SETTLE = "# main - settling"
RETURN = " - return to room"

DEVELOP = """Suggest one or two small, concrete actions for a listener to imagine.
Use first person. Start each action with I or My.
Example: {"actions":["I check my notes.","I choose one task."]}"""

REVISE = """Revise only the supplied imagined actions according to the directions.
Keep the same number of actions. Start each action with you or your.
Studio adds the imagined framing. Example: {"actions":["you check your notes.","you choose one task."]}"""

Complete = Callable[[str, str, dict], str]


def draft_actions(complete: Complete, user: str, count: int | None = None) -> list[str]:
    """Constrain drafts separately from generating a script from approved actions."""
    low, high = (count, count) if count else (1, 2)
    schema = {"type": "object", "additionalProperties": False, "required": ["actions"],
              "properties": {"actions": {"type": "array", "items": {"type": "string"},
                                         "minItems": low, "maxItems": high}}}
    system = (REVISE if count else DEVELOP) + """
Return JSON only. Each action is one sentence of at most 15 words. Keep quotations unless asked to change them.
No commentary, questions to the user or tags. Never infer the past, add backstory or promise a result."""
    prefix = r"^(?:you|your)\b" if count else r"^(?:I|My)\b"
    for _ in range(2):
        text = complete(system, user, schema)
        try:
            data = json.loads(text)
            items = data.get("actions") if isinstance(data, dict) else None
            if isinstance(items, list) and low <= len(items) <= high and all(
                isinstance(s, str) and re.match(prefix, s, re.I) and 2 <= len(s.split()) <= 15
                and not s.strip().endswith("?") for s in items
            ):
                return [sentence(plain(s)) for s in items]
        except ValueError:
            pass
        user += "\nUse short actions only. Follow the example and the requested number of actions."
    raise ValueError("The model did not return short imagined actions. Try again or edit them directly.")


def revise(script: str, directions: str, complete: Complete) -> str:
    lines = script.splitlines()
    indices = spoken_indices(lines, RESPONSE)
    if not 1 <= len(indices) <= 2:
        raise ValueError("Revise one or two imagined actions. Select a Rescripting prompt or edit the script directly.")
    actions = "\n".join(lines[i] for i in indices)
    changes = draft_actions(complete, f"Imagined actions:\n{actions}\nDirections: {directions}", len(indices))
    for i, change in zip(indices, changes):
        prefix = "Imagine " if i == indices[0] else "In this version, "
        lines[i] = prefix + change[0].lower() + change[1:]
    return "\n".join(lines) + "\n"


def marker(recall: int, settle: int) -> str:
    return f"# main - rescripting (recall {recall}s, settle {settle}s)"


def timing(recall: int, settle: int) -> dict[str, int]:
    return {"cue": recall, "present": max(1, round(recall * 2 / 3)),
            "action": (settle + 1) // 2, "settle": settle}


def compose(plan: Plan, parts: list[str], draft: str = "") -> tuple[str, str | None]:
    lines = []
    warning = None
    if "induction" in parts or "main" in parts:
        lines += ["# induction" if "induction" in parts else "# main - orientation", DELIVERY, "[speed 0.94]"]
        if "induction" in parts:
            lines += ["Take a moment to notice a sound around you.", "[pause 3]"]
        lines += ["Feel the floor beneath your feet.", "[pause 3]",
                  "Keep your eyes open if you like. You can stop at any time.",
                  "If you feel uncomfortable, let the image go and look around you.", "[pause 2]"]
    if "main" in parts:
        t = timing(plan.recall, plan.settle)
        lines += ["", marker(plan.recall, plan.settle), DELIVERY, "[speed 0.94]"]
        if plan.event:
            lines.append(sentence(f"If you like, think of {plan.event}"))
        if plan.feeling:
            lead = "Or just let" if plan.event else "If you like, let"
            label = "word" if len(plan.feeling.split()) == 1 else "words"
            lines.append(f"{lead} the {label} \"{plan.feeling.rstrip('.')}\" be enough.")
        lines += [f"[pause {t['cue']}]", PRESENT, "Notice the sounds around you, here in this room.",
                  f"[pause {t['present']}]", "# main - choice", "It's fine if nothing comes to mind.",
                  "You can stay with those sounds, or imagine another way it could go.", "[pause 2]"]
        if plan.need:
            lines += [sentence(f"In your imagination, make room for {plan.need}"), "[pause 2]"]
        try:
            response = checked_response(plan, draft)
        except ValueError:
            warning = "The model changed your wording or format. Studio kept your original words for review."
            lines += ["Imagine the following in your own words.", "[pause 1]"]
            response = [sentence(s) for s in plan.response()]
        lines.append(RESPONSE)
        for i, line in enumerate(response):
            seconds = t["settle"] if i == len(response) - 1 else t["action"]
            lines += [line, f"[pause {seconds}]"]
        lines += [SETTLE, "What do you notice, if anything?", f"[pause {plan.settle}]",
                  "It's okay if you feel just the same.", "[pause 3]"]
    if "awakener" in parts or "main" in parts:
        heading = "# awakener" if "awakener" in parts else "# main"
        lines += ["", heading + RETURN, DELIVERY, "[speed 1.0]", "Let the exercise end here.",
                  "Look around and find one familiar object.", "[pause 3]"]
        if "awakener" in parts:
            lines += ["Move your hands and feet.", "[pause 2]", "Take your time coming back to the rest of your day."]
    return "\n".join(lines).strip() + "\n", warning


def spoken_indices(lines: list[str], heading: str) -> list[int]:
    result = []
    active = False
    for i, raw in enumerate(lines):
        line = raw.strip()
        if line.startswith("#"):
            if active:
                break
            active = line == heading
        elif active and line and not line.startswith("["):
            result.append(i)
    return result


def repair_pauses(lines: list[str], fixes: list[str], warnings: list[str]) -> None:
    """Match only marked blocks. Preserve hand edits and unrelated pauses."""
    match = MARKER.search("\n".join(lines))
    if not match:
        return
    t = timing(*map(int, match.groups()))
    targets = {}
    for heading, key in ((match[0], "cue"), (PRESENT, "present"), (RESPONSE, "settle"), (SETTLE, "settle")):
        indices = spoken_indices(lines, heading)
        if not indices:
            warnings.append(f"Missing Rescripting passage or spoken line under {heading}.")
            continue
        targets[indices[0] if heading == SETTLE else indices[-1]] = t[key]
        if heading == RESPONSE:
            targets.update({i: t["action"] for i in indices[:-1]})
    if not any(spoken_indices(lines, part + RETURN) for part in ("# main", "# awakener")):
        warnings.append("Include a return to the room before finishing Rescripting.")
    for i in sorted(targets, reverse=True):
        tag = f"[pause {targets[i]}]"
        end = i + 1
        while end < len(lines) and lines[end].lower().startswith("[pause "):
            end += 1
        if lines[i + 1:end] != [tag]:
            lines[i + 1:end] = [tag]
            fixes.append(f"Restored Rescripting timing after line {i + 1} to {tag}.")


def playback(script: str, chunks: list[dict]) -> dict[str, float]:
    """Use actual post-stretch speech positions, including any edited line gaps."""
    if not MARKER.search(script):
        return {}
    lines = script.splitlines()
    starts = {c["line_no"] - 1: c["start_s"] for c in chunks}
    result = {}
    for heading, key in ((RESPONSE, "imagine"), ("# main" + RETURN, "return"), ("# awakener" + RETURN, "return")):
        indices = spoken_indices(lines, heading)
        if indices and indices[0] in starts:
            result[key] = starts[indices[0]]
    return result
