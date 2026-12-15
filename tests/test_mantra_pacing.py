"""Unit and integration tests for mantra repetition cues, pause scaling, and linting."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import app as app_mod  # noqa: E402
import generate as gen_mod  # noqa: E402
import lint as lint_mod  # noqa: E402
import script_review  # noqa: E402


BROKEN_STARTER_EXAMPLE = """# mantra cycle one
[style: Low, velvety, dominant voice, slow and unhurried.]
[speed 0.85]

Let the breath slow on its own... nothing to achieve here.
[pause 2]
Calm is a doorway... not something to earn.
[pause 4]
Say it again and let your shoulders drop.
[pause 1.5]
Calm is a doorway... not something to earn.
[pause 4]
[style: Speak softly and slowly, warm, confident and soothing.]

Resistance feels heavy across the shoulders.
[pause 4]
Yielding lets warmth pool in the chest.
[pause 4]
Fingers unclench now... jaw softening... breath deepening without effort.
[pause 5]
[style: Low, velvety, dominant voice, slow and unhurried.]
"""


def _parse_sse_events(raw_text: str) -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []
    cur_event = None
    for line in raw_text.splitlines():
        if line.startswith("event: "):
            cur_event = line[len("event: ") :].strip()
        elif line.startswith("data: ") and cur_event is not None:
            events.append((cur_event, json.loads(line[len("data: ") :])))
            cur_event = None
    return events


class TestMantraLintHelpers(unittest.TestCase):
    def test_repetition_pause_scales_with_words_and_speed(self) -> None:
        self.assertEqual(lint_mod.mantra_repetition_pause("I rest.", 0.9), 2.5)
        self.assertEqual(lint_mod.mantra_repetition_pause("I am calm...", 0.9), 2.5)
        self.assertEqual(lint_mod.mantra_repetition_pause("I choose steady calm.", 0.9), 3.0)
        self.assertEqual(lint_mod.mantra_repetition_pause("I can give this task my attention.", 0.9), 4.0)
        self.assertEqual(lint_mod.mantra_repetition_pause("I can choose one task at a time.", 0.9), 4.5)
        self.assertEqual(
            lint_mod.mantra_repetition_pause(
                "My mind grows softer, simpler, and more open to suggestion.", 0.85
            ),
            5.5,
        )
        self.assertEqual(
            lint_mod.mantra_repetition_pause(
                "My mind grows softer, simpler, and more open to suggestion.", 0.8
            ),
            6.0,
        )
        long_phrase = " ".join(["calm"] * 20)
        self.assertEqual(lint_mod.mantra_repetition_pause(long_phrase, 0.75), 8.0)

        # Slower pace scaling always gives strictly longer windows and allows up to 10s.
        self.assertEqual(lint_mod.mantra_repetition_pause("I rest.", 0.9, pace_scale=1.5), 3.0)
        self.assertEqual(lint_mod.mantra_repetition_pause("I am calm.", 0.9, pace_scale=1.5), 3.5)
        self.assertEqual(lint_mod.mantra_repetition_pause("I settle easily into a quieter mind.", 0.85, pace_scale=1.0), 4.5)
        self.assertEqual(lint_mod.mantra_repetition_pause("I settle easily into a quieter mind.", 0.85, pace_scale=1.5), 6.5)
        self.assertEqual(lint_mod.mantra_repetition_pause("I settle easily into a quieter mind.", 0.85, pace_scale=1.75), 7.5)
        self.assertEqual(
            lint_mod.mantra_repetition_pause("I let go of every thought I do not need.", 0.83, pace_scale=1.5),
            8.5,
        )
        self.assertEqual(
            lint_mod.mantra_repetition_pause("I let go of every thought I do not need.", 0.83, pace_scale=1.75),
            10.0,
        )

    def test_cue_pace_scale_detection(self) -> None:
        self.assertEqual(lint_mod.cue_pace_scale("Repeat after me."), 1.0)
        self.assertEqual(lint_mod.cue_pace_scale("Repeat after me, nice and slow.", is_repeat=False), 1.0)
        self.assertEqual(lint_mod.cue_pace_scale("Now say the words slower.", is_repeat=True), 1.5)
        self.assertEqual(lint_mod.cue_pace_scale("Say it again, slower this time.", is_repeat=True), 1.5)
        self.assertEqual(lint_mod.cue_pace_scale("Now say the words slowly.", is_repeat=True), 1.5)
        self.assertEqual(lint_mod.cue_pace_scale("Again, even slower.", is_repeat=True), 1.75)
        self.assertEqual(lint_mod.cue_pace_scale("Say it word by word.", is_repeat=True), 1.75)
        self.assertEqual(lint_mod.cue_pace_scale("Repeat it again, drawing out each word.", is_repeat=True), 1.75)
        # Progressive slowdown on repeated slower cues steps up, plain repeat resets to 1.0.
        self.assertEqual(lint_mod.cue_pace_scale("Again, slower.", is_repeat=True, prev_pace_scale=1.5), 1.75)
        self.assertEqual(lint_mod.cue_pace_scale("Again, even slower.", is_repeat=True, prev_pace_scale=1.75), 2.0)
        self.assertEqual(lint_mod.cue_pace_scale("Say it again.", is_repeat=True, prev_pace_scale=1.5), 1.0)
        self.assertEqual(lint_mod.cue_pace_scale("Say it again, just as slow.", is_repeat=True, prev_pace_scale=1.5), 1.5)

    def test_cue_and_mantra_classification(self) -> None:
        self.assertEqual(lint_mod.classify_repetition_cue("Repeat after me at your own pace."), "initial")
        self.assertEqual(lint_mod.classify_repetition_cue("As you breathe out, repeat after me."), "initial")
        self.assertEqual(lint_mod.classify_repetition_cue("Now repeat this next phrase after me."), "initial")
        self.assertEqual(lint_mod.classify_repetition_cue("Say this aloud with me."), "initial")
        self.assertEqual(lint_mod.classify_repetition_cue("Tell yourself quietly and firmly."), "initial")
        self.assertEqual(lint_mod.classify_repetition_cue("Repeat these words at your own pace."), "initial_plural")
        self.assertEqual(lint_mod.classify_repetition_cue("Repeat each phrase after me."), "initial_plural")

        self.assertEqual(lint_mod.classify_repetition_cue("Say it again, calm and steady."), "continuation")
        self.assertEqual(lint_mod.classify_repetition_cue("Good. Again."), "continuation")
        self.assertEqual(lint_mod.classify_repetition_cue("Once more, and mean it."), "continuation")
        self.assertEqual(lint_mod.classify_repetition_cue("Repeat it again, slower."), "continuation")
        self.assertEqual(lint_mod.classify_repetition_cue("Now say the words slower."), "continuation")
        self.assertEqual(lint_mod.classify_repetition_cue("Now say the words slower..."), "continuation")
        self.assertEqual(lint_mod.classify_repetition_cue("Say those words slower."), "continuation")
        self.assertEqual(lint_mod.classify_repetition_cue("Say them slower."), "continuation")
        self.assertEqual(lint_mod.classify_repetition_cue("Repeat the words slower."), "continuation")
        self.assertEqual(lint_mod.classify_repetition_cue("Now slower."), "continuation")
        self.assertEqual(lint_mod.classify_repetition_cue("Even slower now."), "continuation")

        # Reflective commentary and framing lines must NOT be misclassified as cues.
        for commentary in (
            "Every time you come back and repeat these words, your willpower softens.",
            "When you repeat these words later today, you stay steady.",
            "Notice how calm you feel as you say it slower.",
            "Let your breath move slower.",
            "Your thoughts grow slower.",
            "Look at you, right back here again.",
            "Good.",
            "Let the breath slow on its own.",
        ):
            self.assertIsNone(lint_mod.classify_repetition_cue(commentary), commentary)

        # First-person mantras (even containing 'repeat', 'say', or 'slower') are mantras, not cues.
        for mantra in (
            "I can choose one task at a time.",
            "My mind grows calm and steady.",
            "Calm comes easily to me.",
            "I repeat peaceful thoughts easily.",
            "I say yes to steady focus.",
            "I speak slower and stay calm.",
        ):
            self.assertIsNone(lint_mod.classify_repetition_cue(mantra), mantra)
            self.assertTrue(lint_mod.is_first_person_mantra(mantra), mantra)

        # Narrator lines & third-person statements are NOT first-person mantras.
        for non_mantra in (
            "Repeat after me.",
            "I want you to repeat after me.",
            "Calm is a doorway, not something to earn.",
            "Resistance feels heavy across the shoulders.",
            "Good.",
        ):
            self.assertFalse(lint_mod.is_first_person_mantra(non_mantra), non_mantra)

    def test_default_mantra_prompt_examples_lint_clean_in_mantra_style(self) -> None:
        for name in ("system_prompt_mantra.txt", "system_prompt_mantra_compact.txt"):
            text = (ROOT / "defaults" / name).read_text(encoding="utf-8")
            _, example = text.split("## Example of correct format", 1)
            fixed, fixes, warnings, errors = lint_mod.lint_script(example.strip(), style="mantra")
            self.assertEqual((fixes, warnings, errors), ([], [], []), f"Failed for defaults/{name}")
            self.assertEqual(fixed.strip(), example.strip())

    def test_broken_starter_section_pauses_fixed_and_issues_warned_idempotently(self) -> None:
        fixed, fixes, warnings, errors = lint_mod.lint_script(BROKEN_STARTER_EXAMPLE, style="mantra")
        self.assertEqual(errors, [])
        self.assertTrue(any("shortened pre-mantra cue pause 1.5 -> 1" in f for f in fixes), fixes)
        self.assertTrue(any("shortened non-mantra pause 4 -> 2" in f for f in fixes), fixes)
        self.assertTrue(any("shortened non-mantra pause 5 -> 2" in f for f in fixes), fixes)
        self.assertTrue(any("normalized mantra repetition pause 4 -> 5 (8 words at speed 0.85)" in f for f in fixes), fixes)
        self.assertTrue(any("not in first person" in w for w in warnings), warnings)
        self.assertTrue(any("continuation cue used before" in w for w in warnings), warnings)
        self.assertTrue(any("contains no first-person" in w for w in warnings), warnings)

        # No 4s or 5s pauses remain on passive narration lines.
        self.assertIn("Resistance feels heavy across the shoulders.\n[pause 2]\n", fixed)
        self.assertIn("Yielding lets warmth pool in the chest.\n[pause 2]\n", fixed)
        self.assertIn("Fingers unclench now... jaw softening... breath deepening without effort.\n[pause 2]\n", fixed)
        self.assertIn("Say it again and let your shoulders drop.\n[pause 1]\n", fixed)

        # Second pass is completely idempotent (no new fixes).
        fixed2, fixes2, warnings2, errors2 = lint_mod.lint_script(fixed, style="mantra")
        self.assertEqual(fixed2, fixed)
        self.assertEqual(fixes2, [])
        self.assertEqual(warnings2, warnings)
        self.assertEqual(errors2, [])

    def test_missing_cue_and_missing_pause_and_continuation_on_new_mantra(self) -> None:
        script = (
            "# main\n"
            "[style: Calm, steady voice.]\n"
            "[speed 0.9]\n"
            "Let your breath settle easily.\n"
            "I choose one task at a time.\n"
            "Say it again, slower.\n"
            "I give this task my attention.\n"
            "[pause 4]\n"
        )
        fixed, fixes, warnings, errors = lint_mod.lint_script(script, style="mantra")
        self.assertEqual(errors, [])
        # Missing repetition pause inserted for 7-word mantra at 0.9 -> [pause 4]
        self.assertIn("I choose one task at a time.\n[pause 4]\n", fixed)
        self.assertTrue(any("inserted mantra repetition pause [pause 4]" in f for f in fixes), fixes)
        # Missing cue warning on first mantra + continuation-before-new warning on second mantra
        self.assertTrue(any("without a preceding repetition cue" in w for w in warnings), warnings)
        self.assertTrue(any("preceded only by a continuation cue" in w for w in warnings), warnings)
        # Second mantra (6 words at 0.9 -> 3.5 baseline, scaled 1.5x by "Say it again, slower." -> 5.5)
        self.assertIn("I give this task my attention.\n[pause 5.5]\n", fixed)

    def test_plural_cue_allows_chained_mantras_and_resets_after_narrator_line(self) -> None:
        script = (
            "# main\n"
            "[style: Clear, even voice.]\n"
            "[speed 0.9]\n"
            "Repeat these words after me.\n"
            "I choose one task at a time.\n"
            "[pause 4]\n"
            "I give this task my attention.\n"
            "[pause 3.5]\n"
            "Good.\n"
            "My focus stays calm and steady.\n"
            "[pause 3.5]\n"
        )
        _, fixes, warnings, errors = lint_mod.lint_script(script, style="mantra")
        self.assertEqual((fixes, errors), ([], []))
        # First two mantras under plural cue are clean; third mantra after narrator "Good." warns.
        self.assertEqual(len(warnings), 1)
        self.assertIn("without a preceding repetition cue", warnings[0])

    def test_standalone_continuation_cue_scales_to_active_mantra_and_preserves_praise(self) -> None:
        script = (
            "# main\n"
            "[style: Low, velvety, dominant voice, slow and unhurried.]\n"
            "[speed 0.85]\n"
            "Repeat after me, out loud or quietly in your head.\n"
            "My mind grows quiet when I stop fighting it.\n"
            "[pause 3.5]\n"
            "Good. That is it. Say it again.\n"
            "[pause 3.5]\n"
            "Notice how much easier the words are the second time.\n"
            "[pause 1]\n"
            "Now repeat this next phrase after me.\n"
            "[speed 0.83]\n"
            "I let go of every thought I do not need.\n"
            "[pause 4.5]\n"
            "Again, slower, and mean it.\n"
            "[pause 4.5]\n"
            "Yes... softer already.\n"
            "Say it again.\n"
            "[pause 4.5]\n"
        )
        fixed, fixes, warnings, errors = lint_mod.lint_script(script, style="mantra")
        self.assertEqual((warnings, errors), ([], []))
        # Both the spoken mantra AND standalone "Say it again." get 5s (9 words @ 0.85)
        self.assertIn("My mind grows quiet when I stop fighting it.\n[pause 5]\n", fixed)
        self.assertIn("Good. That is it. Say it again.\n[pause 5]\n", fixed)
        # Narrator praise keeps its short [pause 1] and is NOT treated as a mantra
        self.assertIn("Notice how much easier the words are the second time.\n[pause 1]\n", fixed)
        # Second mantra (10 words @ 0.83 -> 6s), slower standalone repeat gets 8.5s (1.5x), plain repeat gets 6s
        self.assertIn("I let go of every thought I do not need.\n[pause 6]\n", fixed)
        self.assertIn("Again, slower, and mean it.\n[pause 8.5]\n", fixed)
        self.assertIn("Yes... softer already.\nSay it again.\n[pause 6]\n", fixed)
        self.assertEqual(len(fixes), 5)
        self.assertTrue(any("slower 1.5x" in f for f in fixes), fixes)
        # Idempotent on second pass
        self.assertEqual(lint_mod.lint_script(fixed, style="mantra"), (fixed, [], [], []))

    def test_slower_repeat_cues_extend_pauses_both_standalone_and_respokens(self) -> None:
        script = (
            "# main\n"
            "[style: Low, velvety voice.]\n"
            "[speed 0.85]\n"
            "Repeat after me.\n"
            "I settle easily into a quieter mind.\n"
            "[pause 4.5]\n"
            "Now say the words slower.\n"
            "[pause 4.5]\n"
            "Good. Even slower now.\n"
            "[pause 4.5]\n"
            "Now say it again, slower this time.\n"
            "[pause 1]\n"
            "[style: Warm whisper.]\n"
            "I settle easily into a quieter mind.\n"
            "[pause 4.5]\n"
            "Now say the words slowly.\n"
            "[pause 4.5]\n"
            "Good. Notice how quiet your mind feels.\n"
        )
        fixed, fixes, warnings, errors = lint_mod.lint_script(script, style="mantra")
        self.assertEqual((warnings, errors), ([], []))
        # Baseline 7 words @ 0.85 -> 4.5s
        self.assertIn("I settle easily into a quieter mind.\n[pause 4.5]\n", fixed)
        # Standalone "Now say the words slower." -> 1.5x = 6.5s (NOT clamped to [pause 1]!)
        self.assertIn("Now say the words slower.\n[pause 6.5]\n", fixed)
        # Standalone "Good. Even slower now." -> 1.75x = 7.5s
        self.assertIn("Good. Even slower now.\n[pause 7.5]\n", fixed)
        # Pre-mantra "Now say it again, slower this time." keeps [pause 1], and the re-spoken
        # mantra after [style: ...] steps up to 2.0x (8.5s) because prev_pace_scale was 1.75
        self.assertIn("Now say it again, slower this time.\n[pause 1]\n[style: Warm whisper.]\nI settle easily into a quieter mind.\n[pause 8.5]\n", fixed)
        # Anaphoric standalone "Now say the words slowly." -> 1.5x = 6.5s
        self.assertIn("Now say the words slowly.\n[pause 6.5]\n", fixed)
        # Idempotent on second pass
        self.assertEqual(lint_mod.lint_script(fixed, style="mantra"), (fixed, [], [], []))

    def test_mantra_max_ten_words_warning(self) -> None:
        script = (
            "# main\n"
            "[style: Clear, even voice.]\n"
            "[speed 0.85]\n"
            "Take an easy breath and let your attention settle comfortably before we begin.\n"
            "Repeat after me.\n"
            "My mind grows softer, simpler, and more open to suggestion.\n"
            "[pause 5.5]\n"
            "Now repeat this next phrase after me.\n"
            "I release every heavy thought that I have carried for far too long.\n"
            "[pause 7]\n"
            "Now say the words slower.\n"
            "[pause 10]\n"
        )
        fixed, fixes, warnings, errors = lint_mod.lint_script(script, style="mantra")
        self.assertEqual(errors, [])
        # 13-word narrator line does NOT warn; 10-word mantra does NOT warn;
        # 13-word mantra warns once (NOT duplicated on standalone "Now say the words slower.").
        self.assertEqual(len(warnings), 1, warnings)
        self.assertIn("13 words (max 10", warnings[0])
        self.assertIn("I release every heavy thought", warnings[0])
        # Classic style does not emit mantra word-limit warnings.
        _, _, classic_warnings, classic_errors = lint_mod.lint_script(script, style="classic")
        self.assertEqual((classic_warnings, classic_errors), ([], []))

    def test_tags_between_cue_and_mantra_preserve_cue_and_speed(self) -> None:
        script = (
            "# main\n"
            "[style: Warm, calm voice.]\n"
            "[speed 0.95]\n"
            "Repeat after me, nice and slow.\n"
            "[pause 1]\n"
            "[style: Firm, measured voice.]\n"
            "[speed 0.85]\n"
            "My mind grows softer, simpler, and more open to suggestion.\n"
            "[pause 5.5]\n"
        )
        fixed, fixes, warnings, errors = lint_mod.lint_script(script, style="mantra")
        self.assertEqual((fixes, warnings, errors), ([], [], []))
        self.assertEqual(fixed, script)

    def test_induction_only_and_classic_and_non_english_safety(self) -> None:
        induction_only = (
            "# induction\n"
            "[style: Calm voice.]\n"
            "[speed 0.9]\n"
            "Take a slow, easy breath.\n"
            "[pause 4]\n"
        )
        fixed, fixes, warnings, errors = lint_mod.lint_script(induction_only, style="mantra")
        self.assertEqual((warnings, errors), ([], []))
        self.assertIn("[pause 2]\n", fixed)
        self.assertEqual(len(fixes), 1)

        # Classic style (and default None) must NOT clamp narrator pauses.
        for style in (None, "classic", "identity"):
            fixed_c, fixes_c, warnings_c, errors_c = lint_mod.lint_script(induction_only, style=style)
            self.assertEqual(fixed_c, induction_only)
            self.assertEqual((fixes_c, warnings_c, errors_c), ([], [], []))

        # Non-English mantra script is left untouched rather than falsely clamped.
        german = (
            "# main\n"
            "[style: Ruhig und klar.]\n"
            "[speed 0.9]\n"
            "Sprich mir langsam nach.\n"
            "Ich bleibe ruhig und gelassen.\n"
            "[pause 4]\n"
        )
        fixed_de, fixes_de, warnings_de, errors_de = lint_mod.lint_script(german, style="mantra")
        self.assertEqual(fixed_de, german)
        self.assertEqual((fixes_de, warnings_de, errors_de), ([], [], []))

    def test_cli_style_flag(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "sample.txt"
            path.write_text(
                "# main\n[style: Calm.]\n[speed 0.9]\nRepeat after me.\n[pause 2]\nI am calm.\n[pause 4]\n",
                encoding="utf-8",
            )
            proc = subprocess.run(
                [sys.executable, str(ROOT / "lint.py"), str(path), "--style", "mantra"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            updated = path.read_text(encoding="utf-8")
            self.assertIn("Repeat after me.\n[pause 1]\n", updated)
            self.assertIn("I am calm.\n[pause 2.5]\n", updated)


class TestMantraGenerationAndReview(unittest.TestCase):
    def test_mantra_directives_and_fallback_brief_require_cues_and_scaled_pauses(self) -> None:
        main_only = gen_mod.parts_directive(["main"], "mantra")
        self.assertIn("explicit repetition cue before the first mantra", main_only)
        self.assertIn("first-person", main_only)
        self.assertIn("at most 10 words", main_only)
        self.assertIn("2.5–8s", main_only)
        self.assertIn("repeat slower", main_only)

        fb = gen_mod.build_fallback_long_brief("Stay calm before speaking.", style="mantra", parts=["main"])
        for sec in fb.sections:
            self.assertNotIn("[pause 4]", sec.instructions)
            self.assertIn("cue", sec.instructions.lower())
            self.assertIn("max 10 words", sec.instructions.lower())

        sec_prompt = gen_mod.build_section_user_prompt(
            brief=fb,
            section=fb.sections[0],
            section_index=0,
            total_sections=len(fb.sections),
            prior_sections=[],
            parts=["main"],
            style="mantra",
        )
        self.assertIn("self-contained for the listener", sec_prompt)
        self.assertIn("at most 10 words", sec_prompt)
        self.assertIn("no [pause 3]+ on narrator lines", sec_prompt)

        _, review_user = script_review.prompts("# main\nI am calm.\n[pause 2.5]\n", "mantra", ["main"], None)
        self.assertIn("Mantra checks:", review_user)
        self.assertIn("explicit repetition cue", review_user)
        self.assertIn("10 words", review_user)

    def test_ui_includes_mantra_pause_guide(self) -> None:
        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        self.assertIn("Mantra pacing:", html)
        self.assertIn("at most 10 words", html)
        self.assertIn("1 s + 0.4 s/word ÷ speed", html)
        self.assertIn("1.5×", html)
        self.assertIn("Line gap (0.6 s)", html)
        self.assertIn("Paragraph gap (1.2 s)", html)


class TestMantraAPI(unittest.TestCase):
    def setUp(self) -> None:
        self.mgr = app_mod.PipelineManager(llm_port=18080)
        self.profile_path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "profile.json"
        self.mgr.preferences = app_mod.prefs.PreferenceStore(self.profile_path)
        self.fastapi_app = app_mod.create_app(self.mgr)
        self.client = TestClient(self.fastapi_app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000))

    def test_api_lint_respects_style(self) -> None:
        script = (
            "# main\n"
            "[style: Calm voice.]\n"
            "[speed 0.9]\n"
            "Repeat after me.\n"
            "[pause 2]\n"
            "I am calm.\n"
            "[pause 4]\n"
            "Now say the words slower.\n"
            "[pause 2.5]\n"
        )
        mantra_res = self.client.post("/api/lint", json={"script": script, "style": "mantra"}).json()
        self.assertIn("Repeat after me.\n[pause 1]\n", mantra_res["fixed_script"])
        self.assertIn("I am calm.\n[pause 2.5]\n", mantra_res["fixed_script"])
        self.assertIn("Now say the words slower.\n[pause 3.5]\n", mantra_res["fixed_script"])
        self.assertEqual(mantra_res["warnings"], [])

        long_script = (
            "# main\n"
            "[style: Calm voice.]\n"
            "[speed 0.85]\n"
            "Repeat after me.\n"
            "I release every heavy thought that I have carried for far too long.\n"
            "[pause 7]\n"
        )
        long_res = self.client.post("/api/lint", json={"script": long_script, "style": "mantra"}).json()
        self.assertTrue(any("13 words (max 10" in w for w in long_res["warnings"]), long_res["warnings"])

        classic_res = self.client.post("/api/lint", json={"script": script, "style": "classic"}).json()
        self.assertEqual(classic_res["fixed_script"], script)
        self.assertEqual(classic_res["fixes"], [])

    def test_generate_mantra_applies_style_aware_auto_lint(self) -> None:
        draft = (
            "# main\n"
            "[style: Clear, steady voice.]\n"
            "[speed 0.85]\n"
            "Repeat after me.\n"
            "[pause 2]\n"
            "My mind grows softer, simpler, and more open to suggestion.\n"
            "[pause 4]\n"
            "Let your shoulders drop.\n"
            "[pause 5]\n"
        )

        def fake_stream(base_url, system_prompt, user_prompt, max_tokens, cancel_event, on_token, enable_thinking=False, temperature=None):
            on_token(draft)
            return draft, 1, 0.1

        with mock.patch.object(self.mgr, "ensure_llama_running", return_value=None), \
             mock.patch.object(self.mgr, "get_vram", return_value=None), \
             mock.patch.object(app_mod, "stream_chat_completion", side_effect=fake_stream):
            start = self.client.post(
                "/api/generate",
                json={
                    "prompt": "Help me stay calm and open.",
                    "system_prompt": "MANTRA SYSTEM PROMPT",
                    "style": "mantra",
                    "parts": ["main"],
                    "mode": "freeform",
                    "auto_lint": True,
                },
            )
            self.assertEqual(start.status_code, 200, start.text)
            events = _parse_sse_events(self.client.get(f"/api/jobs/{start.json()['job_id']}/events").text)

        result = [d for t, d in events if t == "done"][0]["result"]
        self.assertIn("Repeat after me.\n[pause 1]\n", result["script"])
        self.assertIn("My mind grows softer, simpler, and more open to suggestion.\n[pause 5.5]\n", result["script"])
        self.assertIn("Let your shoulders drop.\n[pause 2]\n", result["script"])
        self.assertTrue(result["lint"]["applied"])
        self.assertGreaterEqual(len(result["lint"]["fixes"]), 3)


if __name__ == "__main__":
    unittest.main(verbosity=2)
