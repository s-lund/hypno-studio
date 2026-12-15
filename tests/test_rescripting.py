"""Synthetic inputs only. No weights, TTS or profile files required."""
import json
import tempfile
import unittest
from itertools import combinations
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

import app
import generate
import lint
import render
import rescripting as rs


EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "meeting_pause.md"
BRIEF = EXAMPLE.read_text(encoding="utf-8")
DRAFT = 'Imagine you take a breath and glance at your notes.\nIn this version, you say, "Let me start that sentence again."'


class Rescripting(unittest.TestCase):
    def test_all_part_combinations_and_no_additional_content(self):
        plan = rs.parse(BRIEF)
        for size in (1, 2, 3):
            for parts in combinations(generate.SESSION_PARTS, size):
                with self.subTest(parts=parts):
                    script, warning = rs.compose(plan, list(parts), DRAFT)
                    self.assertIsNone(warning)
                    generate.check_script_parts(script, list(parts))
                    self.assertEqual(lint.lint_script(script, "rescripting"), (script, [], [], []))
                    self.assertEqual(script.count(plan.event), int("main" in parts))
                    self.assertEqual(rs.RESPONSE in script, "main" in parts)
                    if "main" in parts:
                        self.assertLess(script.index("stop at any time"), script.index(plan.event))
                        self.assertLess(script.index(rs.PRESENT), script.index(rs.RESPONSE))
                        self.assertLess(script.index(rs.SETTLE), script.index(rs.RETURN))

    def test_single_cues_and_bad_fields(self):
        for cue in ("Feeling: urgency", "Event: that particular moment"):
            plan = rs.parse(cue + "\nFirst: I take a pause.")
            script, warning = rs.compose(plan, ["main"], "Imagine you take a pause.")
            self.assertIsNone(warning)
            self.assertIn(cue.split(": ")[1], script)
            self.assertNotIn("meeting", script)
            self.assertIn("Imagine you take a pause.\n[pause 8]", script)
            self.assertEqual(lint.lint_script(script), (script, [], [], []))
        for invalid in ("First: I wait.", "Feeling: urgency", "Free form", BRIEF + "\nThen: extra",
                        BRIEF.replace("6", "11"), BRIEF.replace("8", "0"), BRIEF.replace("notes", "[speed 1]")):
            with self.assertRaises(ValueError):
                rs.parse(invalid)

    def test_drift_falls_back_to_listener_words(self):
        plan = rs.parse(BRIEF)
        for bad in (DRAFT.replace("glance", "stare"), DRAFT.replace("Let me", "Let you"),
                    "[pause 7]\n" + DRAFT, "You remember this clearly.", DRAFT.replace("Imagine ", "")):
            script, warning = rs.compose(plan, ["main"], bad)
            self.assertTrue(warning)
            self.assertIn(plan.first, script)
            self.assertIn(plan.then, script)
            self.assertNotIn("[pause 7]", script)
            self.assertNotIn("remember this clearly", script)

    def test_bad_draft_retries_once_and_does_not_invent_a_response(self):
        long_reply = json.dumps({"actions": ["I " + "wait " * 22 + "here."]})
        model = Mock(side_effect=[long_reply, '{"actions":["I check my notes."]}'])
        self.assertEqual(rs.draft_actions(model, "A moment to think"), ["I check my notes."])
        self.assertEqual(model.call_count, 2)
        with self.assertRaises(ValueError):
            rs.draft_actions(Mock(return_value='{"actions":["I wait. [pause 5]"]}'), "A moment to think")

    def test_generic_length_planner_cannot_expand_a_cue(self):
        with self.assertRaises(ValueError):
            generate.build_long_outline_prompts(BRIEF, "rescripting", length_key="extended")
        with self.assertRaises(ValueError):
            generate.build_freeform_user_prompt(BRIEF, "rescripting")

    def test_timing_repair_and_playback_use_real_line_numbers(self):
        script, _ = rs.compose(rs.parse(BRIEF), ["main"], DRAFT)
        broken = script.replace("[pause 6]\n", "").replace("[pause 8]", "[pause 1]\n[pause 2]")
        fixed, fixes, warnings, errors = lint.lint_script(broken, "rescripting")
        self.assertEqual(fixed, script)
        self.assertEqual(len(fixes), 3)
        self.assertFalse(warnings or errors)
        self.assertEqual(lint.lint_script(fixed, "rescripting"), (script, [], [], []))
        self.assertEqual(lint.lint_script(broken, "classic")[0], broken)
        clips = [e for e in render.parse_lines(script.splitlines(), "serena") if isinstance(e, render.SayEvent)]
        chunks = [dict(line_no=e.line_no, start_s=i * 4.25 + .2) for i, e in enumerate(clips)]
        positions = rs.playback(script, chunks)
        for key, prefix in (("imagine", "Imagine you"), ("return", "Let the exercise")):
            i = next(i for i, e in enumerate(clips) if e.text.startswith(prefix))
            self.assertEqual(positions[key], chunks[i]["start_s"])
        self.assertEqual(rs.playback(script, []), {})
        self.assertEqual(rs.playback("# main\nHello.", chunks), {})

    def test_cli_style_header_uses_only_chosen_actions(self):
        self.assertEqual(generate.parse_brief_style(EXAMPLE), "rescripting")
        with tempfile.TemporaryDirectory() as root, patch.object(generate, "wait_for_server"), \
             patch.object(generate, "stream_section", return_value=(DRAFT, 1, .1)) as model:
            target = Path(root) / "script.txt"
            generate.generate_script(EXAMPLE, target, length="extended", parts=["main"], use_compact_prompt=True)
            self.assertEqual(model.call_args.args[2], rs.parse(BRIEF).model_input())
            expected, _ = rs.compose(rs.parse(BRIEF), ["main"], DRAFT)
            self.assertEqual(target.read_text(encoding="utf-8"), expected)


class StudioRescripting(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.mgr = app.PipelineManager()
        self.mgr.preferences = app.prefs.PreferenceStore(self.root / "profile.json")
        self.enterContext(patch.object(app, "SETTINGS_PATH", self.root / "settings.json"))
        self.enterContext(patch.object(app, "SAVED_PROMPTS_DIR", self.root / "library"))
        self.client = TestClient(app.create_app(self.mgr), base_url="http://127.0.0.1")
        self.load = self.enterContext(patch.object(self.mgr, "ensure_llama_running"))
        self.enterContext(patch.object(self.mgr, "get_vram", return_value=None))
        self.model = self.enterContext(patch.object(app, "stream_chat_completion"))

    def job(self, url, answer, **fields):
        self.model.reset_mock()
        self.model.return_value = (answer, 1, .1)
        start = self.client.post(url, json=dict(style="rescripting", system_prompt="Copy-edit.", **fields))
        self.assertEqual(start.status_code, 200, start.text)
        events = self.client.get("/api/jobs/" + start.json()["job_id"] + "/events").text
        last = json.loads(events.strip().split("data: ")[-1])
        self.assertIn("result", last, last)
        return last["result"]

    def test_generation_saved_prompt_and_retime(self):
        response = self.client.post("/api/prompts/save", json=dict(style="rescripting", prompt=BRIEF, name="Test"))
        saved = self.client.get("/api/prompts/" + response.json()["filename"]).json()
        self.assertEqual(saved["style"], "rescripting")
        self.assertEqual(rs.parse(saved["prompt"]), rs.parse(BRIEF))
        result = self.job("/api/generate", DRAFT, prompt=saved["prompt"], length="extended", mode="brief")
        self.model.assert_called_once()
        self.assertEqual(self.model.call_args.kwargs["user_prompt"], rs.parse(BRIEF).model_input())
        self.assertEqual(result["mode_used"], "rescripting")
        script = result["script"].replace(rs.marker(6, 8), rs.marker(3, 4))
        script = script.replace("Keep your eyes open", "Custom line 22. Keep your eyes open")
        changed = self.client.post("/api/rescripting/retime", json={"script": script}).json()
        self.assertEqual(len(changed["fixes"]), 5)
        self.assertIn("Custom line 22.", changed["script"])
        self.assertIn("notes.\n[pause 2]", changed["script"])
        self.assertIn('again."\n[pause 4]', changed["script"])
        self.assertEqual(self.client.post("/api/rescripting/retime", json={"script": "Hello."}).status_code, 400)

    def test_develop_revise_and_review_do_not_send_original_cue(self):
        source = "Feeling: apprehension\nNeed: a moment\nRecall pause: 7"
        dev = self.job("/api/prompts/develop", '{"actions":["I wait.","I smile."]}', prompt=source)
        self.assertNotIn("apprehension", self.model.call_args.kwargs["user_prompt"])
        self.assertEqual(rs.parse(dev["prompt"]).recall, 7)
        result = self.job("/api/generate", "Imagine you wait.\nIn this version, you smile.", prompt=dev["prompt"])
        self.assertIn("apprehension", result["script"])
        revised = self.job("/api/scripts/revise", '{"actions":["you pause.","you smile."]}',
                           script=result["script"], directions="Use pause instead of wait.")
        self.assertNotIn("apprehension", self.model.call_args.kwargs["user_prompt"])
        self.assertEqual(revised["script"], result["script"].replace("you wait.", "you pause."))
        review = self.job("/api/scripts/review", '{"suggestions":[]}', script=revised["script"])
        self.assertEqual(review["suggestions"], [])
        self.assertNotIn("apprehension", self.model.call_args.kwargs["user_prompt"])

    def test_no_model_for_fixed_parts_or_invalid_inputs_and_visible_fallback(self):
        for text in ("Feeling: urgency", "First: I sit down."):
            res = self.client.post("/api/generate", json=dict(style="rescripting", prompt=text, system_prompt="Edit"))
            self.assertEqual(res.status_code, 400)
        result = self.job("/api/generate", "", prompt=BRIEF, parts=["awakener"])
        self.assertNotIn("embarrassment", result["script"])
        self.load.assert_not_called()
        self.model.assert_not_called()
        result = self.job("/api/generate", "Inaccurate details.", prompt=BRIEF, auto_lint=False)
        self.assertTrue(result["lint"]["warnings"])
        self.assertNotIn("Inaccurate", result["script"])
