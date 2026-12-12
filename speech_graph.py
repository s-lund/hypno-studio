"""Replay single-token SDPA inference for Studio's supported speech decoders."""
from importlib.metadata import PackageNotFoundError, version
import os
import weakref


# The pinned Qwen and Chatterbox inference paths consume only the final layer.
# Leave prompt processing, variable-length sampling and stopping to the libraries.
class DecodeBuffer:
    """Fixed addresses for graph replay. Only valid positions are visible to SDPA."""

    def __init__(self, past, capacity):
        def allocate(t):
            return t.new_zeros((*t.shape[:2], capacity, t.shape[3]))

        self.slots = [(allocate(layer.keys), allocate(layer.values)) for layer in past.layers]
        self.past = None
        self.length = 0

    def load(self, past, length):
        if self.past is not None and self.past() is past and length == self.length:
            return
        for layer, (k, v) in zip(past.layers, self.slots, strict=True):
            k[:, :, :length].copy_(layer.keys)
            v[:, :, :length].copy_(layer.values)
        self.past = weakref.ref(past)
        self.length = length

    def update(self, keys, values, layer_idx, cache_kwargs):
        k, v = self.slots[layer_idx]
        position = cache_kwargs["cache_position"]
        k.index_copy_(2, position, keys)
        v.index_copy_(2, position, values)
        return k, v

    def publish(self, past, length):
        # Preserve the growing DynamicCache interface for generation and native fallback.
        self.length = length
        for layer, (k, v) in zip(past.layers, self.slots, strict=True):
            layer.keys = k[:, :, :length]
            layer.values = v[:, :, :length]


class DecodeStep:
    def __init__(self, forward, kw, length, capacity):
        import torch

        x = kw["inputs_embeds"]
        self.buffer = DecodeBuffer(kw["past_key_values"], capacity)
        self.inputs = x.clone()
        self.position = torch.empty(1, device=x.device, dtype=torch.long)
        self.ids = kw["position_ids"].contiguous().clone() if "position_ids" in kw else self.position.view(1, 1)
        self.mask = torch.zeros(x.shape[0], 1, 1, capacity, device=x.device, dtype=torch.bool)
        self.prepare(kw, length)

        def step():
            return forward(inputs_embeds=self.inputs, attention_mask=self.mask, position_ids=self.ids,
                           cache_position=self.position, past_key_values=self.buffer, use_cache=True,
                           output_attentions=False, output_hidden_states=False).last_hidden_state

        stream = torch.cuda.Stream()
        stream.wait_stream(torch.cuda.current_stream())
        with torch.cuda.stream(stream):
            for _ in range(2):
                step()
        torch.cuda.current_stream().wait_stream(stream)
        self.graph = torch.cuda.CUDAGraph()
        with torch.cuda.graph(self.graph, stream=stream):
            self.output = step()

    def prepare(self, kw, length):
        self.buffer.load(kw["past_key_values"], length - 1)
        self.inputs.copy_(kw["inputs_embeds"])
        self.mask.zero_()
        valid = self.mask[:, 0, 0, :length]
        if "position_ids" in kw:
            # Qwen left-pads prompts and supplies per-item rotary positions.
            self.position.copy_(kw["cache_position"])
            self.ids.copy_(kw["position_ids"])
            valid.copy_(kw["attention_mask"])
        else:
            # English Chatterbox always generates one unpadded phrase.
            self.position.fill_(length - 1)
            valid.fill_(True)

    def replay(self, kw, length):
        self.prepare(kw, length)
        self.graph.replay()
        return self.output.clone()


class DecoderGraphs:
    """The worker runs one request at a time. Never reuse a graph after moving weights."""

    def __init__(self, model, engine):
        self.native = model.forward
        self.engine = engine
        self.capacity = 192 if engine == "qwen3" else 640
        self.graphs = {}
        self.disabled = False

    def clear(self):
        self.graphs.clear()

    def _supported(self, kw, length):
        if not 1 < length <= self.capacity or not kw.get("use_cache"):
            return False
        if self.engine == "qwen3":
            mask = kw.get("attention_mask")
            if set(kw) - {"input_ids", "attention_mask", "position_ids", "past_key_values", "inputs_embeds",
                          "use_cache", "output_attentions", "output_hidden_states", "cache_position"}:
                return False
            return (mask is not None and mask.ndim == 2 and mask.shape[1] == length
                    and kw.get("position_ids") is not None and kw.get("cache_position") is not None
                    and not kw.get("output_attentions"))
        allowed = {"inputs_embeds", "past_key_values", "use_cache", "return_dict",
                   "output_attentions", "output_hidden_states"}
        return set(kw) <= allowed

    def _disable(self, reason):
        self.disabled = True
        self.clear()
        print(f"Using native {self.engine} decoder ({reason}).")

    def __call__(self, *args, **kw):
        import torch
        from transformers.modeling_outputs import BaseModelOutputWithPast

        x = kw.get("inputs_embeds")
        past = kw.get("past_key_values")
        if (self.disabled or args or x is None or x.ndim != 3 or x.shape[1] != 1
                or not x.is_cuda or torch.is_grad_enabled() or type(past).__name__ != "DynamicCache"):
            return self.native(*args, **kw)
        length = past.get_seq_length() + 1
        if not self._supported(kw, length):
            return self.native(**kw)
        key = (x.shape, x.dtype, x.device)
        step = self.graphs.get(key)
        new = step is None
        try:
            if new:
                if len(self.graphs) >= 2:
                    self.graphs.pop(next(iter(self.graphs)))
                step = DecodeStep(self.native, kw, length, self.capacity)
            hidden = step.replay(kw, length)
        except Exception as exc:
            self._disable(exc)
            # No new position has been published to the native cache yet.
            return self.native(**kw)
        if new:
            expected = self.native(**kw)
            if not torch.equal(hidden, expected.last_hidden_state):
                self._disable("first step differed from native output")
            else:
                self.graphs[key] = step
                print(f"Verified {self.engine} decoder graph for batch {x.size(0)}.")
            return expected

        step.buffer.publish(past, length)
        # These inference callers consume only last_hidden_state or hidden_states[-1].
        return BaseModelOutputWithPast(last_hidden_state=hidden, hidden_states=(hidden,), past_key_values=past)


def install(model, engine):
    """Use only the tested library interfaces. Other versions keep native inference."""
    if os.getenv("HYPNO_DISABLE_DECODER_GRAPHS") == "1":
        return None
    qwen = engine == "qwen3"
    expected = ("qwen-tts", "0.1.1", "4.57.3") if qwen else ("chatterbox-tts", "0.1.7", "5.2.0")
    try:
        if version(expected[0]) != expected[1] or version("transformers") != expected[2]:
            return None
    except PackageNotFoundError:
        return None
    decoder = model.model.talker.model if qwen else model.t3.tfmr
    classes = {"qwen3": "Qwen3TTSTalkerModel", "chatterbox": "LlamaModel", "turbo": "GPT2Model"}
    if (type(decoder).__name__ != classes[engine] or decoder.training
            or decoder.config._attn_implementation != "sdpa" or getattr(decoder.config, "sliding_window", None)):
        return None
    graphs = DecoderGraphs(decoder, engine)
    decoder.forward = graphs
    return graphs
