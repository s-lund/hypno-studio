"""Audio review and revision tests with isolated caches and synthetic speech."""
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
import speech_worker


class QualityChecks(unittest.TestCase):
    def test_words(self):
        check = audio_review.word_issues
        self.assertFalse(check("It's a beautiful day.", "IT’S a beautiful day!"))
        self.assertIn("missing", check("It's a beautiful day", "It's a day")[0])
        self.assertIn("repeated", check("Breathe in", "Breathe in in")[0])
        self.assertTrue(check("Clouds", "Plows"))
        self.assertTrue(check("Softly", ""))

    def test_audio_signals(self):
        def check(samples, text="Simple test"):
            return " ".join(audio_review.signal_issues(samples, 1000, text, 1))
        self.assertIn("silent", check(np.zeros(500)))
        self.assertIn("clipping", check(np.ones(500)))
        self.assertIn("silence", check(np.r_[np.full(200, 0.1), np.zeros(1800), np.full(200, 0.1)]))
        self.assertIn("fast", check(np.full(500, 0.1), "One two three four five"))
        self.assertEqual(check(np.full(1500, 0.1)), "")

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
        self.enterContext(patch.object(app, "SCRIPTS_DIR", self.root / "scripts"))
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
