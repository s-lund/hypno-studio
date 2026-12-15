"""Unit and API integration tests for app.py (Hypno Studio)."""

from __future__ import annotations

import io
import json
import subprocess
import sys
import tempfile
import threading
import unittest
import uuid
from itertools import combinations
from pathlib import Path
from unittest import mock

import requests
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import app as app_mod  # noqa: E402
import generate as gen_mod  # noqa: E402
import lint as lint_mod  # noqa: E402


def parse_sse_events(raw_text: str) -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []
    cur_event = None
    for line in raw_text.splitlines():
        if line.startswith("event: "):
            cur_event = line[len("event: ") :].strip()
        elif line.startswith("data: ") and cur_event is not None:
            events.append((cur_event, json.loads(line[len("data: ") :])))
            cur_event = None
    return events


class TestHelpers(unittest.TestCase):
    def test_all_session_part_combinations(self):
        # Styles that use the word-count planner. Rescripting has its own timed part tests.
        for style in gen_mod.MAIN_CONTENT:
            for count in range(1, 4):
                for combination in combinations(gen_mod.SESSION_PARTS, count):
                    with self.subTest(style=style, parts=combination):
                        parts = list(combination)
                        args = dict(style=style, parts=parts[::-1])
                        headings = ", ".join(f"# {p}" for p in parts)
                        for length in ("short", "standard"):
                            prompt = gen_mod.build_freeform_user_prompt("Rain", length_key=length, **args)
                            self.assertIn(f"headings in order: {headings}.", prompt)
                            self.assertEqual("Omit induction" in prompt, "induction" not in parts)
                            self.assertEqual("Omit the main" in prompt, "main" not in parts)
                            self.assertEqual("Omit the awakener" in prompt, "awakener" not in parts)
                        for multi_key, expected_total in (("long", 1150), ("extended", 2900)):
                            _, plan = gen_mod.build_long_outline_prompts("Rain", length_key=multi_key, **args)
                            fallback = gen_mod.build_fallback_long_brief("Rain", length_key=multi_key, **args)
                            roles = [gen_mod.section_part(s.name) for s in fallback.sections]
                            self.assertEqual(list(dict.fromkeys(roles)), parts)
                            self.assertAlmostEqual(sum(s.target_words for s in fallback.sections), expected_total, delta=5)
                            for section in fallback.sections:
                                self.assertIn(f"### {section.name} (", plan)
                                if multi_key == "extended":
                                    self.assertLessEqual(section.target_words, 400)
                        name = gen_mod.default_script_name(Path("rain.md"), **args)
                        self.assertEqual(name, f"rain_{style}_{'-'.join(parts)}.txt")

    def test_brief_part_aliases_and_missing_part(self):
        brief = gen_mod.parse_brief(ROOT / "examples" / "daily_focus.md")
        selected = gen_mod.apply_brief_options(brief, parts=["awakener", "induction"])
        self.assertEqual([s.name for s in selected.sections], ["framing", "priming", "closing"])
        with self.assertRaisesRegex(ValueError, "No main section"):
            gen_mod.apply_brief_options(selected, parts=["main"])
        self.assertEqual(gen_mod.section_part("1. Induction - settling"), "induction")
        self.assertEqual(gen_mod.section_part("Wake-up"), "awakener")
        self.assertEqual(gen_mod.section_part("Awakener - movement"), "awakener")

    def test_wrong_or_missing_parts_are_rejected(self):
        gen_mod.check_script_parts("# framing\nSettle.\n# priming\nFocus.\n# main\nRain.", ["induction", "main"])
        for draft in ("# main\nRain.\n# closing\nWake.", "# induction\nSettle.", "Rain.",
                      "# main\nRain.\n# induction\nSettle."):
            with self.assertRaisesRegex(ValueError, "Expected sections"):
                gen_mod.check_script_parts(draft, ["induction", "main"])

    def test_studio_and_cli_decode_utf8_event_stream_without_charset(self) -> None:
        expected = "how it works — one comfortable “café”…"
        event = json.dumps({"choices": [{"delta": {"content": expected}}]}, ensure_ascii=False)
        body = f"data: {event}\n\ndata: [DONE]\n\n".encode("utf-8")
        for stream in (app_mod.stream_chat_completion, gen_mod.stream_section):
            with self.subTest(stream=stream.__name__):
                response = requests.Response()
                response.status_code = 200
                response.headers["Content-Type"] = "text/event-stream"
                response.encoding = requests.utils.get_encoding_from_headers(response.headers)
                response.raw = io.BytesIO(body)
                tokens = []
                extra = (threading.Event(), tokens.append) if stream is app_mod.stream_chat_completion else ()
                with mock.patch.object(requests, "post", return_value=response):
                    text, _, _ = stream("http://test", "system", "prompt", 30, *extra)
                self.assertEqual(text, expected)
                if stream is app_mod.stream_chat_completion:
                    self.assertEqual(tokens, [expected])

    def test_sanitize_mp3_filename(self) -> None:
        self.assertEqual(app_mod.sanitize_mp3_filename("evening_calm"), "evening_calm.mp3")
        self.assertEqual(app_mod.sanitize_mp3_filename("evening_calm.mp3"), "evening_calm.mp3")
        self.assertEqual(app_mod.sanitize_mp3_filename("my:bad/name*?.mp3"), "my_bad_name_.mp3")
        fallback = app_mod.sanitize_mp3_filename("   ")
        self.assertTrue(fallback.startswith("session_") and fallback.endswith(".mp3"))

    def test_try_parse_structured_brief(self) -> None:
        freeform = "Write a calm 5-minute relaxation session about warm rain."
        self.assertIsNone(app_mod.try_parse_structured_brief(freeform))

        brief_text = (ROOT / "examples" / "morning_pause.md").read_text(encoding="utf-8")
        parsed = app_mod.try_parse_structured_brief(brief_text)
        self.assertIsNotNone(parsed)
        assert parsed is not None
        self.assertGreaterEqual(len(parsed.sections), 3)

        mantra_brief_text = (ROOT / "examples" / "daily_focus.md").read_text(encoding="utf-8")
        parsed_mantra = app_mod.try_parse_structured_brief(mantra_brief_text)
        self.assertIsNotNone(parsed_mantra)
        assert parsed_mantra is not None
        self.assertGreaterEqual(len(parsed_mantra.sections), 4)

    def test_generate_prompt_path_resolution_and_prompt_contents(self) -> None:
        with self.assertRaises(ValueError):
            gen_mod.resolve_prompt_path("unknown")
        with tempfile.TemporaryDirectory() as td, mock.patch.object(gen_mod, "PROMPTS_DIR", Path(td)):
            for style in gen_mod.SESSION_STYLES:
                for compact in (False, True):
                    with self.subTest(style=style, compact=compact):
                        path = gen_mod.resolve_prompt_path(style, compact)
                        self.assertEqual(path.parent, ROOT / "defaults")
                        text = path.read_text(encoding="utf-8")
                        if style == "rescripting":
                            self.assertIn("Imagine you", text)
                            self.assertIn("In this version,", text)
                            self.assertNotIn("[pause", text)
                            continue
                        self.assertIn("[style:", text)
                        self.assertIn("[speed", text)
                        self.assertIn("[pause", text)
                        if style == "mantra":
                            self.assertIn("first-person", text)
                            self.assertIn("repetition", text)
                        if style == "identity":
                            self.assertIn("you are", text)
                            self.assertIn("second person", text)
                        _, example = text.split("## Example of correct format", 1)
                        _, fixes, warnings, errors = lint_mod.lint_script(example.strip())
                        self.assertEqual((fixes, warnings, errors), ([], [], []))

    def test_length_presets_brief_scaling_and_no_intro_outro(self) -> None:
        self.assertEqual(gen_mod.resolve_length_preset(max_tokens=1536)[0], "short")
        self.assertEqual(gen_mod.resolve_length_preset(max_tokens=3072)[0], "standard")
        self.assertEqual(gen_mod.resolve_length_preset(max_tokens=5120)[0], "long")
        self.assertEqual(gen_mod.resolve_length_preset(max_tokens=6144)[0], "long")
        self.assertEqual(gen_mod.resolve_length_preset(max_tokens=12288)[0], "extended")
        self.assertEqual(gen_mod.resolve_length_preset(length="long", max_tokens=1536)[0], "long")
        self.assertEqual(gen_mod.resolve_length_preset(length="extended", max_tokens=1536)[0], "extended")

        short_prompt = gen_mod.build_freeform_user_prompt(
            "Make me calm.", style="identity", length_key="short", no_intro_outro=True
        )
        self.assertIn("SHORT", short_prompt)
        self.assertIn("240 spoken words", short_prompt)
        self.assertIn("Seamless chain mode", short_prompt)

        std_prompt = gen_mod.build_freeform_user_prompt(
            "Make me calm.", style="classic", length_key="standard", no_intro_outro=False
        )
        self.assertIn("STANDARD", std_prompt)
        self.assertIn("550 spoken words", std_prompt)
        self.assertNotIn("Seamless chain mode", std_prompt)

        brief = gen_mod.parse_brief(ROOT / "examples" / "morning_pause.md")
        base_total = sum(s.target_words for s in brief.sections)

        short_brief = gen_mod.apply_brief_options(brief, length_key="short", no_intro_outro=False)
        self.assertLess(sum(s.target_words for s in short_brief.sections), base_total)

        long_brief = gen_mod.apply_brief_options(brief, length_key="long", no_intro_outro=False)
        self.assertGreater(sum(s.target_words for s in long_brief.sections), base_total * 1.5)

        ext_brief = gen_mod.apply_brief_options(brief, length_key="extended", no_intro_outro=False)
        self.assertEqual(sum(s.target_words for s in ext_brief.sections), base_total * 5)
        self.assertGreater(len(ext_brief.sections), len(brief.sections))
        for sec in ext_brief.sections:
            self.assertLessEqual(sec.target_words, gen_mod.MAX_SCALED_SECTION_WORDS)
        ext_roles = [gen_mod.section_part(s.name) for s in ext_brief.sections]
        self.assertEqual(list(dict.fromkeys(ext_roles)), ["induction", "main", "awakener"])

        chained_brief = gen_mod.apply_brief_options(brief, length_key="standard", no_intro_outro=True)
        chained_names = [s.name.lower() for s in chained_brief.sections]
        self.assertNotIn("induction", chained_names)
        self.assertNotIn("emergence", chained_names)
        self.assertIn("core suggestions", chained_names)

        for style in ("classic", "mantra", "identity"):
            fb_full = gen_mod.build_fallback_long_brief("Quiet my mind.", style=style, no_intro_outro=False)
            self.assertEqual(len(fb_full.sections), 5)
            self.assertGreaterEqual(sum(s.target_words for s in fb_full.sections), 1000)

            fb_chain = gen_mod.build_fallback_long_brief("Quiet my mind.", style=style, no_intro_outro=True)
            self.assertEqual(len(fb_chain.sections), 4)
            self.assertGreaterEqual(sum(s.target_words for s in fb_chain.sections), 1000)
            for sec in fb_chain.sections:
                self.assertFalse(gen_mod.is_intro_or_outro_section(sec.name))

            fb_ext = gen_mod.build_fallback_long_brief(
                "Quiet my mind.", style=style, no_intro_outro=False, length_key="extended"
            )
            self.assertEqual(len(fb_ext.sections), 10)
            self.assertAlmostEqual(sum(s.target_words for s in fb_ext.sections), 2900, delta=5)
            for sec in fb_ext.sections:
                self.assertNotIn("[pause", sec.instructions)
                self.assertNotIn("[speed", sec.instructions)
                self.assertNotIn("[style:", sec.instructions)

            fb_ext_chain = gen_mod.build_fallback_long_brief(
                "Quiet my mind.", style=style, no_intro_outro=True, length_key="extended"
            )
            self.assertEqual(len(fb_ext_chain.sections), 8)
            self.assertAlmostEqual(sum(s.target_words for s in fb_ext_chain.sections), 2900, delta=5)
            for sec in fb_ext_chain.sections:
                self.assertFalse(gen_mod.is_intro_or_outro_section(sec.name))

    def test_brief_style_metadata_parsing_stripping_and_prompt_builders(self) -> None:
        morning = gen_mod.parse_brief(ROOT / "examples" / "morning_pause.md")
        self.assertEqual(morning.style, "classic")
        self.assertNotIn("Session style:", morning.overall_notes)

        daily = gen_mod.parse_brief(ROOT / "examples" / "daily_focus.md")
        self.assertEqual(daily.style, "mantra")
        self.assertNotIn("Session style:", daily.overall_notes)
        self.assertNotIn("[pause", daily.overall_notes)
        for sec in daily.sections:
            self.assertNotIn("[pause", sec.instructions)
            self.assertNotIn("[speed", sec.instructions)

        # YAML frontmatter style extracted and stripped completely from overall_notes
        fm_brief = gen_mod.parse_brief_text(
            "---\nstyle: identity\n---\n\n# Session Brief: Steady Mind\n\n"
            "## Overall Tone and Notes\nGrounded in daily work.\n\n"
            "## Sections\n### main\n- Target words: 120\n- Instructions: Focus on calm focus.\n"
        )
        self.assertEqual(fm_brief.style, "identity")
        self.assertEqual(fm_brief.title, "Session Brief: Steady Mind")
        self.assertNotIn("---", fm_brief.overall_notes)
        self.assertNotIn("identity", fm_brief.overall_notes)
        self.assertIn("Grounded in daily work.", fm_brief.overall_notes)

        # Legacy "- Style: Mantra & Affirmations (...)" stripped, while unrelated prose "- Style: poetic" is kept
        legacy = gen_mod.parse_brief_text(
            "# Session Brief: Legacy\n\n## Overall Tone and Notes\n"
            "- Style: Mantra & Affirmations (subconscious framing)\n"
            "- Theme: Quiet focus.\n\n## Sections\n### main\n- Instructions: Keep it simple.\n"
        )
        self.assertEqual(legacy.style, "mantra")
        self.assertNotIn("Mantra & Affirmations", legacy.overall_notes)
        self.assertIn("Quiet focus.", legacy.overall_notes)

        prose_style = gen_mod.parse_brief_text(
            "# Session Brief: Poetic\n\n## Overall Tone and Notes\n"
            "- Style: poetic watercolor imagery\n\n## Sections\n### main\n- Instructions: Walk by a river.\n"
        )
        self.assertIsNone(prose_style.style)
        self.assertIn("poetic watercolor imagery", prose_style.overall_notes)

        # Empty Overall Tone heading after stripping metadata becomes empty overall_notes
        empty_notes = gen_mod.parse_brief_text(
            "# Session Brief: Bare\n\n## Overall Tone and Notes\nSession style: classic\n\n"
            "## Sections\n### main\n- Instructions: Quiet lake.\n"
        )
        self.assertEqual(empty_notes.style, "classic")
        self.assertEqual(empty_notes.overall_notes, "")

        # Fallback H2 sections format also extracts and strips style
        fallback_h2 = gen_mod.parse_brief_text(
            "# Session Brief: Simple\nSession style: identity\n\n## induction\nBreathe.\n\n## main\nStay steady.\n"
        )
        self.assertEqual(fallback_h2.style, "identity")
        self.assertEqual(fallback_h2.overall_notes, "")
        self.assertEqual(gen_mod.apply_brief_options(fallback_h2, length_key="short").style, "identity")

        # Fallback long brief and prompt builders stay free of TTS tag mechanics and strip stale style headers
        for style in gen_mod.MAIN_CONTENT:
            fb = gen_mod.build_fallback_long_brief("Session style: mantra\nCalm morning.", style=style)
            self.assertEqual(fb.style, style)
            self.assertNotIn("Session style:", fb.overall_notes)
            for sec in fb.sections:
                self.assertNotIn("[pause", sec.instructions)
                self.assertNotIn("[speed", sec.instructions)
                self.assertNotIn("[style:", sec.instructions)

        dev_sys, dev_user = gen_mod.build_development_prompts(
            "# Session Brief: Old\nSession style: classic\n\n## Sections\n### main\nQuiet rain.",
            "",
            style="identity",
            length_key="standard",
            no_intro_outro=False,
            structured=True,
        )
        self.assertIn("Session style: identity", dev_sys)
        self.assertIn("system prompt already defines", dev_sys)
        self.assertNotIn("Session style: classic", dev_user)

        plan_sys, plan_user = gen_mod.build_long_outline_prompts("Session style: classic\nQuiet rain.", style="mantra")
        self.assertIn("system prompt already handles", plan_sys)
        self.assertNotIn("Session style: classic", plan_user)

        # CLI generate_script uses brief's declared style when style is omitted, and lets explicit style override
        with tempfile.TemporaryDirectory() as td:
            brief_path = Path(td) / "focus.md"
            brief_path.write_text(
                "# Session Brief: Focus\nSession style: mantra\n\n## Sections\n### main\n- Target words: 80\n- Instructions: Focus.\n",
                encoding="utf-8",
            )
            out_path = Path(td) / "out.txt"
            captured_sys: list[str] = []

            def fake_stream(base_url, system_prompt, user_prompt, max_tokens, enable_thinking=False, echo_stream=False):
                captured_sys.append(system_prompt)
                return "# main\n[style: Clear voice.]\n[speed 0.9]\nI stay calm.\n[pause 3]\n", 1, 0.1

            with mock.patch.object(gen_mod, "wait_for_server"), \
                 mock.patch.object(gen_mod, "stream_section", side_effect=fake_stream), \
                 mock.patch.object(gen_mod, "PROMPTS_DIR", Path(td) / "no_prompts"):
                gen_mod.generate_script(brief_path, out_path, style=None)
                self.assertIn("first-person", captured_sys[-1])
                gen_mod.generate_script(brief_path, out_path, style="identity")
                self.assertIn("you are", captured_sys[-1])


class TestAppAPI(unittest.TestCase):
    def setUp(self) -> None:
        self.mgr = app_mod.PipelineManager(llm_port=18080)
        tmp_dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.profile_path = tmp_dir / "profile.json"
        self.settings_path = tmp_dir / "studio_settings.json"
        self.enterContext(mock.patch.object(app_mod, "SETTINGS_PATH", self.settings_path))
        self.mgr.preferences = app_mod.prefs.PreferenceStore(self.profile_path)
        self.fastapi_app = app_mod.create_app(self.mgr)
        self.client = TestClient(self.fastapi_app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000))

    def test_static_and_index_served(self) -> None:
        r_idx = self.client.get("/")
        self.assertEqual(r_idx.status_code, 200)
        self.assertIn("Hypno Studio", r_idx.text)
        self.assertIn('value="12288">Extended · 25–30 min', r_idx.text)

        r_css = self.client.get("/static/styles.css")
        self.assertEqual(r_css.status_code, 200)

        r_js = self.client.get("/static/app.js")
        self.assertEqual(r_js.status_code, 200)

    def test_saved_part_selection_and_legacy_prompts(self):
        with tempfile.TemporaryDirectory() as td, mock.patch.object(app_mod, "SAVED_PROMPTS_DIR", Path(td)):
            body = dict(name="Rain", prompt="Rain", style="identity", parts=["awakener", "main"])
            saved = self.client.post("/api/prompts/save", json=body).json()
            self.assertEqual(saved["parts"], ["main", "awakener"])
            self.assertEqual(saved["prompts"][0]["parts"], saved["parts"])
            self.assertEqual(self.client.get("/api/prompts/Rain.json").json()["parts"], saved["parts"])
            for chain, expected in ((True, ["main"]), (False, list(gen_mod.SESSION_PARTS))):
                (Path(td) / "old.json").write_text(json.dumps({"no_intro_outro": chain}))
                self.assertEqual(self.client.get("/api/prompts/old.json").json()["parts"], expected)
            for parts in ([], ["main", "main"], ["other"], None):
                invalid = dict(body, parts=parts, system_prompt="Format")
                for url in ("/api/prompts/save", "/api/generate"):
                    self.assertEqual(self.client.post(url, json=invalid).status_code, 422)

    def test_selected_parts_reach_generation_and_writing_tools(self):
        body = dict(prompt="Rain", parts=["awakener", "main"], system_prompt="Format",
                    style="identity", llm="qwen4", profile="speed", directions="Quiet")
        for url in ("/api/generate", "/api/prompts/develop", "/api/scripts/revise"):
            _, calls = self.writing_job(url, dict(body, script="Rain."), "# main\nGentle rain.\n# awakener\nWake.")
            self.assertIn("include only these): main, awakener.", calls[0]["user_prompt"])
        brief = (ROOT / "examples" / "morning_pause.md").read_text(encoding="utf-8")
        result, calls = self.writing_job("/api/generate", dict(body, prompt=brief, parts=["induction", "main"]),
                                         "Gentle rain.")
        self.assertEqual(result["parts"], ["induction", "main"])
        self.assertEqual(len(calls), 4)
        self.assertNotIn("# emergence", result["script"])
        self.assertTrue(all("Omit the awakener" in call["user_prompt"] for call in calls))

    def test_status_keeps_legacy_voice_subset_and_lists_models(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.object(app_mod, "SETTINGS_PATH", Path(td) / "studio_settings.json"), \
                 mock.patch.object(self.mgr, "get_vram", return_value={"used_mib": 2048, "total_mib": 24576, "free_mib": 22528}), \
                 mock.patch.object(self.mgr, "is_llm_running", return_value=False):
                resp = self.client.get("/api/status")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["studio_api"], 1)
        self.assertEqual(data["echo_presets"]["long"], {"delay_ms": 1000, "db": -21, "repeats": 4})
        self.assertEqual(data["echo_presets"]["short"], {"delay_ms": 40, "db": -23, "repeats": 3})
        self.assertEqual(data["binaural_presets"]["theta"], {"beat_hz": 6.0, "carrier_hz": 180.0, "db": -24.0})
        self.assertEqual(
            data["pulse_presets"]["theta"],
            {"rate_hz": 6.0, "carrier_hz": 160.0, "depth": 1.0, "shape": "isochronic", "db": -24.0},
        )
        self.assertEqual(data["pulse_shapes"], ["soft", "isochronic", "thump"])
        self.assertEqual(data["default_voice"], "serena")
        self.assertEqual(data["default_style"], "classic")
        style_ids = [s["id"] for s in data["session_styles"]]
        self.assertEqual(style_ids, list(gen_mod.SESSION_STYLES))
        self.assertEqual([m["id"] for m in data["llms"]], ["gemma4", "qwen4"])
        voices = {m["id"]: [v["id"] for v in m["voices"]] for m in data["tts_models"]}
        self.assertEqual(set(voices["qwen3"]), lint_mod.VALID_SPEAKERS)
        self.assertIn("builtin", voices["chatterbox"])
        voice_ids = {v["id"] for v in data["female_voices"]}
        self.assertEqual(voice_ids, {"serena", "vivian", "sohee", "ono_anna"})
        for male in ("aiden", "dylan", "eric", "ryan", "uncle_fu"):
            self.assertNotIn(male, voice_ids)
        for v in data["female_voices"]:
            self.assertEqual(v["is_default"], v["id"] == "serena")
            self.assertEqual(v["sample_url"], f"/api/voices/{v['id']}/sample")
            self.assertIn("sample_ready", v)
            self.assertNotIn("recommended default", v["description"].lower())

    def test_set_and_persist_default_voice(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            settings_path = Path(td) / "studio_settings.json"
            with mock.patch.object(app_mod, "SETTINGS_PATH", settings_path), \
                 mock.patch.object(self.mgr, "get_vram", return_value=None), \
                 mock.patch.object(self.mgr, "is_llm_running", return_value=False):
                r_bad = self.client.put("/api/voices/default", json={"voice": "unknown"})
                self.assertEqual(r_bad.status_code, 400)

                r_set = self.client.put("/api/voices/default", json={"voice": "vivian"})
                self.assertEqual(r_set.status_code, 200)
                body = r_set.json()
                self.assertEqual(body["default_voice"], "vivian")
                defaults = [v["id"] for v in body["female_voices"] if v["is_default"]]
                self.assertEqual(defaults, ["vivian"])

                # Verify persisted to disk and visible on a fresh app instance
                self.assertTrue(settings_path.is_file())
                fresh_client = TestClient(app_mod.create_app(app_mod.PipelineManager(llm_port=18080)))
                with mock.patch.object(fresh_client.app.state.manager, "get_vram", return_value=None), \
                     mock.patch.object(fresh_client.app.state.manager, "is_llm_running", return_value=False):
                    r_status = fresh_client.get("/api/status")
                self.assertEqual(r_status.status_code, 200)
                self.assertEqual(r_status.json()["default_voice"], "vivian")

    def test_set_persist_and_reset_default_audio_layers(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            settings_path = Path(td) / "studio_settings.json"
            with mock.patch.object(app_mod, "SETTINGS_PATH", settings_path), \
                 mock.patch.object(self.mgr, "get_vram", return_value=None), \
                 mock.patch.object(self.mgr, "is_llm_running", return_value=False):
                self.assertEqual(self.client.put("/api/voices/default", json={"voice": "vivian"}).status_code, 200)
                initial = self.client.get("/api/status")
                self.assertEqual(initial.status_code, 200)
                self.assertIsNone(initial.json()["default_audio_layers"])

                # Invalid payloads are rejected by Pydantic validation.
                self.assertEqual(
                    self.client.put("/api/audio-options/default", json={"binaural_beat_hz": 99}).status_code,
                    422,
                )
                self.assertEqual(
                    self.client.put("/api/audio-options/default", json={"pulse_shape": "square"}).status_code,
                    422,
                )

                payload = {
                    "bed": "none",
                    "bed_db": -24,
                    "binaural": True,
                    "binaural_beat_hz": 1.5,
                    "binaural_carrier_hz": 180,
                    "binaural_db": -39,
                    "pulse": True,
                    "pulse_rate_hz": 2,
                    "pulse_carrier_hz": 120,
                    "pulse_depth": 0.9,
                    "pulse_shape": "soft",
                    "pulse_db": -35,
                }
                r_set = self.client.put("/api/audio-options/default", json=payload)
                self.assertEqual(r_set.status_code, 200)
                saved = r_set.json()["default_audio_layers"]
                self.assertEqual(saved["binaural"], True)
                self.assertEqual(saved["binaural_beat_hz"], 1.5)
                self.assertEqual(saved["binaural_db"], -39.0)
                self.assertEqual(saved["pulse"], True)
                self.assertEqual(saved["pulse_rate_hz"], 2.0)
                self.assertEqual(saved["pulse_carrier_hz"], 120.0)
                self.assertEqual(saved["pulse_depth"], 0.9)
                self.assertEqual(saved["pulse_shape"], "soft")
                self.assertEqual(saved["pulse_db"], -35.0)

                # Persists across a fresh app instance without disturbing default_voice.
                fresh_client = TestClient(app_mod.create_app(app_mod.PipelineManager(llm_port=18080)))
                with mock.patch.object(fresh_client.app.state.manager, "get_vram", return_value=None), \
                     mock.patch.object(fresh_client.app.state.manager, "is_llm_running", return_value=False):
                    r_status = fresh_client.get("/api/status")
                self.assertEqual(r_status.status_code, 200)
                self.assertEqual(r_status.json()["default_voice"], "vivian")
                self.assertEqual(r_status.json()["default_audio_layers"], saved)

                # Reset clears saved sound layer defaults while preserving default_voice.
                r_reset = self.client.delete("/api/audio-options/default")
                self.assertEqual(r_reset.status_code, 200)
                self.assertIsNone(r_reset.json()["default_audio_layers"])
                r_after = self.client.get("/api/status")
                self.assertEqual(r_after.status_code, 200)
                self.assertEqual(r_after.json()["default_voice"], "vivian")
                self.assertIsNone(r_after.json()["default_audio_layers"])

                # Corrupted entries in studio_settings.json fall back cleanly to None.
                settings_path.write_text(
                    json.dumps({"default_voice": "vivian", "default_audio_layers": {"pulse_shape": "invalid"}}),
                    encoding="utf-8",
                )
                r_corrupt = self.client.get("/api/status")
                self.assertEqual(r_corrupt.status_code, 200)
                self.assertIsNone(r_corrupt.json()["default_audio_layers"])

    def test_voice_sample_cached_and_on_demand_generation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            samples_dir = Path(td) / "voice_samples"
            samples_dir.mkdir()
            cached_mp3 = samples_dir / "serena.mp3"
            cached_mp3.write_bytes(b"ID3\x03\x00\x00\x00\x00\x00\x00SERENA_SAMPLE")

            run_calls: list[list[str]] = []

            def fake_run(python, engine, cmd, job):
                run_calls.append(list(cmd))
                out_idx = cmd.index("-o") + 1
                out_path = Path(cmd[out_idx])
                out_path.parent.mkdir(parents=True, exist_ok=True)
                out_path.write_bytes(b"ID3\x03\x00\x00\x00\x00\x00\x00GENERATED_SAMPLE")
                return iter(())

            with mock.patch.object(app_mod, "VOICE_SAMPLES_DIR", samples_dir), \
                 mock.patch.object(self.mgr, "is_llm_running", return_value=True), \
                 mock.patch.object(self.mgr, "stop_llama", return_value=None) as mock_stop, \
                 mock.patch("render.all_cached", return_value=False), \
                 mock.patch.object(self.mgr.speech, "run", side_effect=fake_run):
                # Invalid voice rejected
                r_bad = self.client.get("/api/voices/unknown/sample")
                self.assertEqual(r_bad.status_code, 400)

                # Cached voice served immediately without running render.py
                r_cached = self.client.get("/api/voices/serena/sample")
                self.assertEqual(r_cached.status_code, 200)
                self.assertEqual(r_cached.headers["content-type"], "audio/mpeg")
                self.assertIn(b"SERENA_SAMPLE", r_cached.content)
                self.assertEqual(len(run_calls), 0)

                # Missing sample generated on-demand, cached, and stops LLM first
                r_gen = self.client.get("/api/voices/ono_anna/sample")
                self.assertEqual(r_gen.status_code, 200)
                self.assertIn(b"GENERATED_SAMPLE", r_gen.content)
                self.assertEqual(len(run_calls), 1)
                self.assertIn("ono_anna", run_calls[0])
                mock_stop.assert_called_once()
                self.assertTrue((samples_dir / "ono_anna.mp3").is_file())

                # Second request hits cache
                r_gen2 = self.client.get("/api/voices/ono_anna/sample")
                self.assertEqual(r_gen2.status_code, 200)
                self.assertEqual(len(run_calls), 1)

                # Active job blocks on-demand generation with 409
                fake_job = app_mod.JobState(id="busy1", kind="render")
                with mock.patch.object(self.mgr, "get_active_job", return_value=fake_job):
                    r_busy = self.client.get("/api/voices/sohee/sample")
                self.assertEqual(r_busy.status_code, 409)

    def test_system_prompt_read_and_save(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            prompts = Path(td) / "prompts"
            with mock.patch.object(gen_mod, "PROMPTS_DIR", prompts):
                for style in gen_mod.SESSION_STYLES:
                    for variant in ("full", "compact"):
                        params = {"style": style, "variant": variant}
                        compact = variant == "compact"
                        default = gen_mod.resolve_prompt_path(style, compact)
                        self.assertEqual(default.parent, ROOT / "defaults")
                        original = default.read_text(encoding="utf-8")
                        url = "/api/system-prompt"
                        before = self.client.get(url, params=params).json()
                        self.assertEqual(before["content"], original)
                        self.assertEqual(before["source"], "default")
                        self.assertEqual(before["filename"], default.name)
                        value = f"Local {style} {variant}"
                        saved = self.client.put(url, json=dict(params, content=value))
                        self.assertEqual(saved.status_code, 200)
                        self.assertEqual(saved.json()["source"], "local")
                        self.assertEqual(saved.json()["filename"], default.name)
                        override = gen_mod.resolve_prompt_path(style, compact)
                        self.assertEqual(override, prompts / default.name)
                        self.assertEqual(override.read_text(encoding="utf-8"), value + "\n")
                        after = self.client.get(url, params=params).json()
                        self.assertEqual(after["content"], value + "\n")
                        self.assertEqual(after["source"], "local")
                        self.assertEqual(default.read_text(encoding="utf-8"), original)
                self.assertEqual(self.client.get("/api/system-prompt?style=invalid").status_code, 422)

    def test_load_brief_and_path_traversal_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as td, mock.patch.object(app_mod, "BRIEFS_DIR", Path(td)):
            url = "/api/briefs/morning_pause.md"
            loaded = self.client.get(url).json()
            self.assertIn("Morning Pause", loaded["content"])
            self.assertEqual(loaded["style"], "classic")
            self.assertEqual(self.client.get("/api/briefs/daily_focus.md").json()["style"], "mantra")
            (Path(td) / "morning_pause.md").write_text("Session style: identity\nLocal brief", encoding="utf-8")
            override = self.client.get(url).json()
            self.assertEqual(override["content"], "Session style: identity\nLocal brief")
            self.assertEqual(override["style"], "identity")
            names = [entry["filename"] for entry in app_mod.list_files_sorted(Path(td), ".md")]
            self.assertEqual(names.count("morning_pause.md"), 1)
            self.assertEqual(self.client.get("/api/briefs/voice_check.txt").status_code, 404)

        r_bad = self.client.get("/api/briefs/..%5CREADME.md")
        self.assertEqual(r_bad.status_code, 400)

    def test_brief_generation_strips_style_header_from_llm_prompt(self) -> None:
        brief = (ROOT / "examples" / "daily_focus.md").read_text(encoding="utf-8")
        body = dict(
            prompt=brief,
            parts=["main"],
            system_prompt="IDENTITY SYSTEM PROMPT",
            style="identity",
            llm="qwen4",
            profile="speed",
        )
        _, calls = self.writing_job("/api/generate", body, "# main\nYou are steady and focused.")
        self.assertGreaterEqual(len(calls), 1)
        for call in calls:
            self.assertNotIn("Session style:", call["user_prompt"])
            self.assertEqual(call["system_prompt"], "IDENTITY SYSTEM PROMPT")

    def test_brief_templates_crud_override_reset_and_privacy(self) -> None:
        example_path = ROOT / "examples" / "morning_pause.md"
        original_example = example_path.read_text(encoding="utf-8")

        with tempfile.TemporaryDirectory() as td:
            briefs_dir = Path(td) / "briefs"
            with mock.patch.object(app_mod, "BRIEFS_DIR", briefs_dir), \
                 mock.patch.object(self.mgr, "get_vram", return_value=None), \
                 mock.patch.object(self.mgr, "is_llm_running", return_value=False):
                # Built-in examples appear with example metadata
                r_list = self.client.get("/api/briefs")
                self.assertEqual(r_list.status_code, 200)
                by_name = {b["filename"]: b for b in r_list.json()["briefs"]}
                self.assertIn("morning_pause.md", by_name)
                self.assertEqual(by_name["morning_pause.md"]["source"], "example")
                self.assertTrue(by_name["morning_pause.md"]["is_example"])
                self.assertFalse(by_name["morning_pause.md"]["has_local"])
                self.assertFalse(by_name["morning_pause.md"]["is_overridden"])

                # Status mirrors list_briefs metadata
                r_status = self.client.get("/api/status")
                self.assertEqual(r_status.status_code, 200)
                status_briefs = {b["filename"]: b for b in r_status.json()["briefs"]}
                self.assertEqual(status_briefs["morning_pause.md"]["source"], "example")

                # Create a new custom template strictly in gitignored BRIEFS_DIR
                r_create = self.client.post(
                    "/api/briefs",
                    json={"name": "evening_rain.md", "content": "# Session Brief: Evening Rain\n\n## Sections\n### main\nSoft rain."},
                )
                self.assertEqual(r_create.status_code, 200)
                created = r_create.json()
                self.assertTrue(created["saved"])
                self.assertEqual(created["filename"], "evening_rain.md")
                self.assertEqual(created["source"], "local")
                self.assertFalse(created["is_example"])
                self.assertTrue(created["has_local"])
                self.assertFalse(created["is_overridden"])
                self.assertTrue((briefs_dir / "evening_rain.md").is_file())
                self.assertFalse((ROOT / "examples" / "evening_rain.md").exists())

                # Duplicate names (including case-insensitive and shipped examples) return 409
                for dup in ("evening_rain", "EVENING_RAIN.md", "morning_pause", "MORNING_PAUSE.md"):
                    r_dup = self.client.post("/api/briefs", json={"name": dup, "content": "Duplicate"})
                    self.assertEqual(r_dup.status_code, 409, f"Expected 409 for duplicate {dup}")

                # Edit custom template
                r_edit = self.client.put(
                    "/api/briefs/evening_rain.md",
                    json={"content": "# Session Brief: Evening Rain\n\nUpdated body.\r\n"},
                )
                self.assertEqual(r_edit.status_code, 200)
                self.assertEqual(r_edit.json()["source"], "local")
                self.assertEqual(
                    self.client.get("/api/briefs/evening_rain.md").json()["content"],
                    "# Session Brief: Evening Rain\n\nUpdated body.\n",
                )

                # Edit a shipped example -> writes override strictly to BRIEFS_DIR, never EXAMPLES_DIR
                r_override = self.client.put(
                    "/api/briefs/Morning_Pause.md",
                    json={"content": "# Session Brief: Morning Pause\n\nLocal custom override."},
                )
                self.assertEqual(r_override.status_code, 200)
                ov = r_override.json()
                self.assertEqual(ov["filename"], "morning_pause.md")
                self.assertEqual(ov["source"], "override")
                self.assertTrue(ov["is_example"])
                self.assertTrue(ov["has_local"])
                self.assertTrue(ov["is_overridden"])
                self.assertTrue((briefs_dir / "morning_pause.md").is_file())
                self.assertEqual(example_path.read_text(encoding="utf-8"), original_example)
                self.assertEqual(
                    [b["filename"] for b in ov["briefs"]].count("morning_pause.md"),
                    1,
                )

                r_loaded_ov = self.client.get("/api/briefs/morning_pause.md").json()
                self.assertEqual(r_loaded_ov["source"], "override")
                self.assertIn("Local custom override.", r_loaded_ov["content"])

                # Reset overridden shipped example back to examples/ default
                r_reset = self.client.delete("/api/briefs/morning_pause.md")
                self.assertEqual(r_reset.status_code, 200)
                reset_body = r_reset.json()
                self.assertFalse(reset_body["deleted"])
                self.assertTrue(reset_body["reset"])
                self.assertEqual(reset_body["source"], "example")
                self.assertFalse(reset_body["has_local"])
                self.assertFalse(reset_body["is_overridden"])
                self.assertEqual(reset_body["content"], original_example)
                self.assertFalse((briefs_dir / "morning_pause.md").exists())
                self.assertEqual(example_path.read_text(encoding="utf-8"), original_example)

                # Deleting an un-overridden shipped example is rejected
                r_del_ex = self.client.delete("/api/briefs/morning_pause.md")
                self.assertEqual(r_del_ex.status_code, 400)
                self.assertTrue(example_path.is_file())

                # Delete custom template
                r_del = self.client.delete("/api/briefs/evening_rain.md")
                self.assertEqual(r_del.status_code, 200)
                self.assertTrue(r_del.json()["deleted"])
                self.assertFalse(r_del.json()["reset"])
                self.assertFalse((briefs_dir / "evening_rain.md").exists())
                self.assertEqual(self.client.get("/api/briefs/evening_rain.md").status_code, 404)

                # Validation, traversal, reserved names, missing files, and symlink refusal
                for bad_name in ("   ", ".md", "CON", "nul.md"):
                    self.assertEqual(
                        self.client.post("/api/briefs", json={"name": bad_name, "content": "Hello"}).status_code,
                        400,
                        f"Expected 400 for name={bad_name!r}",
                    )
                self.assertEqual(
                    self.client.post("/api/briefs", json={"name": "blank_body", "content": "   \n"}).status_code,
                    400,
                )
                self.assertEqual(
                    self.client.put("/api/briefs/morning_pause.md", json={"content": "  \n"}).status_code,
                    400,
                )
                for bad_url in (
                    "/api/briefs/..%5CREADME.md",
                    "/api/briefs/not_markdown.txt",
                    "/api/briefs/CON.md",
                ):
                    self.assertEqual(self.client.put(bad_url, json={"content": "x"}).status_code, 400)
                    self.assertEqual(self.client.delete(bad_url).status_code, 400)
                self.assertEqual(self.client.put("/api/briefs/missing.md", json={"content": "x"}).status_code, 404)
                self.assertEqual(self.client.delete("/api/briefs/missing.md").status_code, 404)

                # Symlink refusal during write
                briefs_root = briefs_dir.resolve()
                with mock.patch.object(
                    Path,
                    "is_symlink",
                    autospec=True,
                    side_effect=lambda p: p.parent.resolve() == briefs_root,
                ):
                    self.assertEqual(
                        self.client.put("/api/briefs/morning_pause.md", json={"content": "x"}).status_code,
                        400,
                    )

        # Confirm tracked example file stayed untouched
        self.assertEqual(example_path.read_text(encoding="utf-8"), original_example)

    def test_saved_prompts_crud_and_security(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            saved_dir = Path(td) / "saved_prompts"
            with mock.patch.object(app_mod, "SAVED_PROMPTS_DIR", saved_dir), \
                 mock.patch.object(self.mgr, "get_vram", return_value=None), \
                 mock.patch.object(self.mgr, "is_llm_running", return_value=False):
                # Initially empty
                r_init = self.client.get("/api/prompts")
                self.assertEqual(r_init.status_code, 200)
                self.assertEqual(r_init.json()["prompts"], [])

                # Save step 1 (classic)
                r_save1 = self.client.post(
                    "/api/prompts/save",
                    json={
                        "name": "calm_series_1",
                        "prompt": "Guide a five-minute relaxation session focusing on breathing.",
                        "style": "classic",
                        "mode": "freeform",
                        "max_tokens": 1536,
                    },
                )
                self.assertEqual(r_save1.status_code, 200)
                body1 = r_save1.json()
                self.assertTrue(body1["saved"])
                self.assertEqual(body1["filename"], "calm_series_1.json")
                self.assertEqual(len(body1["prompts"]), 1)

                # Save step 2 (identity chainable progression)
                r_save2 = self.client.post(
                    "/api/prompts/save",
                    json={
                        "name": "calm_series_2",
                        "prompt": "Describe me as patient and curious.",
                        "style": "identity",
                        "mode": "auto",
                        "max_tokens": 5120,
                        "no_intro_outro": True,
                    },
                )
                self.assertEqual(r_save2.status_code, 200)
                self.assertEqual(r_save2.json()["filename"], "calm_series_2.json")
                self.assertEqual(r_save2.json()["length"], "long")
                self.assertTrue(r_save2.json()["no_intro_outro"])

                # Status exposes metadata only (not prompt text)
                r_status = self.client.get("/api/status")
                self.assertEqual(r_status.status_code, 200)
                listed = r_status.json()["saved_prompts"]
                self.assertEqual(len(listed), 2)
                for item in listed:
                    self.assertNotIn("prompt", item)

                # Load saved prompt restores full payload
                r_load = self.client.get("/api/prompts/calm_series_2.json")
                self.assertEqual(r_load.status_code, 200)
                loaded = r_load.json()
                self.assertEqual(loaded["name"], "calm_series_2")
                self.assertEqual(loaded["style"], "identity")
                self.assertEqual(loaded["mode"], "auto")
                self.assertEqual(loaded["max_tokens"], 5120)
                self.assertEqual(loaded["length"], "long")
                self.assertTrue(loaded["no_intro_outro"])
                self.assertIn("patient and curious", loaded["prompt"])

                # Overwrite existing prompt
                r_upd = self.client.post(
                    "/api/prompts/save",
                    json={
                        "name": "calm_series_1",
                        "prompt": "Updated step one prompt text.",
                        "style": "classic",
                        "mode": "brief",
                        "max_tokens": 3072,
                    },
                )
                self.assertEqual(r_upd.status_code, 200)
                r_load1 = self.client.get("/api/prompts/calm_series_1.json")
                self.assertEqual(r_load1.json()["prompt"], "Updated step one prompt text.\n")
                self.assertEqual(r_load1.json()["mode"], "brief")

                # Path traversal & invalid names rejected
                self.assertEqual(self.client.get("/api/prompts/..%5Cstudio_settings.json").status_code, 400)
                self.assertEqual(self.client.get("/api/prompts/not_json.txt").status_code, 400)
                self.assertEqual(
                    self.client.post(
                        "/api/prompts/save",
                        json={"name": "   ", "prompt": "Something"},
                    ).status_code,
                    400,
                )

                # Delete saved prompt
                r_del = self.client.delete("/api/prompts/calm_series_1.json")
                self.assertEqual(r_del.status_code, 200)
                self.assertTrue(r_del.json()["deleted"])
                self.assertEqual([p["filename"] for p in r_del.json()["prompts"]], ["calm_series_2.json"])
                self.assertEqual(self.client.get("/api/prompts/calm_series_1.json").status_code, 404)

    def test_gitignore_excludes_all_user_created_content(self) -> None:
        must_ignore = [
            "saved_prompts/my_private_prompt.json",
            "saved_reviews/private_session.json",
            "briefs/private_topic.md",
            "scripts/private_session.txt",
            "scripts/private_session.prompt.json",
            "prompts/custom_system.txt",
            "output/private_session.mp3",
            "output/session_chunks/chunks.json",
            "cache/line_hash.wav",
            "studio_settings.json",
            "writing_preferences.json",
            "stray_recording.mp3",
            "stray_audio.wav",
            "stray_audio.flac",
            "briefs/evening_calm.md",
            "briefs/daily_mantras.md",
            "briefs/morning_pause.md",
            "briefs/daily_focus.md",
            "scripts/evening_calm.txt",
            "prompts/system_prompt.txt",
            "prompts/system_prompt_mantra.txt",
            "prompts/system_prompt_identity.txt",
            "prompts/system_prompt_identity_compact.txt",
            "studio_settings.tmp",
            "scratch/notes.md",
            "scratch/session.txt",
            "scratch/session.prompt.json",
            "scratch/chunks.json",
            "scratch/sample.aac",
            "voices/reference.wav",
        ]
        proc = subprocess.run(
            ["git", "check-ignore", "--no-index", "--stdin", "-z"], cwd=ROOT, capture_output=True,
            input=("\0".join(must_ignore) + "\0").encode(), check=True,
        )
        self.assertEqual(set(proc.stdout.decode().rstrip("\0").split("\0")), set(must_ignore))
        must_track = [
            "examples/meeting_pause.md",
            "examples/morning_pause.md",
            "examples/daily_focus.md",
            "examples/voice_check.txt",
            *(f"defaults/{path.name}" for path in (ROOT / "defaults").glob("system_prompt*.txt")),
        ]
        for rel_path in must_track:
            proc = subprocess.run(
                ["git", "check-ignore", "--no-index", rel_path],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(
                proc.returncode,
                0,
                f"Expected built-in file '{rel_path}' to remain tracked (not ignored)",
            )

    def test_lint_repairs_corrupted_punctuation_and_preserves_unicode(self) -> None:
        phrase = "“It’s quiet…” — ‘breathe’"
        broken = phrase.encode("utf-8").decode("latin-1")
        broken_dash = "–".encode("utf-8").decode("cp1252")
        script = f"[style: Speak softly.]\n[speed 0.9]\n{broken} {broken_dash} café — 東京.\n"
        data = self.client.post("/api/lint", json={"script": script}).json()
        expected = f"[style: Speak softly.]\n[speed 0.9]\n{phrase} – café — 東京.\n"
        self.assertEqual(data["fixed_script"], expected)
        self.assertTrue(any("punctuation" in fix for fix in data["fixes"]))
        self.assertEqual(lint_mod.lint_script(expected), (expected, [], [], []))

    def test_lint_endpoint_fixes_numbers_and_adds_tags(self) -> None:
        resp = self.client.post(
            "/api/lint",
            json={"script": "Count down from 3 to 1 slowly.\n"},
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertIn("three", data["fixed_script"].lower())
        self.assertIn("[style:", data["fixed_script"])
        self.assertIn("[speed ", data["fixed_script"])
        self.assertEqual(data["errors"], [])

    def test_generate_freeform_streams_tokens_with_custom_system_prompt(self) -> None:
        captured_sys_prompts: list[str] = []

        def fake_stream(base_url, system_prompt, user_prompt, max_tokens, cancel_event, on_token, enable_thinking=False, temperature=None):
            captured_sys_prompts.append(system_prompt)
            chunks = ["# induction\n", "[style: Speak softly and slowly.]\n", "[speed 0.9]\n", "Take 1 calm breath.\n"]
            for ch in chunks:
                on_token(ch)
            return "".join(chunks), len(chunks), 0.2

        with mock.patch.object(self.mgr, "ensure_llama_running", return_value=None), \
             mock.patch.object(self.mgr, "get_vram", return_value=None), \
             mock.patch.object(app_mod, "stream_chat_completion", side_effect=fake_stream):
            r_start = self.client.post(
                "/api/generate",
                json={
                    "prompt": "Write a tiny relaxation test.",
                    "system_prompt": "CUSTOM SYSTEM PROMPT FOR TEST",
                    "mode": "auto",
                    "auto_lint": True,
                },
            )
            self.assertEqual(r_start.status_code, 200)
            job_id = r_start.json()["job_id"]

            r_sse = self.client.get(f"/api/jobs/{job_id}/events")
            self.assertEqual(r_sse.status_code, 200)
            events = parse_sse_events(r_sse.text)

        self.assertEqual(captured_sys_prompts, ["CUSTOM SYSTEM PROMPT FOR TEST"])
        token_events = [d["text"] for t, d in events if t == "token"]
        self.assertGreaterEqual(len(token_events), 3)
        done_events = [d for t, d in events if t == "done"]
        self.assertEqual(len(done_events), 1)
        result = done_events[0]["result"]
        self.assertEqual(result["mode_used"], "freeform")
        # Auto-lint should have converted "1" -> "one"
        self.assertIn("one calm breath", result["script"].lower())

    def writing_job(self, url, body, response):
        def stream(**kwargs):
            kwargs["on_token"](response)
            return response, 1, 0.1

        with mock.patch.object(self.mgr, "ensure_llama_running") as load, \
             mock.patch.object(self.mgr, "get_vram", return_value=None), \
             mock.patch.object(app_mod, "stream_chat_completion", side_effect=stream) as completion:
            start = self.client.post(url, json=body)
            self.assertEqual(start.status_code, 200, start.text)
            events = parse_sse_events(self.client.get(f"/api/jobs/{start.json()['job_id']}/events").text)
        self.assertIn(("token", {"text": response}), events)
        self.assertEqual(events[-1][0], "done", events[-1])
        self.assertEqual(load.call_args.args[1:], (body["llm"], body["profile"]))
        return events[-1][1]["result"], [c.kwargs for c in completion.call_args_list]

    def test_review_writing_uses_session_and_matches_exact_occurrences(self):
        body = dict(script="# Main\nEase.\n\n[pause 2]\n  Ease.  \nWake up!\n", style="mantra", parts=["main"],
                    llm="gemma4", profile="background", session_rules=[
                        dict(id=str(uuid.uuid4()), kind="prefer", text="Use gentle rain")])
        first = dict(line=5, original="Ease.", category="phrasing", reason="Use a complete phrase.",
                     replacement="I feel at ease.")
        last = dict(line=6, original="Wake up!", category="ending", reason="There is no awakener.",
                    replacement="I rest here.")
        invalid = [dict(first, line=4, original="[pause 2]"), dict(first, line=1, original="# Main"),
                   dict(first, line=10), dict(first, line=2, original="Ease!"), dict(first, line=True),
                   dict(first, line=2, replacement="One\nTwo"), dict(first, line=2, replacement="[speed 1]"),
                   dict(first, line=2, replacement="Ease."), dict(first, line=2, replacement="# Notes")]
        for item in invalid:
            with self.assertRaises(ValueError):
                app_mod.script_review.read_result(json.dumps({"suggestions": [item]}), body["script"], None)
        response = json.dumps({"suggestions": [last, first, first, *invalid[:3]]})
        with mock.patch.object(self.mgr, "ensure_llama_running") as load, \
             mock.patch.object(self.mgr, "get_vram", return_value=None), \
             mock.patch.object(app_mod, "stream_chat_completion", return_value=(response, 10, 0.1)) as model:
            start = self.client.post("/api/scripts/review", json=body)
            self.assertEqual(start.status_code, 200, start.text)
            events = parse_sse_events(self.client.get(f"/api/jobs/{start.json()['job_id']}/events").text)
        self.assertEqual(events[-1], ("done", {"result": {"suggestions": [first, last], "skipped": 4}, "error": None}))
        self.assertFalse(any(t == "token" for t, _ in events))
        self.assertEqual(load.call_args.args[1:], ("gemma4", "background"))
        args = model.call_args.kwargs
        self.assertIn("Use gentle rain", args["system_prompt"])
        self.assertIn("first-person mantras", args["user_prompt"])
        self.assertIn("Omit the awakener", args["user_prompt"])
        self.assertIn("4: [pause 2]\n5: Ease.", args["user_prompt"])
        self.assertIn("suggestions", args["response_schema"]["properties"])

    def test_writing_review_regeneration_only_returns_target_line(self):
        item = dict(line=2, original="Breathe.", category="repetition", reason="Echoes the first line.",
                    replacement="Let the air out.")
        url = "/api/scripts/review"
        for script in ("  ", "# Main\n[pause 2]\n", "Breathe.\nChanged."):
            self.assertEqual(self.client.post(url, json=dict(script=script, regenerate=item)).status_code, 422)
        req = app_mod.ScriptReviewRequest(script="Breathe.\nBreathe.", regenerate=item)
        alternative = "Exhale gently."
        with mock.patch.object(self.mgr, "ensure_llama_running"), \
             mock.patch.object(self.mgr, "get_vram", return_value=None), \
             mock.patch.object(app_mod, "stream_chat_completion",
                               return_value=(json.dumps(dict(replacement=alternative)), 10, 0.1)) as model:
            job = self.mgr._acquire_job("generate")
            self.assertEqual(self.client.post(url, json=dict(script=req.script)).status_code, 409)
            self.mgr._run_generate(job, req)
            self.assertEqual(job.result["suggestions"], [dict(item, replacement=alternative)])
            self.assertIn(item["replacement"], model.call_args.kwargs["user_prompt"])
            self.assertEqual(list(model.call_args.kwargs["response_schema"]["properties"]), ["replacement"])
            job = self.mgr._acquire_job("generate")
            job.cancel_event.set()
            self.mgr._run_generate(job, req)
            self.assertEqual(job.status, "cancelled")
            self.assertIsNone(self.mgr.get_active_job())
        for response in ("{}", "invalid", json.dumps(dict(replacement=item["replacement"])),
                         json.dumps(dict(replacement="Two\nlines")), json.dumps(dict(replacement="[voice a]"))):
            with self.assertRaises(ValueError):
                app_mod.script_review.read_result(response, req.script, req.regenerate)
        self.assertEqual(app_mod.script_review.read_result('{"suggestions":[]}', req.script, None)["suggestions"], [])

    def test_expansion_targets_are_independent_of_duration_and_briefs(self):
        body = dict(prompt="Rain", llm="qwen4", profile="speed", length="long")
        for level, target in [("light", "4–6"), ("balanced", "8–12"), ("creative", "15–20")]:
            _, calls = self.writing_job("/api/prompts/develop", dict(body, expansion=level), "Rain.")
            self.assertIn(target, calls[0]["system_prompt"])
            self.assertIn("Limit each sentence to 12 words.", calls[0]["user_prompt"])
            self.assertEqual(calls[0]["max_tokens"], 1024)
        _, unlimited_calls = self.writing_job("/api/prompts/develop", dict(body, expansion="unlimited"), "Rain.")
        self.assertIn("no sentence or word limit", unlimited_calls[0]["system_prompt"])
        self.assertNotIn("Limit each sentence to 12 words.", unlimited_calls[0]["user_prompt"])
        self.assertIsNone(unlimited_calls[0]["max_tokens"])
        self.assertEqual(self.client.post("/api/prompts/develop", json=dict(body, expansion="huge")).status_code, 422)
        result, calls = self.writing_job("/api/prompts/develop", dict(body, mode="brief", expansion="unlimited"), "## Sections\n### Main\nRain.")
        self.assertTrue(result["structured"])
        self.assertNotIn("8–12", calls[0]["system_prompt"])
        self.assertNotIn("no sentence or word limit", calls[0]["system_prompt"])
        self.assertEqual(calls[0]["max_tokens"], 2048)

    def test_stream_chat_completion_omits_max_tokens_when_none(self):
        event = json.dumps({"choices": [{"delta": {"content": "Rain."}}]})
        body = f"data: {event}\n\ndata: [DONE]\n\n".encode("utf-8")
        captured: list[dict] = []

        def fake_post(url, json, stream, timeout):
            captured.append(json)
            resp = requests.Response()
            resp.status_code = 200
            resp.headers["Content-Type"] = "text/event-stream"
            resp.raw = io.BytesIO(body)
            return resp

        with mock.patch.object(requests, "post", side_effect=fake_post):
            text, _, _ = app_mod.stream_chat_completion("http://test", "sys", "usr", None, threading.Event(), lambda _: None)
            self.assertEqual(text, "Rain.")
            self.assertNotIn("max_tokens", captured[-1])
            text, _, _ = app_mod.stream_chat_completion("http://test", "sys", "usr", 1024, threading.Event(), lambda _: None)
            self.assertEqual(text, "Rain.")
            self.assertEqual(captured[-1]["max_tokens"], 1024)

    def test_profile_privacy_validation_and_persistence(self):
        url = "/api/writing-preferences"
        initial = self.client.get(url)
        self.assertEqual(initial.headers["cache-control"], "no-store")
        self.assertEqual(initial.json()["rules"], [])
        self.assertFalse(self.profile_path.exists())
        rule = dict(id=str(uuid.uuid4()), kind="avoid", text="Tin bells", match="exact")
        saved = self.client.put(url, json=dict(rules=[rule]))
        self.assertEqual(saved.status_code, 200)
        self.assertEqual(app_mod.prefs.PreferenceStore(self.profile_path).read().rules[0].text, "Tin bells")
        self.assertEqual(self.client.put(url, json=initial.json()).status_code, 409)
        for invalid in ([rule, dict(rule, id=str(uuid.uuid4()), text="TIN   bells")],
                        [dict(rule, text="   ")], [dict(rule, kind="prefer")]):
            self.assertEqual(self.client.put(url, json=dict(rules=invalid)).status_code, 422)
        for header in [{"host": "other.invalid"}, {"sec-fetch-site": "cross-site"}]:
            self.assertEqual(self.client.get(url, headers=header).status_code, 403)
        remote = TestClient(self.fastapi_app, base_url="http://127.0.0.1")
        self.assertEqual(remote.get(url).status_code, 403)
        self.assertEqual(remote.put(url, json=saved.json()).status_code, 403)
        with mock.patch.object(Path, "replace", side_effect=PermissionError()):
            self.assertEqual(self.client.put(url, json=dict(saved.json(), rules=[])).status_code, 409)
        self.assertEqual(self.client.get(url).json(), saved.json())
        self.assertEqual(list(self.profile_path.parent.iterdir()), [self.profile_path])
        self.profile_path.write_text("corrupt-private-data")
        for resp in (self.client.get(url), self.client.put(url, json=initial.json()),
                     self.client.post("/api/prompts/develop", json={"prompt": "Sunset"})):
            self.assertEqual(resp.status_code, 409)
            self.assertNotIn("corrupt-private-data", resp.text)
        self.assertEqual(self.profile_path.read_text(), "corrupt-private-data")

    def test_private_preferences_across_all_writing_paths(self):
        def rule(kind, text, **kwargs):
            return dict(id=str(uuid.uuid4()), kind=kind, text=text, **kwargs)

        rules = [rule("avoid", "Tin bells"), rule("prefer", "Quiet ripples"),
                 rule("avoid", "Bird song", match="exact"), rule("include", "Distant lights", enabled=False),
                 rule("avoid", "High cliffs")]
        temp = rule("include", "Low clouds")
        self.client.put("/api/writing-preferences", json={"rules": rules}).raise_for_status()
        body = dict(prompt="Rain", system_prompt="Format", directions="Quieter", llm="qwen4", profile="speed",
                    session_rules=[temp], paused_rules=[rules[-1]["id"]])
        brief = "## Sections\n### First\nWaves.\n### Second\nSand."
        for url, options in [
            ("/api/prompts/develop", {}), ("/api/scripts/revise", dict(script="Rain.")),
            ("/api/generate", {}), ("/api/generate", dict(length="short")),
            ("/api/generate", dict(mode="brief", prompt=brief)), ("/api/generate", dict(length="long")),
        ]:
            result, calls = self.writing_job(url, dict(body, **options), "Light rain.")
            if options.get("length") == "long":
                self.assertGreater(len(calls), 1)  # Planner and fallback sections.
            for call in calls:
                for entry in rules[:3] + [temp]:
                    self.assertIn(entry["text"], call["system_prompt"])
                    self.assertNotIn(entry["text"], call["user_prompt"])
                    self.assertNotIn(entry["text"], json.dumps(result))
                for entry in rules[3:]:
                    self.assertNotIn(entry["text"], call["system_prompt"])
        self.assertNotIn(temp["text"], self.profile_path.read_text())
        self.assertNotIn(temp["text"], app_mod.GenerateRequest(**body).model_dump_json())
        with tempfile.TemporaryDirectory() as td, mock.patch.object(app_mod, "SCRIPTS_DIR", Path(td)), \
                mock.patch.object(app_mod, "SAVED_PROMPTS_DIR", Path(td)):
            self.client.post("/api/scripts/save", json=dict(filename="draft", script="Rain.", original_prompt=body)).raise_for_status()
            self.client.post("/api/prompts/save", json=dict(body, name="notes")).raise_for_status()
            files = list(Path(td).glob("*.json"))
            self.assertEqual(len(files), 2)
            for path in files:
                for entry in rules + [temp]:
                    self.assertNotIn(entry["text"], path.read_text())

    def test_develop_notes_without_script_instructions_or_lint(self):
        body = dict(prompt="Rain on a roof", directions="Use a gentle rhythm", style="mantra",
                    llm="gemma4", profile="background", no_intro_outro=True)
        draft = "Develop 3 scenes around the rhythm of the rain."
        result, calls = self.writing_job("/api/prompts/develop", body, draft)
        self.assertEqual(result["prompt"], draft)
        self.assertNotIn("script", result)
        self.assertIn("writing prompt", calls[0]["system_prompt"])
        self.assertIn("8–12", calls[0]["system_prompt"])
        self.assertIn("Never address the listener", calls[0]["user_prompt"])
        self.assertFalse(result["structured"])
        for item in (body["prompt"], body["directions"], "mantra", "Omit the intro"):
            self.assertIn(item, calls[0]["user_prompt"])

    def test_script_revision_keeps_source_out_of_brief_parser(self):
        body = dict(script="## Start\nOld line.\n## End\nKeep this.", directions="Change only the start.",
                    system_prompt="My format", llm="qwen4", profile="speed", length="long")
        result, calls = self.writing_job("/api/scripts/revise", body, "Take 1 breath.\nKeep this.")
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["system_prompt"], body["system_prompt"])
        self.assertIn(body["script"], calls[0]["user_prompt"])
        self.assertIn(body["directions"], calls[0]["user_prompt"])
        self.assertIn("one breath", result["script"])
        self.assertEqual(result["mode_used"], "revision")
        for key in ("directions", "script"):
            self.assertEqual(self.client.post("/api/scripts/revise", json={**body, key: "  "}).status_code, 422)

    def test_development_preserves_brief_format_and_rejects_invalid_drafts(self):
        body = dict(prompt="## Sections\n### Opening\nWind.", llm="qwen4", profile="balanced")
        draft = "## Sections\n### Opening\nWind in the trees."
        result, calls = self.writing_job("/api/prompts/develop", body, draft)
        self.assertIn("Markdown brief", calls[0]["system_prompt"])
        self.assertEqual(result["prompt"], draft)
        with mock.patch.object(self.mgr, "ensure_llama_running"), \
             mock.patch.object(self.mgr, "get_vram", return_value=None), \
             mock.patch.object(app_mod, "stream_chat_completion", return_value=("No sections", 1, 0.1)):
            job = self.mgr._acquire_job("generate")
            self.mgr._run_generate(job, app_mod.DevelopPromptRequest(**body))
            self.assertEqual(job.status, "error")
            self.assertIn("invalid Markdown brief", job.error)
            self.assertIsNone(self.mgr.get_active_job())

    def test_cancel_revision_does_not_finish_with_a_partial_draft(self):
        def cancel(**kwargs):
            kwargs["on_token"]("Partial")
            self.mgr.cancel_job(job.id)
            return "Partial", 1, 0.1

        with mock.patch.object(self.mgr, "ensure_llama_running"), \
             mock.patch.object(self.mgr, "get_vram", return_value=None), \
             mock.patch.object(app_mod, "stream_chat_completion", side_effect=cancel):
            job = self.mgr._acquire_job("generate")
            req = app_mod.ReviseScriptRequest(script="Old.", directions="Change.", system_prompt="Format")
            self.mgr._run_generate(job, req)
            self.assertEqual(job.status, "cancelled")
            self.assertIsNone(job.result)
            self.assertIsNone(self.mgr.get_active_job())

    def test_directions_reach_all_sections_without_becoming_a_section(self):
        body = dict(prompt="## Sections\n### First\nWaves.\n### Second\nSand.", mode="brief",
                    directions="## New idea\nUse moonlight", system_prompt="Format", llm="qwen4", profile="speed")
        result, calls = self.writing_job("/api/generate", body, "Look at the moon.")
        self.assertEqual(len(calls), 2)
        self.assertEqual(result["mode_used"], "brief")
        for call in calls:
            self.assertIn(body["directions"], call["user_prompt"])

    def test_generate_short_and_long_chain_mode_routing(self) -> None:
        captured_calls: list[dict] = []

        def fake_stream(base_url, system_prompt, user_prompt, max_tokens, cancel_event, on_token, enable_thinking=False, temperature=None):
            captured_calls.append({"system_prompt": system_prompt, "user_prompt": user_prompt, "max_tokens": max_tokens, "temperature": temperature})
            if "structured hypnosis session planner" in system_prompt:
                plan = (
                    "# Session Brief: Chain Identity\n\n"
                    "## Sections\n\n"
                    "### identity wave one\n"
                    "- Target words: 280\n"
                    "- Instructions: First wave.\n\n"
                    "### identity wave two\n"
                    "- Target words: 290\n"
                    "- Instructions: Second wave.\n\n"
                    "### identity wave three\n"
                    "- Target words: 290\n"
                    "- Instructions: Third wave.\n\n"
                    "### closing\n"
                    "- Target words: 150\n"
                    "- Instructions: Accidental closing to test filtering.\n"
                )
                return plan, 1, 0.1
            sec_text = "[style: Clear, friendly voice with a relaxed pace.]\n[speed 0.85]\nYou are calm and focused.\n[pause 1.5]\n"
            on_token(sec_text)
            return sec_text, 1, 0.1

        with mock.patch.object(self.mgr, "ensure_llama_running", return_value=None), \
             mock.patch.object(self.mgr, "get_vram", return_value=None), \
             mock.patch.object(app_mod, "stream_chat_completion", side_effect=fake_stream):
            # 1) Short freeform with no_intro_outro
            r_short = self.client.post(
                "/api/generate",
                json={
                    "prompt": "Define me as calm and open.",
                    "system_prompt": "IDENTITY SYSTEM PROMPT",
                    "style": "identity",
                    "mode": "auto",
                    "max_tokens": 1536,
                    "no_intro_outro": True,
                    "auto_lint": True,
                },
            )
            self.assertEqual(r_short.status_code, 200)
            short_events = parse_sse_events(self.client.get(f"/api/jobs/{r_short.json()['job_id']}/events").text)
            short_done = [d for t, d in short_events if t == "done"][0]["result"]
            self.assertEqual(short_done["length_used"], "short")
            self.assertTrue(short_done["no_intro_outro"])
            self.assertEqual(len(captured_calls), 1)
            self.assertIn("240 spoken words", captured_calls[0]["user_prompt"])
            self.assertIn("Seamless chain mode", captured_calls[0]["user_prompt"])

            # 2) Long freeform with no_intro_outro: triggers planner + filtered core sections
            captured_calls.clear()
            r_long = self.client.post(
                "/api/generate",
                json={
                    "prompt": "Define me as calm and open.",
                    "system_prompt": "IDENTITY SYSTEM PROMPT",
                    "style": "identity",
                    "mode": "auto",
                    "max_tokens": 5120,
                    "directions": "Use a garden setting.",
                    "no_intro_outro": True,
                    "auto_lint": True,
                },
            )
            self.assertEqual(r_long.status_code, 200)
            long_events = parse_sse_events(self.client.get(f"/api/jobs/{r_long.json()['job_id']}/events").text)
            long_done = [d for t, d in long_events if t == "done"][0]["result"]
            self.assertEqual(long_done["mode_used"], "freeform")
            self.assertEqual(long_done["length_used"], "long")
            # 1 planner call + 3 core sections (the accidental ### closing was stripped!)
            self.assertEqual(len(captured_calls), 4)
            for call in captured_calls:
                self.assertIn("Use a garden setting.", call["user_prompt"])
            for section_call in captured_calls[1:]:
                self.assertEqual(section_call["system_prompt"], "IDENTITY SYSTEM PROMPT")
                self.assertIn("Seamless chain mode", section_call["user_prompt"])
            self.assertNotIn("# closing", long_done["script"].lower())

            # 3) Extended (~25–30 min) freeform: planner gets 2048 tokens; under-sized plan falls back to 10-section template
            captured_calls.clear()
            r_ext = self.client.post(
                "/api/generate",
                json={
                    "prompt": "Guide a deep evening forest walk.",
                    "system_prompt": "CLASSIC SYSTEM PROMPT",
                    "style": "classic",
                    "mode": "auto",
                    "max_tokens": 12288,
                    "auto_lint": True,
                },
            )
            self.assertEqual(r_ext.status_code, 200)
            ext_events = parse_sse_events(self.client.get(f"/api/jobs/{r_ext.json()['job_id']}/events").text)
            ext_done = [d for t, d in ext_events if t == "done"][0]["result"]
            self.assertEqual(ext_done["mode_used"], "freeform")
            self.assertEqual(ext_done["length_used"], "extended")
            self.assertEqual(captured_calls[0]["max_tokens"], 2048)
            self.assertIn("2,900 spoken words", captured_calls[0]["user_prompt"])
            # Mock planner returned only 4 sections (< 6), so fallback 10-section extended brief ran
            self.assertEqual(len(captured_calls), 11)

            # 4) Extended prompt saves and loads with max_tokens=12288 and length='extended'
            with tempfile.TemporaryDirectory() as td, mock.patch.object(app_mod, "SAVED_PROMPTS_DIR", Path(td)):
                r_save = self.client.post(
                    "/api/prompts/save",
                    json={
                        "name": "deep_forest",
                        "prompt": "Guide a deep evening forest walk.",
                        "style": "classic",
                        "mode": "freeform",
                        "max_tokens": 12288,
                        "length": "extended",
                    },
                )
                self.assertEqual(r_save.status_code, 200)
                self.assertEqual(r_save.json()["max_tokens"], 12288)
                self.assertEqual(r_save.json()["length"], "extended")
                loaded = self.client.get("/api/prompts/deep_forest.json").json()
                self.assertEqual(loaded["max_tokens"], 12288)
                self.assertEqual(loaded["length"], "extended")

    def test_render_rejects_wrong_engine_voice(self) -> None:
        resp = self.client.post(
            "/api/render",
            json={
                "script": "[style: Speak softly.]\n[speed 0.9]\nBreathe in slowly.\n",
                "output_dir": str(ROOT / "output"),
                "filename": "test_out",
                "voice": "builtin",
            },
        )
        self.assertEqual(resp.status_code, 400)
        self.assertIn("Unsupported voice", resp.json()["detail"])

    def test_render_stops_llm_passes_options_and_serves_mp3(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td) / "custom_out"
            scripts_dir = Path(td) / "scripts"
            scripts_dir.mkdir()
            captured_cmd: list[str] = []

            class FakeProc:
                def __init__(self, cmd):
                    captured_cmd.extend(cmd)
                    out_idx = cmd.index("-o") + 1
                    mp3_path = Path(cmd[out_idx])
                    mp3_path.parent.mkdir(parents=True, exist_ok=True)
                    # Minimal synthetic MP3 bytes for testing HTTP playback
                    mp3_path.write_bytes(b"ID3\x03\x00\x00\x00\x00\x00\x00FAKE_MP3_DATA")
                    self.stdout = iter([
                        "Script: my_calm.txt | 2 spoken line(s) | 0 cached, 2 to synthesize | time-stretch: ffmpeg-rubberband\n",
                        "Loading TTS model Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice onto cuda:0...\n",
                        "  [TTS 1] line 3: 1.20s (vivian, speed=0.9) \"Breathe in.\"\n",
                        "  [TTS 2] line 4: 1.30s (vivian, speed=0.9) \"Breathe out.\"\n",
                        "Applying light vocal reverb...\n",
                        "Mixing binaural background bed (beat=6.0 Hz, level=-24.0 dB)...\n",
                        "Normalizing to -16 LUFS and exporting ...\n",
                    ])

                def poll(self):
                    return 0

                def wait(self, timeout=None):
                    return 0

            with mock.patch.object(app_mod, "SCRIPTS_DIR", scripts_dir), \
                 mock.patch.object(self.mgr, "is_llm_running", return_value=True), \
                 mock.patch.object(self.mgr, "stop_llama", return_value={"used_mib": 500, "total_mib": 24576, "free_mib": 24076}) as mock_stop, \
                 mock.patch.object(self.mgr, "get_vram", return_value={"used_mib": 500, "total_mib": 24576, "free_mib": 24076}), \
                 mock.patch("render.all_cached", return_value=False), \
                 mock.patch.object(self.mgr.speech, "run", side_effect=lambda py, engine, cmd, job: FakeProc(cmd).stdout):

                r_start = self.client.post(
                    "/api/render",
                    json={
                        "script": "# test\n[style: Soft whisper.]\n[speed 0.9]\nBreathe in.\nBreathe out.\n",
                        "output_dir": str(out_dir),
                        "filename": "my_calm",
                        "voice": "vivian",
                        "auto_lint": True,
                        "reverb": True,
                        "bed": "binaural",
                        "beat_hz": 5.5,
                        "bed_db": -22.0,
                        "line_gap": 0.7,
                        "para_gap": 1.5,
                    },
                )
                self.assertEqual(r_start.status_code, 200)
                job_id = r_start.json()["job_id"]

                r_sse = self.client.get(f"/api/jobs/{job_id}/events")
                self.assertEqual(r_sse.status_code, 200)
                events = parse_sse_events(r_sse.text)

                mock_stop.assert_called_once()
                done_events = [d for t, d in events if t == "done"]
                self.assertEqual(len(done_events), 1)
                result = done_events[0]["result"]
                self.assertEqual(result["filename"], "my_calm.mp3")
                self.assertEqual(Path(result["output_dir"]).resolve(), out_dir.resolve())
                self.assertIn("--reverb", captured_cmd)
                self.assertIn("vivian", captured_cmd)
                self.assertIn("binaural", captured_cmd)

                # Verify built-in audio player endpoint serves the rendered MP3
                r_audio = self.client.get(result["audio_url"])
                self.assertEqual(r_audio.status_code, 200)
                self.assertEqual(r_audio.headers["content-type"], "audio/mpeg")
                self.assertIn(b"FAKE_MP3_DATA", r_audio.content)

    def test_render_uses_persisted_default_voice_when_omitted(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td) / "out"
            scripts_dir = Path(td) / "scripts"
            scripts_dir.mkdir()
            settings_path = Path(td) / "studio_settings.json"
            captured_cmd: list[str] = []

            class FakeProc:
                def __init__(self, cmd):
                    captured_cmd.extend(cmd)
                    out_idx = cmd.index("-o") + 1
                    mp3_path = Path(cmd[out_idx])
                    mp3_path.parent.mkdir(parents=True, exist_ok=True)
                    mp3_path.write_bytes(b"ID3\x03\x00\x00\x00\x00\x00\x00DEFAULT_VOICE_MP3")
                    self.stdout = iter(["Normalizing to -16 LUFS and exporting ...\n"])

                def poll(self):
                    return 0

                def wait(self, timeout=None):
                    return 0

            with mock.patch.object(app_mod, "SETTINGS_PATH", settings_path), \
                 mock.patch.object(app_mod, "SCRIPTS_DIR", scripts_dir), \
                 mock.patch.object(self.mgr, "is_llm_running", return_value=False), \
                 mock.patch.object(self.mgr, "get_vram", return_value=None), \
                 mock.patch("render.all_cached", return_value=False), \
                 mock.patch.object(self.mgr.speech, "run", side_effect=lambda py, engine, cmd, job: FakeProc(cmd).stdout):
                r_def = self.client.put("/api/voices/default", json={"voice": "sohee"})
                self.assertEqual(r_def.status_code, 200)

                r_start = self.client.post(
                    "/api/render",
                    json={
                        "script": "[style: Soft.]\n[speed 0.9]\nBreathe in calmly.\n",
                        "output_dir": str(out_dir),
                        "filename": "default_test",
                    },
                )
                self.assertEqual(r_start.status_code, 200)
                job_id = r_start.json()["job_id"]
                r_sse = self.client.get(f"/api/jobs/{job_id}/events")
                events = parse_sse_events(r_sse.text)
                done_events = [d for t, d in events if t == "done"]
                self.assertEqual(len(done_events), 1)
                self.assertEqual(done_events[0]["result"]["voice"], "sohee")
                self.assertIn("sohee", captured_cmd)

    def test_audio_options_preview_endpoint_validates_and_streams_wav(self) -> None:
        import soundfile as sf

        # Empty selection rejected with 400
        r_empty = self.client.post("/api/audio-options/preview", json={"bed": "none", "binaural": False, "pulse": False})
        self.assertEqual(r_empty.status_code, 400)

        # Invalid parameters rejected with 422
        for bad in (
            {"binaural": True, "binaural_beat_hz": 0.1},
            {"binaural": True, "binaural_carrier_hz": 50},
            {"binaural": True, "binaural_db": -5},
            {"pulse": True, "pulse_rate_hz": 50},
            {"pulse": True, "pulse_carrier_hz": 40},
            {"pulse": True, "pulse_depth": 0.1},
            {"pulse": True, "pulse_shape": "square"},
            {"pulse": True, "pulse_db": -50},
            {"binaural": True, "duration_s": 1.0},
        ):
            self.assertEqual(self.client.post("/api/audio-options/preview", json=bad).status_code, 422, bad)

        # Valid combined preview returns stereo 24 kHz WAV
        r_ok = self.client.post(
            "/api/audio-options/preview",
            json={
                "bed": "pink",
                "bed_db": -28,
                "binaural": True,
                "binaural_beat_hz": 7.5,
                "binaural_carrier_hz": 190,
                "binaural_db": -20,
                "pulse": True,
                "pulse_rate_hz": 1.5,
                "pulse_carrier_hz": 100,
                "pulse_depth": 0.85,
                "pulse_shape": "thump",
                "pulse_db": -22,
                "duration_s": 2.0,
            },
        )
        self.assertEqual(r_ok.status_code, 200)
        self.assertEqual(r_ok.headers["content-type"], "audio/wav")
        self.assertEqual(r_ok.headers["cache-control"], "no-store")
        wav, sr = sf.read(io.BytesIO(r_ok.content), dtype="float32")
        self.assertEqual(sr, 24000)
        self.assertEqual(wav.shape, (48000, 2))
        self.assertGreater(float(abs(wav).max()), 0.02)

    def test_temperature_payload_forwarding_in_studio_and_cli(self) -> None:
        event = json.dumps({"choices": [{"delta": {"content": "Soft rain."}}]})
        body = f"data: {event}\n\ndata: [DONE]\n\n".encode("utf-8")
        captured: list[dict] = []

        def fake_post(url, json, stream, timeout):
            captured.append(json)
            resp = requests.Response()
            resp.status_code = 200
            resp.headers["Content-Type"] = "text/event-stream"
            resp.raw = io.BytesIO(body)
            return resp

        with mock.patch.object(requests, "post", side_effect=fake_post):
            app_mod.stream_chat_completion("http://test", "sys", "usr", 256, threading.Event(), lambda _: None)
            self.assertEqual(captured[-1]["temperature"], 1.0)

            app_mod.stream_chat_completion("http://test", "sys", "usr", 256, threading.Event(), lambda _: None, temperature=1.35)
            self.assertEqual(captured[-1]["temperature"], 1.35)

            gen_mod.stream_section("http://test", "sys", "usr", 256, temperature=0.45)
            self.assertEqual(captured[-1]["temperature"], 0.45)

    def test_set_persist_and_reset_default_temperatures(self) -> None:
        with mock.patch.object(self.mgr, "get_vram", return_value=None), \
             mock.patch.object(self.mgr, "is_llm_running", return_value=False):
            # Initial built-in defaults
            r_init = self.client.get("/api/status")
            self.assertEqual(r_init.status_code, 200)
            init_data = r_init.json()
            self.assertEqual(init_data["default_temperatures"], {"develop": 1.0, "generate": 1.0})
            self.assertEqual(init_data["saved_temperatures"], {"develop": None, "generate": None})
            self.assertEqual(init_data["temperature_limits"]["min"], 0.0)
            self.assertEqual(init_data["temperature_limits"]["max"], 2.0)

            # Validation rejects out-of-range values and unknown targets
            for bad in (
                {"target": "develop", "temperature": -0.05},
                {"target": "generate", "temperature": 2.05},
                {"target": "other", "temperature": 1.1},
            ):
                self.assertEqual(self.client.put("/api/temperature/default", json=bad).status_code, 422, bad)

            # Persist distinct defaults for develop and generate
            r_dev = self.client.put("/api/temperature/default", json={"target": "develop", "temperature": 1.35})
            self.assertEqual(r_dev.status_code, 200)
            self.assertEqual(r_dev.json()["default_temperatures"], {"develop": 1.35, "generate": 1.0})
            self.assertEqual(r_dev.json()["saved_temperatures"], {"develop": 1.35, "generate": None})

            r_gen = self.client.put("/api/temperature/default", json={"target": "generate", "temperature": 1.15})
            self.assertEqual(r_gen.status_code, 200)
            self.assertEqual(r_gen.json()["default_temperatures"], {"develop": 1.35, "generate": 1.15})
            self.assertEqual(r_gen.json()["saved_temperatures"], {"develop": 1.35, "generate": 1.15})

            # Visible to a fresh app instance reading studio_settings.json
            self.assertTrue(self.settings_path.is_file())
            fresh_mgr = app_mod.PipelineManager(llm_port=18080)
            fresh_client = TestClient(app_mod.create_app(fresh_mgr), base_url="http://127.0.0.1")
            with mock.patch.object(fresh_mgr, "get_vram", return_value=None), \
                 mock.patch.object(fresh_mgr, "is_llm_running", return_value=False):
                r_fresh = fresh_client.get("/api/status")
            self.assertEqual(r_fresh.status_code, 200)
            self.assertEqual(r_fresh.json()["default_temperatures"], {"develop": 1.35, "generate": 1.15})
            self.assertEqual(r_fresh.json()["saved_temperatures"], {"develop": 1.35, "generate": 1.15})

            # Reset one target back to built-in 1.0 without affecting the other
            r_del = self.client.delete("/api/temperature/default/develop")
            self.assertEqual(r_del.status_code, 200)
            self.assertEqual(r_del.json()["default_temperatures"], {"develop": 1.0, "generate": 1.15})
            self.assertEqual(r_del.json()["saved_temperatures"], {"develop": None, "generate": 1.15})

    def test_temperature_reaches_develop_generate_and_revise_with_default_fallback(self) -> None:
        # Save distinct defaults for prompt developing vs script generation
        self.client.put("/api/temperature/default", json={"target": "develop", "temperature": 1.3}).raise_for_status()
        self.client.put("/api/temperature/default", json={"target": "generate", "temperature": 1.15}).raise_for_status()

        base = dict(prompt="Rain on leaves", system_prompt="Format", llm="qwen4", profile="speed")

        # Validation rejects invalid temperatures on writing endpoints
        for url, payload in (
            ("/api/prompts/develop", {**base, "temperature": 2.5}),
            ("/api/generate", {**base, "temperature": -0.1}),
            ("/api/scripts/revise", {**base, "script": "Calm.", "directions": "Softer", "temperature": 3.0}),
        ):
            self.assertEqual(self.client.post(url, json=payload).status_code, 422)

        # 1) Omitting temperature falls back to persisted default per workflow
        dev_res, dev_calls = self.writing_job("/api/prompts/develop", base, "Describe soft rain.")
        self.assertEqual(dev_res["temperature"], 1.3)
        self.assertEqual([c["temperature"] for c in dev_calls], [1.3])

        gen_res, gen_calls = self.writing_job("/api/generate", base, "# main\nSoft rain.")
        self.assertEqual(gen_res["temperature"], 1.15)
        self.assertEqual([c["temperature"] for c in gen_calls], [1.15])

        rev_res, rev_calls = self.writing_job(
            "/api/scripts/revise",
            {**base, "script": "# main\nOld line.", "directions": "Make it warmer."},
            "# main\nWarm rain.",
        )
        self.assertEqual(rev_res["temperature"], 1.15)
        self.assertEqual([c["temperature"] for c in rev_calls], [1.15])

        # 2) Explicit temperature overrides persisted default across freeform, brief, and long multi-section runs
        dev_override, dev_override_calls = self.writing_job(
            "/api/prompts/develop", {**base, "temperature": 1.45}, "Describe vivid rain."
        )
        self.assertEqual(dev_override["temperature"], 1.45)
        self.assertEqual([c["temperature"] for c in dev_override_calls], [1.45])

        brief = "## Sections\n### First\nWaves.\n### Second\nSand."
        brief_res, brief_calls = self.writing_job(
            "/api/generate", {**base, "mode": "brief", "prompt": brief, "temperature": 0.75}, "Gentle waves."
        )
        self.assertEqual(brief_res["temperature"], 0.75)
        self.assertEqual([c["temperature"] for c in brief_calls], [0.75, 0.75])

        long_res, long_calls = self.writing_job(
            "/api/generate", {**base, "length": "long", "temperature": 1.25}, "Gentle rain."
        )
        self.assertEqual(long_res["temperature"], 1.25)
        self.assertGreater(len(long_calls), 1)
        self.assertTrue(all(c["temperature"] == 1.25 for c in long_calls))


if __name__ == "__main__":
    unittest.main(verbosity=2)
