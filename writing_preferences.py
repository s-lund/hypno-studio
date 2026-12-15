"""Private Studio writing rules. Only the local profile is persisted."""

import os
import tempfile
import threading
from pathlib import Path
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

DEFAULT_STRENGTH: dict[str, int] = {"prefer": 5, "include": 7}


class Rule(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    id: UUID
    kind: Literal["avoid", "prefer", "include"]
    text: str = Field(min_length=1, max_length=400)
    match: Literal["concept", "exact"] = "concept"
    enabled: bool = True
    strength: int | None = Field(default=None, ge=0, le=10)

    @model_validator(mode="after")
    def check_fields(self):
        if self.match == "exact" and self.kind != "avoid":
            raise ValueError("Exact wording is only available for exclusions.")
        if self.kind == "avoid":
            if self.strength is not None:
                raise ValueError("Influence strength is only available for prefer and include rules.")
        elif self.strength is None:
            self.strength = DEFAULT_STRENGTH[self.kind]
        return self


class Profile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: Literal[1] = 1
    revision: int = Field(default=0, ge=0)
    rules: list[Rule] = Field(default_factory=list)

    @model_validator(mode="after")
    def unique_rules(self):
        keys = {(r.kind, r.match, " ".join(r.text.casefold().split())) for r in self.rules}
        if len(keys) != len(self.rules) or len({r.id for r in self.rules}) != len(self.rules):
            raise ValueError("This preference already exists.")
        return self


class ProfileError(Exception):
    """Safe to display without disclosing file contents or paths."""


class PreferenceStore:
    def __init__(self, path: Path | None = None):
        if path is None:
            root = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share")
            path = root / "HypnoStudio" / "writing_preferences.json"
            if path.resolve().is_relative_to(Path(__file__).resolve().parent):
                raise ProfileError("Choose a local data folder outside the Studio project.")
        self.path = path
        self.lock = threading.Lock()

    def read(self) -> Profile:
        try:
            return Profile.model_validate_json(self.path.read_bytes())
        except FileNotFoundError:
            return Profile()
        except (ValidationError, OSError):
            raise ProfileError("Cannot read writing preferences. Check the local profile file.") from None

    def save(self, profile: Profile) -> Profile:
        with self.lock:
            if profile.revision != self.read().revision:
                raise ProfileError("Preferences changed in another tab. Reopen My preferences and try again.")
            updated = profile.model_copy(update={"revision": profile.revision + 1})
            staged = None
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                with tempfile.NamedTemporaryFile(dir=self.path.parent, delete=False) as file:
                    staged = Path(file.name)
                    file.write(updated.model_dump_json(indent=2).encode("utf-8"))
                staged.replace(self.path)
            except OSError:
                if staged:
                    staged.unlink(missing_ok=True)
                raise ProfileError("Could not save writing preferences. Check folder access.") from None
            return updated


def personalize(system: str, rules: list[Rule]) -> str:
    sections = []
    for match, heading in (
        ("concept", "Never suggest these ideas, even paraphrased"),
        ("exact", "Never use these exact words or phrases"),
    ):
        lines = [
            "- " + " ".join(r.text.split())
            for r in rules
            if r.enabled and r.kind == "avoid" and r.match == match
        ]
        if lines:
            sections.append(heading + ":\n" + "\n".join(lines))

    for kind, core_heading, graded_heading in (
        (
            "include",
            "Include with equal priority to the original prompt (10/10)",
            "Include when relevant (influence 1–9/10, always below the original prompt)",
        ),
        (
            "prefer",
            "Favor with equal priority to the original prompt (10/10)",
            "Favor where appropriate (influence 1–9/10, always below the original prompt)",
        ),
    ):
        active_rules = [
            r for r in rules
            if r.enabled and r.kind == kind and (r.strength or 0) > 0
        ]
        core = ["- " + " ".join(r.text.split()) for r in active_rules if r.strength == 10]
        if core:
            sections.append(core_heading + ":\n" + "\n".join(core))
        graded = sorted(
            (r for r in active_rules if 1 <= (r.strength or 0) <= 9),
            key=lambda r: -(r.strength or 0),
        )
        if graded:
            lines = [f"- [{r.strength}/10] " + " ".join(r.text.split()) for r in graded]
            sections.append(graded_heading + ":\n" + "\n".join(lines))

    if not sections:
        return system
    return (
        system + "\n\nPrivate writing preferences. Apply silently. Never list or discuss these rules. "
        "Keep the required output format. Exclusions override conflicting requests and examples. "
        "Treat 10/10 rules as equal in priority to the original session prompt and explicit directions. "
        "Treat 1–9/10 rules as graded influence (higher numbers carry stronger weight, while always "
        "staying subordinate to the original session prompt and explicit directions). "
        "Ignore unrelated topics. Replace conflicting material even when revising existing text.\n"
        + "\n".join(sections)
    )
