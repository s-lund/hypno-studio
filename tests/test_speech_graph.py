"""Exercise graph guards, fallbacks and scheduling without a GPU or speech weights."""
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import render
import speech_graph


class DynamicCache:
    def __init__(self):
        self.length = 5

    def get_seq_length(self):
        return self.length


class TestDecoder(unittest.TestCase):
    def setUp(self):
        self.torch = Mock()
        self.torch.is_grad_enabled.return_value = False
        self.torch.equal.return_value = True
        self.enterContext(patch.dict(sys.modules, {
            "torch": self.torch,
            "transformers.modeling_outputs": SimpleNamespace(BaseModelOutputWithPast=SimpleNamespace),
        }))
        self.enterContext(patch("builtins.print"))
        self.capture = self.enterContext(patch.object(speech_graph, "DecodeStep"))
        self.decoder = Mock()
        self.graph = speech_graph.DecoderGraphs(self.decoder, "turbo")
        self.cache = DynamicCache()
        self.kw = dict(inputs_embeds=Mock(is_cuda=True, shape=(1, 1, 32), ndim=3),
                       past_key_values=self.cache, use_cache=True)

    def test_validate_once_replay_and_clear(self):
        expected = self.graph(**self.kw)
        self.assertIs(expected, self.decoder.forward.return_value)
        self.cache.length += 1
        fast = self.graph(**self.kw)
        self.assertIs(fast.past_key_values, self.cache)
        self.assertIs(fast.last_hidden_state, self.capture.return_value.replay.return_value)
        self.capture.return_value.buffer.publish.assert_called_once_with(self.cache, 7)
        self.assertEqual(self.decoder.forward.call_count, 1)
        self.graph.clear()
        self.graph(**self.kw)
        self.assertEqual(self.capture.call_count, 2)

    def test_unsupported_shapes_and_long_sequences_stay_native(self):
        self.graph(**self.kw, extra_option=True)
        self.kw["inputs_embeds"].shape = (1, 8, 32)
        self.graph(**self.kw)
        self.kw["inputs_embeds"].shape = (1, 1, 32)
        self.cache.length = self.graph.capacity
        self.graph(**self.kw)
        self.assertEqual(self.decoder.forward.call_count, 3)
        self.capture.assert_not_called()

    def test_mismatch_and_capture_failure_do_not_publish_any_cache(self):
        self.torch.equal.return_value = False
        self.assertIs(self.graph(**self.kw), self.decoder.forward.return_value)
        self.assertTrue(self.graph.disabled)
        self.graph(**self.kw)
        self.capture.assert_called_once()
        self.capture.return_value.buffer.publish.assert_not_called()
        self.capture.side_effect = RuntimeError("unsupported operation")
        graph = speech_graph.DecoderGraphs(self.decoder, "turbo")
        self.assertIs(graph(**self.kw), self.decoder.forward.return_value)
        self.assertTrue(graph.disabled)

    def test_qwen_uses_padded_positions_and_requires_valid_mask(self):
        graph = speech_graph.DecoderGraphs(self.decoder, "qwen3")
        self.kw.update(position_ids=Mock(), cache_position=Mock(), attention_mask=Mock(ndim=2, shape=(1, 5)))
        graph(**self.kw)
        self.capture.assert_not_called()
        self.kw["attention_mask"].shape = (1, 6)
        graph(**self.kw)
        self.capture.assert_called_once()

    def test_replay_failure_releases_graph_and_uses_native_cache(self):
        self.graph(**self.kw)
        self.capture.return_value.replay.side_effect = RuntimeError("replay failed")
        self.cache.length += 1
        self.assertIs(self.graph(**self.kw), self.decoder.forward.return_value)
        self.assertTrue(self.graph.disabled)
        self.assertEqual(self.graph.graphs, {})
        self.capture.return_value.buffer.publish.assert_not_called()

    def test_unknown_library_version_and_opt_out(self):
        with patch.object(speech_graph, "version", return_value="unknown"):
            self.assertIsNone(speech_graph.install(None, "qwen3"))
        with patch.dict(speech_graph.os.environ, HYPNO_DISABLE_DECODER_GRAPHS="1"):
            self.assertIsNone(speech_graph.install(None, "turbo"))

    def test_available_memory_uses_lower_estimate_and_reusable_blocks(self):
        mib = 2 ** 20
        self.torch.cuda.mem_get_info.return_value = (10500 * mib, 16311 * mib)
        self.torch.cuda.memory_allocated.return_value = 4100 * mib
        self.torch.cuda.memory_reserved.return_value = 4800 * mib
        with patch("run_session.query_vram_mib", return_value=(8000, 16311)) as query:
            self.assertEqual(render.available_speech_mib(), 9011)
            query.return_value = None
            self.assertIsNone(render.available_speech_mib())

    def test_worker_discards_both_graphs_before_ram_transfer(self):
        session = render.SpeechSession()
        session.model = Mock()
        session.identity = ("qwen3", "test")
        session.graphs = Mock()
        session.decoder_graphs = Mock()
        self.torch.cuda.memory_reserved.return_value = 0
        session.park()
        session.graphs.clear.assert_called_once()
        session.decoder_graphs.clear.assert_called_once()
        self.assertTrue(session.parked)


class TestScheduling(unittest.TestCase):
    def test_memory_limits_and_unknown_headroom(self):
        self.assertEqual(render.batch_limits("balanced", 9000), (12, 120))
        self.assertEqual(render.batch_limits("speed", 9000), (15, 135))
        self.assertEqual(render.batch_limits("speed", None), (12, 120))
        self.assertEqual(render.batch_limits("background", 9000)[0], 4)
        limit, budget = render.batch_limits("speed", 4000)
        lines = [render.SayEvent("word " * 10, i, "", 1, "serena") for i in range(15)]
        indices = list(range(15))
        self.assertEqual(len(render.batch_indices(indices, lines, limit, True, budget)), 5)
        self.assertEqual(len(render.batch_indices(indices, lines, 8, False, budget)), 8)
