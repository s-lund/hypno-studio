"""Exercise the worker protocol, timer and hardware-independent scheduling."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np

import app
import render
import qwen_graph
import speech_worker
import run_session
import tune


class TestPerformance(unittest.TestCase):
    def test_tuner_respects_headroom_and_prefers_space_for_close_results(self):
        results = [{"tokens_s": 33, "min_free_mib": 1100, "offset": -1},
                   {"tokens_s": 32, "min_free_mib": 2000, "offset": 0},
                   {"tokens_s": 31.7, "min_free_mib": 2600, "offset": 2}]
        self.assertEqual(tune.choose(results)["offset"], 2)
        self.assertEqual(tune.choose(results, min_free_mib=1024)["offset"], -1)
        with self.assertRaises(RuntimeError):
            tune.choose(results[:1])

    def test_tuning_requires_matching_hardware_and_settings(self):
        with tempfile.TemporaryDirectory() as td, patch.object(run_session, "TUNING_DIR", Path(td)), \
             patch.object(run_session, "gpu_name", return_value="GPU"):
            path = Path(td)/"qwen4.json"
            profile = {"ctx": 16384, "gpu": "GPU", "total_mib": 16311, "offset": -1}
            path.write_text(json.dumps(profile))
            delta = run_session.placement_delta
            self.assertEqual(delta("qwen4", (2800, 16311), 16384), -1)
            self.assertEqual(delta("qwen4", (2800, 24000), 16384), 0)
            self.assertEqual(delta("qwen4", (6500, 16311), 16384), 0)
            self.assertEqual(delta("qwen4", (2800, 16311), 32768), 0)
            path.write_text("{")
            self.assertEqual(delta("qwen4", (2800, 16311), 16384), 0)

    def test_speed_prefers_fastest_measured_placement_within_reserve(self):
        with tempfile.TemporaryDirectory() as td, patch.object(run_session, "TUNING_DIR", Path(td)), \
             patch.object(run_session, "gpu_name", return_value="GPU"):
            profile = {"ctx": 16384, "gpu": "GPU", "total_mib": 16311, "offset": 2, "reserve_mib": 1300,
                       "results": [{"offset": 0, "tokens_s": 32, "min_free_mib": 1320},
                                   {"offset": 2, "tokens_s": 31.7, "min_free_mib": 1600},
                                   {"offset": -1, "tokens_s": 33, "min_free_mib": 1200}]}
            (Path(td)/"qwen4.json").write_text(json.dumps(profile))
            delta = run_session.placement_delta
            self.assertEqual(delta("qwen4", (2800, 16311), 16384), 2)
            self.assertEqual(delta("qwen4", (2800, 16311), 16384, prefer_speed=True), 0)

    def test_graph_falls_back_when_tokens_differ_or_options_change(self):
        torch = Mock()
        x = Mock(is_cuda=True, shape=(1, 2, 1024))
        torch.random.fork_rng.return_value = unittest.mock.MagicMock()
        torch.equal.return_value = False
        predictor = Mock()
        wrapper = qwen_graph.PredictorGraphs(predictor)
        opts = dict(inputs_embeds=x, do_sample=True, top_p=1.0, top_k=50, max_new_tokens=15,
                    temperature=0.9, return_dict_in_generate=True, output_hidden_states=True)
        with patch.dict(sys.modules, {"torch": torch}), patch("builtins.print"), \
             patch.object(wrapper, "_capture", return_value=(Mock(), Mock(), Mock())) as capture:
            self.assertIs(wrapper(**opts, extra=True), predictor.generate.return_value)
            capture.assert_not_called()
            self.assertIs(wrapper(**opts), predictor.generate.return_value)
            torch.equal.assert_called_once()
            self.assertTrue(wrapper.disabled)
            self.assertEqual(wrapper.graphs, {})
            wrapper(**opts)
            capture.assert_called_once()

    def test_stats_and_manual_unload(self):
        from fastapi.testclient import TestClient
        manager = app.PipelineManager()
        client = TestClient(app.create_app(manager))
        with patch.object(manager, "speech") as worker, patch.object(manager, "get_vram", return_value=None), \
             patch.object(manager, "is_llm_running", return_value=False):
            worker.engine = "chatterbox"
            worker.parked = False
            worker.idle_seconds = 300
            worker.expires_in = 180
            status = client.get("/api/status").json()
            self.assertEqual(status["loaded_tts"], "chatterbox")
            self.assertEqual(status["tts_expires_in"], 180)
            worker.parked = True
            status = client.get("/api/status").json()
            self.assertIsNone(status["loaded_tts"])
            self.assertEqual(status["parked_tts"], "chatterbox")
            manager._sampling = True
            self.assertEqual(client.post("/api/llm/stop").status_code, 409)
            worker.stop.assert_not_called()
            manager._sampling = False
            self.assertTrue(client.post("/api/llm/stop").json()["stopped"])
            worker.stop.assert_called_once()

    def test_worker_reuse_change_and_expiry(self):
        worker = speech_worker.SpeechWorker(60)
        self.addCleanup(worker.stop)
        # List voices uses the real private pipe and interpreter without loading CUDA.
        for _ in range(2):
            lines = list(worker.run(sys.executable, "qwen3", ["--list-voices"]))
            self.assertTrue(any("serena" in line for line in lines))
            if _ == 0:
                first = worker._proc
                timer = worker._timer
                worker.park()
                self.assertTrue(worker.parked)
            else:
                self.assertFalse(worker.parked)
                self.assertIs(worker._proc, first)
                self.assertIsNot(worker._timer, timer)
        self.assertIsNotNone(worker.expires_in)
        worker.idle_seconds = 0.15
        list(worker.run(sys.executable, "chatterbox", ["--tts", "chatterbox", "--list-voices"]))
        self.assertIsNotNone(first.poll())
        worker._timer.join(5)
        self.assertIsNone(worker.engine)

    def test_worker_failure_and_cancellation_release_model(self):
        worker = speech_worker.SpeechWorker(60)
        self.addCleanup(worker.stop)
        with self.assertRaisesRegex(RuntimeError, "Script not found"):
            list(worker.run(sys.executable, "qwen3", ["absent-test-file-12345.txt"]))
        self.assertIsNone(worker.engine)
        job = app.JobState("test", "render")
        job.cancel_event.set()
        with self.assertRaises(InterruptedError):
            list(worker.run(sys.executable, "qwen3", ["--list-voices"], job))
        self.assertIsNone(worker.engine)
        self.assertIsNone(job.subprocess)

    def test_cached_remix_preserves_loaded_model(self):
        manager = app.PipelineManager()
        with tempfile.TemporaryDirectory() as td, patch.object(render, "CACHE_DIR", Path(td)), \
             patch.object(manager, "stop_llama") as stop, patch.object(manager, "is_llm_running", return_value=True), \
             patch.object(speech_worker.SpeechWorker, "run", return_value=[]) as run:
            script = Path(td) / "test.txt"
            script.write_text("Test line.")
            key = render.cache_key("Test line.", render.DEFAULT_STYLE, "serena", render.DEFAULT_MODEL_ID)
            (Path(td) / (key + ".wav")).touch()
            list(manager._speech_lines("qwen3", "serena", 0.5, 0.5, script, Path(td)/"test.mp3", []))
            self.assertIn("--cache-only", run.call_args.args[2])
            stop.assert_not_called()

    def test_reference_switch_restores_original(self):
        model = Mock()
        original = model.conds
        def prepare(path, exaggeration):
            model.conds = object()
        model.prepare_conditionals.side_effect = prepare
        session = render.SpeechSession()
        with patch.object(render, "load_speech_model", return_value=model) as load, patch("builtins.print"):
            for name in ("ref_a", "ref_a", "ref_b", "builtin"):
                session.get("chatterbox", "cb", None if name == "builtin" else Path(name), name, 0.5)
            self.assertIs(model.conds, original)
            self.assertEqual(model.prepare_conditionals.call_count, 2)
            load.assert_called_once()

    def test_cached_processing_reuses_tempo_and_preserves_playback_order(self):
        with tempfile.TemporaryDirectory() as td, patch.object(render, "CACHE_DIR", Path(td)), \
             patch.object(render, "find_ffmpeg", return_value="ffmpeg"), \
             patch.object(render, "ffmpeg_has_rubberband", return_value=True), \
             patch.object(render, "prepare_clip") as prepare, patch.object(render, "export_normalized") as export, \
             patch("builtins.print"):
            script = Path(td)/"test.txt"
            script.write_text("First.\nSecond.\nFirst.\n[speed 0.8]\nFirst.")
            values = {}
            for text, value in (("First.", 1), ("Second.", 2)):
                key = render.cache_key(text, render.DEFAULT_STYLE, "serena", render.DEFAULT_MODEL_ID)
                (Path(td)/(key+".wav")).touch()
                values[key] = value
            prepare.side_effect = lambda key, speed, *args: (np.array([values[key] * speed]), 10, 0.1, "test")
            render.render_script(script, Path(td)/"test.mp3", line_gap=0, cache_only=True)
            self.assertEqual(prepare.call_count, 3)
            np.testing.assert_allclose(export.call_args.args[0][2:6], [1, 2, 1, 0.8])
            script.write_text("New speech.")
            with self.assertRaisesRegex(RuntimeError, "cache"):
                render.render_script(script, Path(td)/"test.mp3", cache_only=True)

    def test_processed_cache_handles_speed_change_replacement_and_corruption(self):
        with tempfile.TemporaryDirectory() as td, patch.object(render, "CACHE_DIR", Path(td)), \
             patch.object(render, "prepare_clip", return_value=(np.ones(8), 24000, 0.2, "rubberband")) as prepare:
            raw = Path(td)/"test.wav"
            raw.touch()
            def clip(speed=0.8):
                return render.cached_clip("test", speed, "ffmpeg", True, None)
            self.assertFalse(clip()[1])
            self.assertTrue(clip()[1])
            self.assertEqual(prepare.call_count, 1)
            next((Path(td)/"processed").glob("*.npz")).write_bytes(b"partial")
            self.assertFalse(clip()[1])
            self.assertFalse(clip(0.9)[1])
            raw.write_bytes(b"replacement")
            self.assertFalse(clip()[1])
            self.assertTrue(clip()[1])
            self.assertEqual(prepare.call_count, 4)

    def test_automatic_batch_bounds(self):
        for words, expected in [(6, 12), (15, 8), (25, 4)]:
            lines = [render.SayEvent("word " * words, i, "", 1, "serena") for i in range(14)]
            indices = list(range(14))
            self.assertEqual(len(render.batch_indices(indices, lines, 12, True)), expected)
            self.assertEqual(len(render.batch_indices(indices, lines, 10, False)), 10)
