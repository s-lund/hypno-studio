"""Audio review and revision tests with isolated caches and synthetic speech."""
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from fastapi.testclient import TestClient

import app
import audio_review
import render
import rescripting
import speech_worker
import vocal_echo


class QualityChecks(unittest.TestCase):
    def test_change_counts_keep_moves_and_pair_edits_between_adjacent_matches(self):
        old = [f"line {i}" for i in range(147)]
        new = old.copy()
        del new[100]
        new[80:80] = ["added", "another"]
        new[45:48] = ["one", "two", "three"]
        new.insert(0, new.pop())
        def source(lines):
            return "\n".join(lines), list(range(1, len(lines) + 1))

        matches, counts = app.align_recordings(old, new, old_source=source(old), new_source=source(new))
        self.assertEqual(counts, {"unchanged": 143, "modified": 3, "added": 2, "removed": 1})
        self.assertEqual(matches[1], 147)
        self.assertEqual(len(set(matches.values())), 143)
        self.assertTrue(all(new[i - 1] == old[j - 1] for i, j in matches.items()))

    def test_echo_preserves_source_and_fades_at_exact_intervals(self):
        source = np.array([0.5, 0], np.float32)
        actual = vocal_echo.Echo(40, -20, 3).apply(source, 1000)
        expected = np.zeros(122, np.float32)
        expected[::40] = [0.5, 0.05, 0.025, 0.0125]
        np.testing.assert_allclose(actual, expected)
        np.testing.assert_array_equal(source, [0.5, 0])
        loud = vocal_echo.Echo(40, -6, 6).apply(-np.ones(300, np.float32), 1000)
        self.assertAlmostEqual(float(np.abs(loud).max()), 0.98)

    def test_words(self):
        check = audio_review.word_issues
        self.assertFalse(check("It's a beautiful day.", "IT’S a beautiful day!"))
        self.assertIn("missing", check("It's a beautiful day", "It's a day")[0])
        self.assertIn("repeated", check("Breathe in", "Breathe in in")[0])
        self.assertTrue(check("Clouds", "Plows"))
        self.assertTrue(check("Softly", ""))

    def test_words_normalizes_contractions_numbers_compounds_and_spelling(self):
        check = audio_review.word_issues
        # Contractions vs expanded forms
        self.assertEqual(check("You're safe and you can't hurry.", "You are safe and you cannot hurry."), [])
        self.assertEqual(check("It's okay, let's breathe.", "It is ok, let us breathe."), [])
        self.assertEqual(check("We'll rest because I've settled in.", "We will rest because I have settled in."), [])
        # Numbers & ordinals: digits vs spelled out
        self.assertEqual(check("Count from five down to one.", "Count from 5 down to 1."), [])
        self.assertEqual(check("On the third breath, count twenty-one.", "On the 3rd breath, count 21."), [])
        self.assertEqual(check("One hundred calm moments.", "100 calm moments."), [])
        # Compound word boundaries & US/UK spelling equivalents
        self.assertEqual(check("Drift into an alright calm.", "Drift in to an all right calm."), [])
        self.assertEqual(check("Visualise grey clouds towards the centre.", "Visualize gray clouds toward the center."), [])
        # Genuine discrepancies still flag
        self.assertEqual(check("Count from five down to one.", "Count from 4 down to 1."), ["Possible wording change"])
        self.assertEqual(check("Drift deeply into calm.", "Drift into calm."), ["Possibly missing words"])
        self.assertEqual(check("You're calm.", "You are very calm."), ["Possible extra or repeated words"])

    def test_audio_signals(self):
        def check(samples, text="Simple test", speed=1):
            return " ".join(audio_review.signal_issues(samples, 1000, text, speed))
        self.assertIn("silent", check(np.zeros(500)))
        self.assertIn("clipping", check(np.ones(500)))
        self.assertIn("silence", check(np.r_[np.full(200, 0.1), np.zeros(1800), np.full(200, 0.1)]))
        self.assertIn("fast", check(np.full(500, 0.1), "One two three four five"))
        self.assertEqual(check(np.full(1500, 0.1)), "")
        # Slow hypnotic phrasing (~32 wpm), single-word 0.25s clip, and 1.6s mid-line breath should not false-flag.
        self.assertEqual(check(np.full(7500, 0.1), "Drift gently down now"), "")
        self.assertEqual(check(np.full(250, 0.1), "Now."), "")
        self.assertEqual(check(np.r_[np.full(200, 0.1), np.zeros(1600), np.full(200, 0.1)]), "")
        # Extreme slowness (<25 wpm) and very truncated clips (<0.2s) still flag.
        self.assertIn("slow", check(np.full(11000, 0.1), "Drift gently down now"))
        self.assertIn("short", check(np.full(150, 0.1), "Now."))

    def test_cuda_failure_retries_on_cpu_and_keeps_transcript(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp) / "cache" / "reviews"
            reviewer = audio_review.Reviewer(directory, directory, True, prefer_cuda=True)
            record = {"text": "Breathe in", "speed": 1}
            audio = np.full(24000, 0.1, dtype=np.float32)
            with patch.object(reviewer, "_transcribe", side_effect=[RuntimeError("GPU full"), "Breathe in"]) as check:
                reviewer.inspect(record, audio, 24000)
                self.assertFalse(reviewer.prefer_cuda)
                reviewer.inspect(record, audio, 24000)
                self.assertEqual(check.call_count, 2)
                self.assertFalse(record["issues"])
                self.assertEqual(record["transcript"], "Breathe in")

    def test_transcript_reuse_and_local_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            audio = np.full(24000, 0.1, dtype=np.float32)
            record = {"text": "Breathe in", "speed": 1}
            reviewer = audio_review.Reviewer(directory, directory, True)
            with patch.object(reviewer, "_transcribe", return_value="Breathe in.") as transcribe:
                reviewer.inspect(record, audio, 24000)
                self.assertFalse(record["issues"])
                record["text"] = "Breathe out"
                reviewer.inspect(record, audio, 24000)
                self.assertTrue(record["issues"])
                transcribe.assert_called_once()
            with patch.object(reviewer, "_transcribe", side_effect=RuntimeError("offline")):
                reviewer.inspect(record, -audio, 24000)
                self.assertIsNone(record["transcript"])
                self.assertIn("Whisper", reviewer.warning)
                self.assertTrue((directory / (record["clip"] + ".wav")).is_file())


class ReviewWorkflow(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.manager = app.PipelineManager()
        self.enterContext(patch.object(app.builder, "ROOT", self.root / "sessions"))
        self.enterContext(patch.object(app, "SCRIPTS_DIR", self.root / "scripts"))
        self.enterContext(patch.object(app, "SAVED_REVIEWS_DIR", self.root / "reviews"))
        self.enterContext(patch.object(render, "CACHE_DIR", self.root / "cache"))
        self.enterContext(patch.object(self.manager, "is_llm_running", return_value=False))
        self.enterContext(patch.object(self.manager, "get_vram", return_value=None))
        self.enterContext(patch.object(render, "find_ffmpeg", return_value="ffmpeg"))
        self.enterContext(patch.object(render, "ffmpeg_has_rubberband", return_value=False))
        self.enterContext(patch.object(render, "time_stretch", side_effect=lambda a, *args: (a, "fake")))
        self.enterContext(patch.object(render, "export_normalized", side_effect=self.export))
        self.enterContext(patch.object(render, "synthesize_missing", side_effect=self.synthesize))
        self.enterContext(patch.object(speech_worker.SpeechWorker, "run", side_effect=self.worker))
        self.client = self.enterContext(TestClient(app.create_app(self.manager)))
        self.calls = []
        self.commands = []

    def export(self, audio, sr, mp3_path, **kwargs):
        mp3_path.write_bytes(audio.tobytes())
        if kwargs.get("flac_path"):
            kwargs["flac_path"].write_bytes(b"lossless")

    def synthesize(self, lines, keys, missing, *args, on_cached, **kwargs):
        for i in missing:
            self.calls.append(lines[i])
            audio = np.full(24000, len(self.calls) / 10, dtype=np.float32)
            render.sf.write(render.CACHE_DIR / (keys[i] + ".wav"), audio, 24000)
            on_cached(keys[i])
        return 1, []

    def worker(self, python, engine, args, job):
        self.commands.append(args)
        with patch("builtins.print"):
            if render.main(args):
                raise RuntimeError("Render failed")
        return iter(())

    def run_job(self, url, **data):
        response = self.client.post(url, json=data)
        self.assertEqual(response.status_code, 200, response.text)
        job = self.manager.get_job(response.json()["job_id"])
        deadline = time.monotonic() + 10
        while job.status == "running" and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(job.status, "done", job.error)
        return job.result

    def initial(self):
        return self.run_job("/api/render", script=(
            "[voice ryan]\n[style: Gently.]\n[speed 0.9]\nClouds.\n[pause 2]\nClouds.\n\nBlue sky."
        ), output_dir=str(self.root), filename="test", review="quick", auto_lint=False)

    def test_rescripting_jumps_follow_actual_mix_with_and_without_saved_review(self):
        plan = rescripting.Plan(feeling="urgency", first="I pause.")
        script, _ = rescripting.compose(plan, ["main"], "Imagine you pause.")
        plain = self.run_job("/api/render", script=script, output_dir=str(self.root), filename="plain", review="off")
        reviewed = self.run_job("/api/render", script=script, output_dir=str(self.root), filename="review", review="quick")
        review = reviewed["review"]
        expected = {key: next(row["start_s"] for row in review["lines"] if row["text"].startswith(prefix))
                    for key, prefix in (("imagine", "Imagine you"), ("return", "Let the exercise"))}
        self.assertEqual(plain["playback"], expected)
        self.assertEqual(reviewed["playback"], expected)
        reopened = self.client.get("/api/reviews/" + review["id"]).json()
        self.assertEqual(reopened["playback"], expected)

    def test_session_preserves_selected_takes_and_independent_dry_recordings(self):
        review = self.initial()["review"]
        url = "/api/reviews/" + review["id"]
        take = self.run_job(url, action="retake", lines=[2])["review"]["lines"][0]
        self.assertEqual(self.client.put(url + "/selection", json={"line": 2, "take": take["take"]}).status_code, 200)
        saved = self.run_job("/api/builder/sections", review_id=review["id"], name="Clouds", kind="main")["section"]
        self.assertIn("--cache-only", self.commands[-1])
        self.assertAlmostEqual(saved["duration"], 6.2)
        self.assertEqual(self.client.get("/api/builder/sections/" + saved["id"]).headers["content-type"], "audio/wav")
        # A later review change and cache eviction must leave the saved recording intact.
        self.client.put(url + "/selection", json={"line": 2, "take": ""})
        for path in render.CACHE_DIR.glob("*.wav"):
            path.unlink()
        intro = self.run_job("/api/builder/sections", name="Start", kind="induction", editor={
            "filename": "unused", "script": "Begin.", "bed": "pink", "echo": True, "export_flac": True,
        })["section"]
        self.assertEqual(intro["duration"], 1)
        self.assertEqual(len(self.calls), 4)
        project = dict(name="Session", entries=[
            {"section": intro["id"], "pause": 0.3}, {"section": saved["id"], "repeats": 2, "repeat_pause": 0.7}
        ], output_dir=str(self.root), export_flac=True)
        response = self.client.post("/api/builder/projects", json=project)
        self.assertEqual(response.status_code, 200, response.text)
        listing = self.client.get("/api/builder").json()
        self.assertEqual(len(listing["sections"]), 2)
        restored = listing["projects"][0]
        self.assertEqual(restored, response.json())
        self.assertEqual(self.client.post("/api/builder/projects", json=restored).status_code, 200)
        self.assertEqual(self.client.post("/api/builder/projects", json=restored).status_code, 409)

        mix = "/api/builder/mix"
        preview = self.run_job(mix, **restored, preview=True)
        self.assertAlmostEqual(preview["duration"], 18.7)
        self.assertEqual(self.client.get(preview["audio_url"]).status_code, 200)
        self.assertFalse((self.root / "Session.mp3").exists())
        result = self.run_job(mix, **restored)
        self.assertAlmostEqual(result["duration"], 15.1)
        audio = np.frombuffer(Path(result["output_mp3"]).read_bytes(), dtype=np.float32)
        for seconds, expected in [(0.5, 0.4), (1.3, 0), (1.8, 0.1), (3, 0), (5, 0.3),
                                  (7, 0.2), (8, 0), (8.9, 0.1), (11.8, 0.3), (14.9, 0)]:
            self.assertAlmostEqual(audio[round(seconds * 24000)], expected, places=4)
        self.assertTrue((self.root / "Session.flac").is_file())
        with patch.object(render, "generate_bed", wraps=render.generate_bed) as bed:
            copy = self.run_job(mix, **{**restored, "bed": "binaural", "echo": "short"})
            self.assertEqual(copy["filename"], "Session-2.mp3")
            bed.assert_called_once()
            self.assertEqual(bed.call_args.args[0], len(audio) + 2880)
        self.assertEqual(len(self.calls), 4)

    def test_session_rejects_bad_sources_and_missing_or_changed_audio(self):
        sections = "/api/builder/sections"
        for data in ({}, {"review_id": "../bad"}, {"review_id": "f" * 32, "editor": {"script": "A", "filename": "B"}}):
            self.assertEqual(self.client.post(sections, json=dict(name="A", kind="main", **data)).status_code, 422)
        saved = self.run_job(sections, name="Test", kind="main", editor={"script": "A.", "filename": "A"})["section"]
        row = dict(section=saved["id"])
        for invalid in (dict(repeats=0), dict(pause=-1), dict(section="../bad")):
            bad = dict(name="Mix", entries=[{**row, **invalid}])
            self.assertEqual(self.client.post("/api/builder/mix", json=bad).status_code, 422)
        project = app.builder.MixRequest(name="Mix", entries=[row], output_dir=str(self.root))
        with self.assertRaisesRegex(ValueError, "another section"):
            app.builder.assemble(project.model_copy(update={"preview": True}), lambda *_: None)
        wav = app.builder.recording(saved["id"])
        wav.write_bytes(b"changed")
        job = self.manager._acquire_job("render")
        self.manager._run_render(job, project, "session")
        self.assertEqual(job.status, "error")
        self.assertIn("Audio changed", job.error)
        self.assertFalse((self.root / "Mix.mp3").exists())
        wav.unlink()
        self.assertEqual(self.client.post("/api/builder/projects", json=project.model_dump()).status_code, 409)

    def test_session_cancel_during_encode_discards_both_files(self):
        source = self.run_job("/api/builder/sections", name="Test", kind="main",
                              editor={"script": "A.", "filename": "test"})["section"]
        project = app.builder.MixRequest(name="Mix", entries=[{"section": source["id"]}],
                                         output_dir=str(self.root), export_flac=True)
        job = self.manager._acquire_job("render")

        def cancel(audio, sr, mp3_path, **kwargs):
            self.export(audio, sr, mp3_path, **kwargs)
            self.manager.cancel_job(job.id)

        with patch.object(render, "export_normalized", side_effect=cancel):
            self.manager._run_render(job, project, "session")
        self.assertEqual(job.status, "cancelled")
        self.assertFalse(list(self.root.glob("Mix.*")))
        self.assertFalse(list(self.root.rglob(".studio-*")))
        self.assertTrue(app.builder.recording(source["id"]).is_file())

    def test_script_update_preserves_selected_occurrence_and_old_version(self):
        source = self.initial()
        url = "/api/reviews/" + source["review"]["id"]
        take = self.run_job(url, action="retake", lines=[2])["review"]["lines"][0]
        self.assertTrue(self.client.put(url + "/selection", json={"line": 2, "take": take["take"]}).is_success)
        old = self.client.get(url).json()
        selected_audio = self.client.get(take["audio_url"]).content
        self.restart()
        script = source["script"].replace("[pause 2]", "New line.\n[pause 1]").replace("Blue sky.", "Sunshine.")
        changed = self.client.post(url + "/changes", json={"script": script}).json()
        self.assertEqual(changed, dict(unchanged=2, added=1, modified=1, removed=0, generate=2, changed=True))
        self.assertEqual(len(self.calls), 3)
        result = self.run_job(url + "/update", script=script)
        self.assertEqual([line.text for line in self.calls[3:]], ["New line.", "Sunshine."])
        review = result["review"]
        self.assertNotEqual(review["id"], source["review"]["id"])
        self.assertEqual(review["selected"], {3: take["take"]})
        self.assertEqual(review["exported"], review["selected"])
        first, added, kept, modified = review["lines"]
        self.assertFalse(first["alternatives"] or added["alternatives"] or modified["alternatives"])
        alt, = kept["alternatives"]
        self.assertEqual((alt["line_no"], alt["chunk_index"], alt["take"]), (7, 3, take["take"]))
        self.assertAlmostEqual(kept["start_s"], 3.8)
        self.assertEqual(self.client.get(alt["audio_url"]).content, selected_audio)
        self.assertAlmostEqual(np.fromfile(result["output_mp3"], np.float32)[4 * 24000], 0.3, places=3)
        self.assertEqual(Path(result["script_path"]).read_text().strip(), script)
        self.assertNotEqual(result["output_mp3"], source["output_mp3"])
        self.restart()
        self.assertEqual(self.client.get(url).json()["review"]["selected"], old["review"]["selected"])
        new_url = "/api/reviews/" + review["id"]
        reopened = self.client.get(new_url).json()["review"]
        self.assertEqual(reopened["selected"], {"3": take["take"]})
        self.assertEqual(reopened["settings"]["script"], script)
        self.run_job(new_url, action="export", takes={})
        self.assertEqual(len(self.calls), 5)
        next_version = self.run_job(new_url + "/update", script=script.replace("[pause 1]", "[pause 3]"))
        self.assertEqual(next_version["filename"], "test-3.mp3")
        self.assertIn("--cache-only", self.commands[-1])
        self.assertFalse(next_version["review"]["selected"])
        self.assertEqual(next_version["review"]["lines"][2]["alternatives"][0]["take"], take["take"])

    def test_update_never_regenerates_a_missing_selection_or_changes_source(self):
        result = self.initial()
        rid = result["review"]["id"]
        url = "/api/reviews/" + rid
        take = self.run_job(url, action="retake", lines=[2])["review"]["lines"][0]
        self.client.put(url + "/selection", json={"line": 2, "take": take["take"]}).raise_for_status()
        row = self.manager._reviews[rid].takes[2][1]
        (render.CACHE_DIR / (row.raw_key + ".wav")).unlink()
        version = app.SAVED_REVIEWS_DIR / f"{rid}.json"
        original = version.read_bytes()
        response = self.client.post(url + "/update", json={"script": result["script"] + "\nNew line."})
        job = self.manager.get_job(response.json()["job_id"])
        deadline = time.monotonic() + 10
        while job.status == "running" and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(job.status, "error")
        self.assertIn("Missing", job.error)
        self.assertEqual(len(self.calls), 3)
        self.assertEqual(version.read_bytes(), original)
        self.assertFalse((self.root / "test-2.mp3").exists())
        # A broken take on a deleted occurrence should not block an update.
        revised = self.run_job(url + "/update", script=result["script"].replace("[pause 2]\nClouds.", ""))
        self.assertEqual(len(revised["review"]["lines"]), 2)

    def test_script_update_retimes_every_take_without_synthesis(self):
        source = self.initial()
        url = "/api/reviews/" + source["review"]["id"]
        take = self.run_job(url, action="retake", lines=[2])["review"]["lines"][0]
        self.client.put(url + "/selection", json={"line": 2, "take": take["take"]})
        script = source["script"].replace("0.9", "0.8").replace("[pause 2]", "[pause 3]").split("\n\n")[0]
        changed = self.client.post(url + "/changes", json={"script": script}).json()
        self.assertEqual(changed, dict(unchanged=2, added=0, modified=0, removed=1, generate=0, changed=True))
        with patch.object(render, "time_stretch", side_effect=lambda a, *args: (a[:12000], "short")):
            result = self.run_job(url + "/update", script=script)
            self.assertIn("--cache-only", self.commands[-1])
            self.assertEqual(len(self.calls), 3)
            second = result["review"]["lines"][1]
            self.assertEqual(second["start_s"], 3.7)
            for row in [second, *second["alternatives"]]:
                self.assertEqual((row["speed"], row["final_duration_s"]), (0.8, 0.5))
            self.run_job("/api/reviews/" + result["review"]["id"], action="export", takes={})

    def test_script_update_delivery_lint_and_cache_hits(self):
        source = self.initial()
        url = "/api/reviews/" + source["review"]["id"]
        script = source["script"].replace("Gently.", "Loudly.").replace("Blue sky.", "Clouds.\nCount 2.")
        data = {"script": script, "auto_lint": True}
        changed = self.client.post(url + "/changes", json=data).json()
        self.assertEqual(changed, dict(unchanged=0, added=1, modified=3, removed=0, generate=2, changed=True))
        result = self.run_job(url + "/update", **data)
        self.assertIn("Count two.", result["script"])
        self.assertEqual(len(self.calls), 4)
        self.assertTrue(result["lint"]["applied"])
        self.assertEqual(self.client.post(url + "/update", json={"script": source["script"]}).status_code, 400)
        self.assertEqual(self.client.post(url + "/changes", json={"script": "[pause 2]"}).status_code, 400)

    def test_retake_isolated_occurrence_and_cache_only_revision(self):
        result = self.initial()
        review = result["review"]
        url = "/api/reviews/" + review["id"]
        original = Path(result["output_mp3"]).read_bytes()
        first, second, third = review["lines"]
        self.assertEqual([r["start_s"] for r in review["lines"]], [0.2, 3.2, 5.4])
        self.assertEqual(len(self.calls), 2)
        def clip(row):
            response = self.client.get(row["audio_url"])
            self.assertEqual(response.headers["content-type"], "audio/wav")
            return response.content
        self.assertEqual(clip(first), clip(second))
        new = self.run_job(url, action="retake", lines=[2])["review"]["lines"][0]
        self.assertEqual(len(self.calls), 3)
        self.assertEqual((new["voice"], new["speed"], new["style"]), ("ryan", 0.9, "Gently."))
        self.assertEqual(new["chunk_index"], 2)
        self.assertNotEqual(clip(first), clip(new))
        self.assertEqual(self.client.post(url, json={"action": "export", "takes": {1: new["take"]}}).status_code, 400)
        revised = self.run_job(url, action="export", takes={2: new["take"]})
        self.assertIn("--cache-only", self.commands[-1])
        self.assertEqual(len(self.calls), 3)
        self.assertEqual(Path(result["output_mp3"]).read_bytes(), original)
        self.assertNotEqual(Path(revised["output_mp3"]).read_bytes(), original)
        self.assertEqual(list(map(clip, revised["review"]["lines"])), list(map(clip, [first, new, third])))
        self.assertEqual(clip(self.initial()["review"]["lines"][1]), clip(second))

    def test_export_rejects_replaced_audio(self):
        result = self.initial()
        review = result["review"]
        for path in render.CACHE_DIR.glob("*.wav"):
            render.sf.write(path, np.full(24000, 0.45), 24000)
        with patch.object(render, "export_normalized") as export:
            with self.assertRaisesRegex(RuntimeError, "changed since review"):
                render.render_script(Path(result["script_path"]), self.root / "revision.mp3",
                                     cache_only=True, review={
                                         "action": "export", "variants": {}, "words": False,
                                         "expected": [v[""] for v in self.manager._reviews[review["id"]].allowed.values()]
                                     })
            export.assert_not_called()

    def test_echo_is_opt_in_and_only_changes_the_mix(self):
        opts = dict(script="Clouds.", filename="clouds", output_dir=str(self.root),
                    review="quick", auto_lint=False)
        settings = dict(echo_delay_ms=300, echo_db=-12, echo_repeats=2)
        original = self.run_job("/api/render", **opts)
        self.assertNotIn("--echo", self.commands[-1])
        dry = Path(original["output_mp3"]).read_bytes()
        line = original["review"]["lines"][0]
        dry_take = self.client.get(line["audio_url"]).content

        def preview(enabled):
            result = self.run_job("/api/preview", first_line=1, last_line=1,
                                  **opts, echo=enabled, **settings)
            self.assertIn("--cache-only", self.commands[-1])
            return self.client.get(result["audio_url"]).content

        wet = preview(True)
        expected = vocal_echo.Echo(300, -12, 2).apply(np.frombuffer(dry, np.float32), 24000)
        np.testing.assert_array_equal(np.frombuffer(wet, np.float32), expected)
        self.assertEqual(preview(False), dry)
        self.assertNotIn("--echo", self.commands[-1])
        result = self.run_job("/api/render", **opts, echo=True, **settings)
        self.assertEqual(Path(result["output_mp3"]).read_bytes(), wet)
        review = result["review"]
        self.assertEqual(review["lines"][0]["start_s"], line["start_s"])
        self.assertEqual(self.client.get(review["lines"][0]["audio_url"]).content, dry_take)

        # A review from before echo settings existed must still export dry.
        old_file = app.SAVED_REVIEWS_DIR / (original["review"]["id"] + ".json")
        saved = json.loads(old_file.read_bytes())
        for key in ["echo", *settings]:
            saved["request"].pop(key)
        old_file.write_text(json.dumps(saved), encoding="utf-8")
        self.restart()
        for source, audio in [(review, wet), (original["review"], dry)]:
            copy = self.run_job("/api/reviews/" + source["id"], action="export")
            self.assertEqual(Path(copy["output_mp3"]).read_bytes(), audio)
        self.assertEqual(len(self.calls), 1)

    def test_invalid_echo_settings_are_rejected_before_render(self):
        for field, values in (("echo_delay_ms", (39, 2001)), ("echo_db", (-37, -5)),
                              ("echo_repeats", (0, 7))):
            for value in values:
                body = {"script": "Clouds.", "filename": "clouds", "echo": True, field: value}
                self.assertEqual(self.client.post("/api/render", json=body).status_code, 422)
        self.assertFalse(self.commands)

    def test_invalid_busy_cancelled_and_multi_line_requests(self):
        review = self.initial()["review"]
        url = "/api/reviews/" + review["id"]
        def retake(*indices):
            return self.client.post(url, json={"action": "retake", "lines": indices})
        self.assertEqual(retake().status_code, 400)
        self.assertEqual(retake(4).status_code, 400)
        active = self.manager._acquire_job("render")
        self.assertEqual(retake(1).status_code, 409)
        self.manager.cancel_job(active.id)
        self.manager._run_render(active, self.manager._reviews[review["id"]].request,
                                 "retake", review["id"], {1: "unused"})
        self.assertEqual(active.status, "cancelled")
        self.assertEqual(set(self.manager._reviews[review["id"]].allowed[1]), {""})
        revision = self.run_job(url, action="retake", lines=[3, 1, 3])
        self.assertEqual([r["chunk_index"] for r in revision["review"]["lines"]], [1, 3])
        self.assertEqual(len(self.calls), 4)

    def test_repeat_render_versions_whole_set_and_protects_manual_saves(self):
        opts = dict(script="First.", output_dir=str(self.root), filename="evening", export_flac=True)
        first = self.run_job("/api/render", **opts)
        original = Path(first["output_mp3"]).read_bytes()
        suggestion = self.client.post("/api/render/name", json={"filename": "evening.mp3", "output_dir": str(self.root)})
        self.assertEqual(suggestion.json(), {"filename": "evening-2.mp3", "renamed": True})
        self.assertFalse((self.root / "evening-2.mp3").exists())
        second = self.run_job("/api/render", **{**opts, "script": "Second."})
        self.assertEqual(second["filename"], "evening-2.mp3")
        self.assertEqual(Path(second["script_path"]).name, "evening-2.txt")
        self.assertTrue((self.root / "evening-2.flac").is_file())
        self.assertEqual(Path(first["output_mp3"]).read_bytes(), original)
        self.assertNotEqual(Path(second["output_mp3"]).read_bytes(), original)
        saved = self.client.post("/api/scripts/save", json={"script": "Draft", "filename": "evening"})
        self.assertEqual(saved.json()["filename"], "evening-3.txt")
        self.assertIn("First.", Path(first["script_path"]).read_text())
        (self.root / "evening-4.flac").write_bytes(b"older")
        third = self.run_job("/api/render", **{**opts, "export_flac": False})
        self.assertEqual(third["filename"], "evening-5.mp3")

    def test_original_prompt_survives_saves_renders_and_review_restart(self):
        source = {"prompt": "Café by the sea", "mode": "freeform"}
        opts = dict(script="Clouds.", filename="clouds", original_prompt=source)
        saved = self.client.post("/api/scripts/save", json=opts).json()
        self.assertEqual(saved["filename"], "clouds.txt")
        for quality in ("off", "quick"):
            result = self.run_job("/api/render", **opts, output_dir=str(self.root), review=quality)
        self.restart()
        for stem in ("clouds", "clouds-2", "clouds-3"):
            data = self.client.get(f"/api/scripts/{stem}.txt").json()
            self.assertEqual(data["original_prompt"], source)
            self.assertNotIn(source["prompt"], data["content"])
        url = "/api/reviews/" + result["review"]["id"]
        self.assertEqual(self.client.get(url).json()["review"]["settings"]["original_prompt"], source)
        (app.SCRIPTS_DIR / "clouds.prompt.json").write_text("{")
        self.assertIsNone(self.client.get("/api/scripts/clouds.txt").json()["original_prompt"])

    def test_cancel_failed_encode_and_late_conflict_leave_no_partial_set(self):
        req = app.RenderRequest(script="Line.", filename="mix", output_dir=str(self.root),
                                export_flac=True, review="quick", original_prompt={"prompt": "Notes"})
        for scenario in ("cancel", "failed", "missing", "conflict", "review"):
            with self.subTest(scenario=scenario):
                job = self.manager._acquire_job("render")

                def encode(audio, sr, mp3_path, flac_path, **kwargs):
                    mp3_path.write_bytes(b"staged")
                    if scenario == "failed":
                        raise RuntimeError("FLAC failed")
                    if scenario == "missing":
                        return
                    flac_path.write_bytes(b"staged")
                    if scenario == "cancel":
                        self.manager.cancel_job(job.id)
                    if scenario == "conflict":
                        (self.root / "mix.flac").write_bytes(b"another writer")

                with patch.object(render, "export_normalized", side_effect=encode), \
                     patch.object(app.AudioReview, "save", side_effect=OSError("disk full")):
                    self.manager._run_render(job, req)
                self.assertEqual(job.status, "cancelled" if scenario == "cancel" else "error")
                if scenario == "missing":
                    self.assertIn("did not produce mix.flac", job.error)
                if scenario == "review":
                    self.assertIn("disk full", job.error)
                self.assertFalse((app.SCRIPTS_DIR / "mix.txt").exists())
                self.assertFalse((app.SCRIPTS_DIR / "mix.prompt.json").exists())
                self.assertFalse((self.root / "mix.mp3").exists())
                if scenario == "conflict":
                    self.assertEqual((self.root / "mix.flac").read_bytes(), b"another writer")
                    (self.root / "mix.flac").unlink()
                self.assertFalse((self.root / "mix.flac").exists())
                self.assertFalse(list(self.root.rglob(".studio-*")))
                self.assertFalse(self.manager._reviews)

    def restart(self):
        self.manager = app.PipelineManager()
        self.enterContext(patch.object(self.manager, "is_llm_running", return_value=False))
        self.enterContext(patch.object(self.manager, "get_vram", return_value=None))
        self.client = self.enterContext(TestClient(app.create_app(self.manager)))

    def test_reopen_after_restart_preserves_choices_export_and_playback(self):
        result = self.initial()
        url = "/api/reviews/" + result["review"]["id"]
        row = self.run_job(url, action="retake", lines=[2])["review"]["lines"][0]
        self.assertEqual(self.client.put(url + "/selection", json={"line": 1, "take": row["take"]}).status_code, 400)
        choice = {"line": 2, "take": row["take"]}
        self.assertTrue(self.client.put(url + "/selection", json=choice).json()["saved"])
        self.assertEqual(self.client.get(url).json()["review"]["selected"], {"2": row["take"]})
        self.restart()
        listing = self.client.get("/api/reviews").json()["reviews"]
        self.assertEqual([x["filename"] for x in listing], ["test.mp3"])
        opened = self.client.get(url).json()
        restored = opened["review"]
        self.assertEqual(restored["selected"], {"2": row["take"]})
        self.assertEqual(restored["settings"]["script"], result["script"])
        self.assertEqual(restored["lines"][0]["alternatives"], [])
        alt = restored["lines"][1]["alternatives"][0]
        self.assertNotEqual(alt["audio_url"], row["audio_url"])
        self.assertEqual(alt["issues"], row["issues"])
        self.assertEqual(self.client.get(alt["audio_url"]).status_code, 200)
        self.assertEqual(self.client.get(opened["audio_url"]).content, Path(result["output_mp3"]).read_bytes())
        revised = self.run_job(url, action="export")
        self.assertEqual([r["take"] for r in revised["review"]["lines"]], ["", row["take"], ""])
        self.assertIn("--cache-only", self.commands[-1])
        self.assertEqual(len(self.calls), 3)
        self.restart()
        reopened = self.client.get(url).json()
        self.assertEqual(reopened["filename"], revised["filename"])
        self.assertEqual(reopened["review"]["exported"], restored["selected"])
        self.assertEqual(len(reopened["review"]["lines"][1]["alternatives"]), 1)

    def test_changed_or_missing_selected_audio_blocks_only_that_take(self):
        result = self.initial()
        rid = result["review"]["id"]
        url = "/api/reviews/" + rid
        row = self.run_job(url, action="retake", lines=[2])["review"]["lines"][0]
        choice = {"line": 2, "take": row["take"]}
        self.client.put(url + "/selection", json=choice).raise_for_status()
        stored = self.manager._reviews[rid].takes[2][1]
        raw = render.CACHE_DIR / (stored.raw_key + ".wav")
        clip = render.CACHE_DIR / "reviews" / (stored.clip + ".wav")
        self.restart()
        for path in (raw, clip):
            original = path.read_bytes()
            path.write_bytes(b"replacement")
            for expected in ("changed", "Missing"):
                opened = self.client.get(url).json()["review"]
                alt = opened["lines"][1]["alternatives"][0]
                self.assertIn(expected, alt["problem"])
                self.assertIsNone(alt["audio_url"])
                response = self.client.post(url, json={"action": "export"})
                self.assertEqual(response.status_code, 409)
                self.assertIn("Line 6", response.json()["detail"])
                path.unlink(missing_ok=True)
            path.write_bytes(original)
        raw.unlink()
        self.run_job(url, action="export", takes={})
        self.assertEqual(len(self.calls), 3)

    def test_missing_mix_can_be_restored_and_failed_choice_save_keeps_previous_selection(self):
        result = self.initial()
        rid = result["review"]["id"]
        url = "/api/reviews/" + rid
        row = self.run_job(url, action="retake", lines=[1])["review"]["lines"][0]
        with patch.object(app.AudioReview, "save", side_effect=OSError("disk full")):
            response = self.client.put(url + "/selection", json={"line": 1, "take": row["take"]})
            self.assertEqual(response.status_code, 500)
        self.assertEqual(self.client.get(url).json()["review"]["selected"], {})
        Path(result["output_mp3"]).unlink()
        self.restart()
        self.assertIsNone(self.client.get(url).json()["audio_url"])
        restored = self.run_job(url, action="export")
        self.assertEqual(restored["review"]["lines"][0]["take"], "")
        self.assertEqual(len(self.calls), 3)
        self.assertTrue(Path(restored["output_mp3"]).is_file())

    def test_invalid_review_files_and_ids_are_ignored(self):
        app.SAVED_REVIEWS_DIR.mkdir()
        (app.SAVED_REVIEWS_DIR / ("f" * 32 + ".json")).write_text("{")
        self.assertEqual(self.client.get("/api/reviews").json()["reviews"], [])
        self.assertEqual(self.client.get("/api/reviews/" + "f" * 32).status_code, 409)
        self.assertEqual(self.client.get("/api/reviews/not-an-id").status_code, 404)

    def test_preview_inherits_tags_pauses_and_reuses_speech_without_touching_review(self):
        result = self.initial()
        files = [Path(result["output_mp3"]), Path(result["script_path"]), *app.SAVED_REVIEWS_DIR.glob("*.json")]
        before = [f.read_bytes() for f in files]
        script = ("\nEarlier. [style: Kindly.] [voice vivian] [speed 0.8]\n[pause 8]\n"
                  "Here are 2.\n[pause 2]\nAnother.\n\nLast.\nOutside.")
        opts = dict(script=script, first_line=4, last_line=8, filename="test", output_dir=str(self.root),
                    review="full", export_flac=True, bed="pink", reverb=True, line_gap=0.1, para_gap=1.5)
        with patch.object(render, "apply_reverb_ffmpeg", side_effect=lambda a, *args: a) as reverb, \
             patch.object(render, "mix_with_bed", side_effect=lambda a, *args, **kwargs: a) as mix:
            preview = self.run_job("/api/preview", **opts)
            self.assertEqual([e.text for e in self.calls[2:]], ["Here are two.", "Another.", "Last."])
            self.assertTrue(all((e.voice, e.style, e.speed) == ("vivian", "Kindly.", 0.8) for e in self.calls[2:]))
            self.assertAlmostEqual(len(mix.call_args.args[0]) / 24000, 0.2 + 3 + 2 + 1.5 + 0.5)
            self.assertEqual(self.client.get(preview["audio_url"]).headers["content-type"], "audio/mpeg")
            self.assertNotIn("--flac", self.commands[-1])
            self.assertNotIn("--review-plan", self.commands[-1])
            self.run_job("/api/preview", **opts, bed_db=-18)
            self.assertEqual(reverb.call_count, 2)
            self.assertEqual(mix.call_args.kwargs["bed_db"], -18)
            self.assertIn("--cache-only", self.commands[-1])
            self.assertEqual(len(self.calls), 5)
            self.assertEqual(self.client.get(preview["audio_url"]).status_code, 404)
        self.assertEqual([f.read_bytes() for f in files], before)
        self.assertEqual(list(app.SCRIPTS_DIR.glob("*.txt")), [files[1]])
        self.assertEqual(list(self.root.glob("*.mp3")), [files[0]])
        self.run_job("/api/render", script=script, output_dir=str(self.root), filename="complete")
        self.assertEqual([e.text for e in self.calls[5:]], ["Earlier.", "Outside."])

    def test_preview_rejects_bad_ranges_and_tags_without_speech(self):
        for first, last in ((1, 1), (2, 1), (1, 3)):
            response = self.client.post("/api/preview", json={
                "script": "[pause 2]\nHello.", "first_line": first, "last_line": last, "auto_lint": False,
            })
            self.assertEqual(response.status_code, 400)
        self.assertFalse(self.commands)

    def test_binaural_and_pulse_mix_into_render_preview_review_and_builder(self):
        opts = dict(script="Clouds.", filename="clouds", output_dir=str(self.root),
                    review="quick", auto_lint=False)
        layers = dict(
            bed="pink",
            bed_db=-26.0,
            binaural=True,
            binaural_beat_hz=8.0,
            binaural_carrier_hz=210.0,
            binaural_db=-20.0,
            pulse=True,
            pulse_rate_hz=2.0,
            pulse_carrier_hz=120.0,
            pulse_depth=0.9,
            pulse_shape="soft",
            pulse_db=-22.0,
        )
        original = self.run_job("/api/render", **opts)
        self.assertNotIn("--binaural", self.commands[-1])
        self.assertNotIn("--pulse", self.commands[-1])
        dry = Path(original["output_mp3"]).read_bytes()
        dry_take = self.client.get(original["review"]["lines"][0]["audio_url"]).content

        # Passage preview reuses cached speech and applies binaural + pulse.
        preview = self.run_job("/api/preview", first_line=1, last_line=1, **opts, **layers)
        self.assertIn("--cache-only", self.commands[-1])
        self.assertIn("--binaural", self.commands[-1])
        self.assertIn("--pulse", self.commands[-1])
        wet_preview = self.client.get(preview["audio_url"]).content
        self.assertNotEqual(wet_preview, dry)
        wet_arr = np.frombuffer(wet_preview, np.float32).reshape(-1, 2)
        self.assertEqual(wet_arr.shape[0], len(np.frombuffer(dry, np.float32)))
        self.assertGreater(float(np.max(np.abs(wet_arr[:, 0] - wet_arr[:, 1]))), 0.005)

        # Full render applies identical layers while keeping review takes dry.
        rendered = self.run_job("/api/render", **opts, **layers)
        self.assertEqual(Path(rendered["output_mp3"]).read_bytes(), wet_preview)
        self.assertEqual(self.client.get(rendered["review"]["lines"][0]["audio_url"]).content, dry_take)

        # Restart and export from saved review preserves binaural & pulse settings; old reviews stay dry.
        old_file = app.SAVED_REVIEWS_DIR / (original["review"]["id"] + ".json")
        saved = json.loads(old_file.read_bytes())
        for key in list(layers):
            if key not in ("bed", "bed_db"):
                saved["request"].pop(key, None)
        old_file.write_text(json.dumps(saved), encoding="utf-8")
        self.restart()
        rev_wet = self.run_job("/api/reviews/" + rendered["review"]["id"], action="export")
        rev_dry = self.run_job("/api/reviews/" + original["review"]["id"], action="export")
        self.assertEqual(Path(rev_wet["output_mp3"]).read_bytes(), wet_preview)
        self.assertEqual(Path(rev_dry["output_mp3"]).read_bytes(), dry)
        self.assertEqual(len(self.calls), 1)

        # Session Builder persists and mixes binaural + pulse cleanly.
        sec = self.run_job("/api/builder/sections", review_id=rendered["review"]["id"], name="Clouds", kind="main")["section"]
        proj_body = dict(name="Layered", entries=[{"section": sec["id"]}], output_dir=str(self.root), **layers)
        saved_proj = self.client.post("/api/builder/projects", json=proj_body)
        self.assertEqual(saved_proj.status_code, 200, saved_proj.text)
        restored = self.client.get("/api/builder").json()["projects"][0]
        self.assertTrue(restored["binaural"])
        self.assertEqual(restored["binaural_carrier_hz"], 210.0)
        self.assertTrue(restored["pulse"])
        self.assertEqual(restored["pulse_shape"], "soft")
        mixed = self.run_job("/api/builder/mix", **restored)
        mixed_arr = np.frombuffer(Path(mixed["output_mp3"]).read_bytes(), np.float32).reshape(-1, 2)
        self.assertGreater(float(np.max(np.abs(mixed_arr[:, 0] - mixed_arr[:, 1]))), 0.005)

        # Invalid binaural/pulse parameters rejected before rendering.
        for bad in (
            {"binaural": True, "binaural_beat_hz": 0.2},
            {"binaural": True, "binaural_carrier_hz": 600},
            {"pulse": True, "pulse_rate_hz": 45},
            {"pulse": True, "pulse_depth": 0.1},
            {"pulse": True, "pulse_shape": "saw"},
        ):
            self.assertEqual(self.client.post("/api/render", json={**opts, **bad}).status_code, 422)
            self.assertEqual(self.client.post("/api/builder/mix", json={**proj_body, **bad}).status_code, 422)

    def test_flag_dismissal_persists_validates_and_carries_over_on_script_update(self):
        source = self.initial()
        rid = source["review"]["id"]
        url = "/api/reviews/" + rid
        take = self.run_job(url, action="retake", lines=[2])["review"]["lines"][0]

        # Reject invalid line or take
        self.assertEqual(self.client.put(url + "/dismiss", json={"line": 99, "take": "", "dismissed": True}).status_code, 400)
        self.assertEqual(self.client.put(url + "/dismiss", json={"line": 1, "take": take["take"], "dismissed": True}).status_code, 400)

        # Reject when another job is active
        active = self.manager._acquire_job("render")
        self.assertEqual(self.client.put(url + "/dismiss", json={"line": 1, "take": "", "dismissed": True}).status_code, 409)
        self.manager._release_job(active)

        # Dismiss Original on line 1 and Take 2 on line 2; confirm persistence across restart
        resp1 = self.client.put(url + "/dismiss", json={"line": 1, "take": "", "dismissed": True})
        self.assertEqual(resp1.status_code, 200)
        self.assertEqual(resp1.json(), {"saved": True, "dismissed": {"1": [""]}})
        resp2 = self.client.put(url + "/dismiss", json={"line": 2, "take": take["take"], "dismissed": True})
        self.assertEqual(resp2.status_code, 200)
        self.assertEqual(resp2.json(), {"saved": True, "dismissed": {"1": [""], "2": [take["take"]]}})

        self.restart()
        reopened = self.client.get(url).json()["review"]
        self.assertEqual(reopened["dismissed"], {"1": [""], "2": [take["take"]]})

        # Restoring a flag removes it cleanly
        resp3 = self.client.put(url + "/dismiss", json={"line": 1, "take": "", "dismissed": False})
        self.assertEqual(resp3.status_code, 200)
        self.assertEqual(resp3.json(), {"saved": True, "dismissed": {"2": [take["take"]]}})

        # Script update carries over dismissals for unchanged (non-retimed) lines and clears them for retimed lines
        self.client.put(url + "/dismiss", json={"line": 3, "take": "", "dismissed": True}).raise_for_status()
        # Insert a line before line 2 (shifting line 2 -> chunk 3) and keep speed on line 2, while retiming line 3 -> chunk 4
        updated_script = "[voice ryan]\n[style: Gently.]\n[speed 0.9]\nClouds.\nAdded line.\n[pause 2]\nClouds.\n\n[speed 0.8]\nBlue sky."
        updated = self.run_job(url + "/update", script=updated_script)
        self.assertEqual(updated["review"]["dismissed"], {3: [take["take"]]})

        # Older review files without a dismissed field still load cleanly
        old_file = app.SAVED_REVIEWS_DIR / f"{rid}.json"
        raw = json.loads(old_file.read_bytes())
        raw.pop("dismissed", None)
        old_file.write_text(json.dumps(raw), encoding="utf-8")
        self.restart()
        self.assertEqual(self.client.get(url).json()["review"]["dismissed"], {})
