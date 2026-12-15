"""Unit tests for writing_preferences strength validation, migration, and prompt weighting."""

import json
import tempfile
import unittest
import uuid
from pathlib import Path

from pydantic import ValidationError

import writing_preferences as prefs


class WritingPreferencesStrengthTests(unittest.TestCase):
    def make_rule(self, kind: str, text: str, **kwargs) -> prefs.Rule:
        return prefs.Rule(id=uuid.uuid4(), kind=kind, text=text, **kwargs)

    def test_strength_defaults_validation_and_legacy_migration(self):
        avoid = self.make_rule("avoid", "Ticking clocks")
        self.assertIsNone(avoid.strength)

        prefer = self.make_rule("prefer", "Quiet rain")
        self.assertEqual(prefer.strength, 5)

        include = self.make_rule("include", "Warm twilight")
        self.assertEqual(include.strength, 7)

        for value in (0, 1, 5, 9, 10):
            self.assertEqual(self.make_rule("prefer", f"P{value}", strength=value).strength, value)
            self.assertEqual(self.make_rule("include", f"I{value}", strength=value).strength, value)

        with self.assertRaises(ValidationError):
            self.make_rule("avoid", "Bells", strength=5)
        with self.assertRaises(ValidationError):
            self.make_rule("prefer", "Too low", strength=-1)
        with self.assertRaises(ValidationError):
            self.make_rule("include", "Too high", strength=11)

        # Legacy profile JSON without strength keys loads cleanly with defaults.
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "writing_preferences.json"
            legacy = {
                "version": 1,
                "revision": 2,
                "rules": [
                    {"id": str(uuid.uuid4()), "kind": "avoid", "text": "Alarms", "match": "exact", "enabled": True},
                    {"id": str(uuid.uuid4()), "kind": "prefer", "text": "Soft pacing", "match": "concept", "enabled": True},
                    {"id": str(uuid.uuid4()), "kind": "include", "text": "Ocean tide", "match": "concept", "enabled": True},
                ],
            }
            path.write_text(json.dumps(legacy), encoding="utf-8")
            profile = prefs.PreferenceStore(path).read()
            self.assertIsNone(profile.rules[0].strength)
            self.assertEqual(profile.rules[1].strength, 5)
            self.assertEqual(profile.rules[2].strength, 7)

    def test_personalize_omits_neutral_zero_and_tiers_ten_vs_graded(self):
        base = "Base system prompt."
        neutral_only = [
            self.make_rule("prefer", "Ignored prefer", strength=0),
            self.make_rule("include", "Ignored include", strength=0),
        ]
        self.assertEqual(prefs.personalize(base, neutral_only), base)

        rules = [
            self.make_rule("avoid", "Abrupt wakeups"),
            self.make_rule("avoid", "alarm bell", match="exact"),
            self.make_rule("include", "Ignored zero include", strength=0),
            self.make_rule("include", "Subtle breeze", strength=2),
            self.make_rule("include", "Strong warmth", strength=8),
            self.make_rule("include", "Core evening rain", strength=10),
            self.make_rule("prefer", "Ignored zero prefer", strength=0),
            self.make_rule("prefer", "Light imagery", strength=3),
            self.make_rule("prefer", "Heavy cadence", strength=9),
            self.make_rule("prefer", "Core stillness", strength=10),
        ]
        out = prefs.personalize(base, rules)

        self.assertNotIn("Ignored zero include", out)
        self.assertNotIn("Ignored zero prefer", out)
        self.assertIn("Never suggest these ideas, even paraphrased:\n- Abrupt wakeups", out)
        self.assertIn("Never use these exact words or phrases:\n- alarm bell", out)
        self.assertIn("Include with equal priority to the original prompt (10/10):\n- Core evening rain", out)
        self.assertIn("Favor with equal priority to the original prompt (10/10):\n- Core stillness", out)
        # Graded rules are sorted descending by strength and clearly below original prompt.
        self.assertIn(
            "Include when relevant (influence 1–9/10, always below the original prompt):\n"
            "- [8/10] Strong warmth\n"
            "- [2/10] Subtle breeze",
            out,
        )
        self.assertIn(
            "Favor where appropriate (influence 1–9/10, always below the original prompt):\n"
            "- [9/10] Heavy cadence\n"
            "- [3/10] Light imagery",
            out,
        )
        self.assertLess(out.index("Core evening rain"), out.index("Strong warmth"))
        self.assertLess(out.index("Core stillness"), out.index("Heavy cadence"))


if __name__ == "__main__":
    unittest.main()
