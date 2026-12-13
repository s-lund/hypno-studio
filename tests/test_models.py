"""Model routing and caching tests. No network, model weights or GPU required."""

import io
import sys
import tempfile
import threading
import unittest
import wave
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

import numpy as np
from fastapi import HTTPException
from fastapi.testclient import TestClient

import app
import model_catalog as catalog
import render
import run_session


class TextModels(unittest.TestCase):
    def test_require_both_qwen_shards_and_keep_ple_in_ram(self):
        with tempfile.TemporaryDirectory() as d:
            shards = (Path(d) / "one.gguf", Path(d) / "two.gguf")
            shards[0].touch()
            with patch.object(catalog, "QWEN_SHARDS", shards), \
                 patch.object(run_session, "LLAMA_SERVER_EXE", Path(__file__)), \
                 patch.object(run_session, "query_vram_mib", return_value=(3000, 16311)) as vram:
                with self.assertRaisesRegex(FileNotFoundError, "two.gguf"):
                    run_session.llama_command(8080, "qwen4")
                shards[1].touch()
                cmd = run_session.llama_command(8080, "qwen4")
                self.assertEqual(cmd[cmd.index("-m") + 1], str(shards[0]))
                self.assertIn("per_layer_token_embd=CPU", cmd)
                self.assertEqual(cmd[cmd.index("--fit") + 1], "off")
                cpu = int(cmd[cmd.index("--n-cpu-moe") + 1])
                self.assertTrue(0 < cpu < 40)
                quiet = run_session.llama_command(8080, "qwen4", profile="background")
                self.assertGreater(int(quiet[quiet.index("--n-cpu-moe") + 1]), cpu)
                self.assertIn("--threads", quiet)
                vram.return_value = (5500, 16311)
                busy = run_session.llama_command(8080, "qwen4")
                self.assertGreater(int(busy[busy.index("--n-cpu-moe") + 1]), cpu)

    def test_gemma_auto_fit_and_overrides(self):
        with patch.object(catalog, "GEMMA", Path(__file__)), \
             patch.object(run_session, "LLAMA_SERVER_EXE", Path(__file__)), \
             patch.object(run_session, "query_vram_mib", return_value=(3000, 16311)):
            cmd = run_session.llama_command(8080, "gemma4")
            self.assertIn("--fit-target", cmd)
            self.assertNotIn("-ot", cmd)
            self.assertEqual(cmd[cmd.index("-np") + 1], "1")
            manual = run_session.llama_command(8080, "gemma4", ngl=20, ctx=32768)
            self.assertEqual(manual[manual.index("-ngl") + 1], "20")
            self.assertEqual(manual[manual.index("-c") + 1], "32768")

    def test_switch_owned_model_reuse_match_and_protect_external_server(self):
        mgr = app.PipelineManager()
        job = app.JobState("test", "generate")
        old, new = Mock(), Mock()
        old.poll.return_value = new.poll.return_value = None
        mgr._llama_proc = old
        with patch.object(mgr, "is_llm_running", return_value=True), \
             patch.object(mgr, "get_vram", return_value=None), \
             patch.object(run_session, "identify_llm", side_effect=["gemma4", "qwen4", "qwen4", None]), \
             patch.object(run_session, "start_llama_server", return_value=(new, "test.log")) as start, \
             patch.object(run_session, "stop_llama_server") as stop:
            mgr.ensure_llama_running(job, "qwen4")
            mgr.ensure_llama_running(job, "qwen4")
            start.assert_called_once_with(port=8080, ngl=None, llm="qwen4", profile="balanced")
            stop.assert_called_once_with(old)
            mgr._llama_proc = None
            with self.assertRaises(HTTPException):
                mgr.ensure_llama_running(job, "gemma4")
            stop.assert_called_once_with(old)

    def test_generated_text_disables_thinking(self):
        response = Mock()
        response.iter_lines.return_value = ['data: {"choices":[{"delta":{"content":"Hello"}}]}', 'data: [DONE]']
        with patch.object(app.requests, "post") as post:
            post.return_value.__enter__.return_value = response
            text, _, _ = app.stream_chat_completion("http://test", "system", "prompt", 10, threading.Event(), Mock())
            self.assertEqual(text, "Hello")
            self.assertEqual(post.call_args.kwargs["json"]["chat_template_kwargs"]["reasoning_effort"], "off")


class SpeechModels(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for obj, name, sub in (
            (app, "SETTINGS_PATH", "settings.json"), (app, "VOICE_SAMPLES_DIR", "samples"),
            (app, "SCRIPTS_DIR", "scripts"), (catalog, "VOICE_DIR", "voices"),
            (render, "CACHE_DIR", "cache"),
        ):
            self.enterContext(patch.object(obj, name, self.root / sub))
        self.manager = app.PipelineManager()
        self.client = TestClient(app.create_app(self.manager))

    @staticmethod
    def reference(value=1, seconds=4):
        output = io.BytesIO()
        with wave.open(output, "wb") as file:
            file.setparams((1, 2, 16000, 0, "NONE", ""))
            file.writeframes(bytes([value, 1]) * 16000 * seconds)
        return output.getvalue()

    def test_reference_upload_defaults_and_cache_invalidation(self):
        endpoint = "/api/voices/reference"
        bad = self.client.post(endpoint, files={"file": ("sample.wav", b"invalid")})
        self.assertEqual(bad.status_code, 400)
        files = {"file": ("../sample.wav", self.reference())}
        result = self.client.post(endpoint, files=files).json()
        voice = result["id"]
        self.assertEqual(self.client.post(endpoint, files=files).json()["id"], voice)
        self.assertTrue((catalog.VOICE_DIR / "sample.wav").is_file())
        self.assertFalse((self.root / "sample.wav").exists())
        self.assertEqual(result["voices"][1]["name"], "sample")
        app.set_default_voice("ryan")
        app.set_default_voice(voice, "chatterbox")
        self.assertEqual(app.get_default_voice("chatterbox"), voice)
        self.assertEqual(app.get_default_voice(), "ryan")
        (catalog.VOICE_DIR / "sample.wav").write_bytes(self.reference(2))
        self.assertNotIn(voice, catalog.voice_choices("chatterbox"))
        self.assertEqual(app.get_default_voice("chatterbox"), "builtin")
        self.assertEqual(app.get_default_voice(), "ryan")

    def test_turbo_reference_duration_and_independent_defaults(self):
        endpoint = "/api/voices/reference"
        short = {"file": ("short.wav", self.reference(seconds=5))}
        self.assertEqual(self.client.post(endpoint + "?tts=turbo", files=short).status_code, 400)
        self.assertFalse((catalog.VOICE_DIR / "short.wav").exists())
        short_id = self.client.post(endpoint, files=short).json()["id"]
        long = {"file": ("long.wav", self.reference(seconds=6))}
        data = self.client.post(endpoint + "?tts=turbo", files=long).json()
        self.assertEqual([v["id"] for v in data["voices"]], ["builtin", data["id"]])
        self.assertIn(short_id, [v["id"] for v in data["by_engine"]["chatterbox"]])
        app.set_default_voice(data["id"], "turbo")
        self.assertEqual(app.get_default_voice("turbo"), data["id"])
        self.assertEqual(app.get_default_voice("chatterbox"), "builtin")
        self.assertNotEqual(app.voice_sample_path("builtin", "turbo"), app.voice_sample_path("builtin", "chatterbox"))

    def test_voice_preview_parameters_and_gpu_exclusion(self):
        def generate(python, engine, cmd, job):
            with self.assertRaises(HTTPException):
                self.manager._acquire_job("generate")
            self.assertIn("chatterbox", cmd)
            self.assertIn("builtin", cmd)
            self.assertIn("0.4", cmd)
            Path(cmd[cmd.index("-o") + 1]).write_bytes(b"sample")
            return iter(())

        with patch.object(catalog, "render_python", return_value="python"), \
             patch.object(self.manager, "is_llm_running", return_value=False), \
             patch.object(self.manager.speech, "run", side_effect=generate) as run:
            url = "/api/voices/builtin/sample?tts=chatterbox&exaggeration=0.4"
            self.assertEqual(self.client.get(url).content, b"sample")
            self.assertEqual(self.client.get(url).content, b"sample")
            self.assertEqual(run.call_count, 1)
            self.client.get(url + "&cfg_weight=0.7")
            self.assertEqual(run.call_count, 2)
            self.assertEqual(self.client.get("/api/voices/serena/sample?tts=chatterbox").status_code, 400)

    def test_api_render_passes_model_controls_and_rejects_unknown_ids(self):
        opts = {"script": "A simple phrase.", "filename": "test", "output_dir": str(self.root)}
        self.assertEqual(self.client.post("/api/render", json={**opts, "tts": "other"}).status_code, 422)
        self.assertEqual(self.client.post("/api/render", json={**opts, "tts": "chatterbox", "voice": "ryan"}).status_code, 400)
        opts.update(tts="chatterbox", cfg_weight=0.3, exaggeration=0.4)
        req = app.RenderRequest(**opts)
        lines = iter(["TTS model loaded in 12.0s.", "Normalizing to -16 LUFS"])
        def encode(python, engine, args, job):
            Path(args[args.index("-o") + 1]).write_bytes(b"mp3")
            return lines
        with patch.object(catalog, "render_python", return_value="isolated-python"), \
             patch.object(self.manager, "is_llm_running", return_value=False), \
             patch.object(self.manager, "get_vram", return_value=None), \
             patch.object(self.manager.speech, "run", side_effect=encode) as run:
            job = self.manager._acquire_job("render")
            self.manager._run_render(job, req)
        self.assertEqual(job.status, "done", job.error)
        self.assertTrue(any(event["data"].get("loaded_tts") == "chatterbox" for event in job.events))
        self.assertTrue(any("Synthesizing speech" in event["data"].get("stage", "") for event in job.events))
        python, engine, cmd, job_arg = run.call_args.args
        self.assertEqual(python, "isolated-python")
        self.assertEqual(engine, "chatterbox")
        self.assertIs(job_arg, job)
        self.assertEqual(cmd[cmd.index("--cfg-weight") + 1], "0.3")
        self.assertEqual(cmd[cmd.index("--exaggeration") + 1], "0.4")
        self.assertEqual(job.result["voice"], "builtin")
        self.assertEqual(job.result["tts"], "chatterbox")

    def test_cache_identity_and_repeated_lines(self):
        def plan(engine, expression=0.5):
            lines = [render.SayEvent("Hello", i, style, 1, "serena")
                     for i, style in enumerate(("warm", "warm", "steady"))]
            return render.synthesis_plan(lines, engine, render.DEFAULT_MODEL_ID,
                                         catalog.DEFAULT_VOICES[engine], expression, 0.5)

        qwen, missing, _ = plan("qwen3")
        self.assertEqual(missing, [0, 2])
        self.assertEqual(qwen[0], render.cache_key("Hello", "warm", "serena", render.DEFAULT_MODEL_ID))
        cb, missing, _ = plan("chatterbox")
        self.assertNotEqual(cb, plan("turbo")[0])
        self.assertEqual(plan("turbo")[0], plan("turbo", 0.75)[0])
        self.assertEqual(missing, [0])
        self.assertNotEqual(cb[0], qwen[0])
        self.assertNotEqual(cb[0], plan("chatterbox", 0.65)[0][0])

    def test_smaller_batches_on_out_of_memory_and_skip_cache_hits(self):
        class OutOfMemoryError(Exception):
            pass

        torch = MagicMock()
        torch.cuda.OutOfMemoryError = OutOfMemoryError
        torch.cuda.max_memory_reserved.return_value = 0
        lines = [render.SayEvent(text, i, "soft", 1, "serena")
                 for i, text in enumerate(("Calm", "A longer line", "Calm", "Breathe"))]
        render.CACHE_DIR.mkdir()
        keys, missing, _ = render.synthesis_plan(lines, "qwen3", render.DEFAULT_MODEL_ID, "serena", 0.5, 0.5)

        def synthesize(model, batch, *args):
            if len(batch) > 1:
                raise OutOfMemoryError()
            return [np.full(12000, 0.1 * (batch[0].line_no + 1))], 24000

        with patch.dict(sys.modules, torch=torch), patch.object(render, "load_speech_model"), \
             patch.object(render, "synthesize_batch", side_effect=synthesize) as synth, \
             patch("builtins.print"):
            calls, warnings = render.synthesize_missing(
                lines, keys, missing, "qwen3", render.DEFAULT_MODEL_ID, None, 0.5, 0.5, 4)
        self.assertEqual((calls, warnings), (3, []))
        self.assertEqual(synth.call_count, 4)
        for key, expected in zip(keys, [0.1, 0.2, 0.1, 0.4]):
            wav, _ = render.sf.read(render.CACHE_DIR / f"{key}.wav")
            self.assertAlmostEqual(wav[0], expected)
        _, missing, _ = render.synthesis_plan(lines, "qwen3", render.DEFAULT_MODEL_ID, "serena", 0.5, 0.5)
        self.assertEqual(missing, [])

    def test_qwen_batches_preserve_delivery_and_voice(self):
        lines = [render.SayEvent("Hello", 1, "soft", 1, "vivian"),
                 render.SayEvent("Goodbye", 2, "calm", 1, "eric")]
        model = Mock()
        model.generate_custom_voice.return_value = ([np.ones(100), np.ones(120)], 24000)
        wavs, sr = render.synthesize_batch(model, lines, "qwen3", 0.5, 0.5)
        self.assertEqual(len(wavs), 2)
        self.assertEqual(sr, 24000)
        model.generate_custom_voice.assert_called_once_with(
            text=["Hello", "Goodbye"], language="English", speaker=["vivian", "eric"], instruct=["soft", "calm"],
        )


if __name__ == "__main__":
    unittest.main()
