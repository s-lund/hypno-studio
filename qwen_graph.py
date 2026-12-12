"""Accelerate Qwen3-TTS's fixed-length residual code prediction on CUDA.

The top-level autoregressive loop and all sampling outside the predictor remain
with Qwen. Guard the fast path against library and generation setting changes.
"""
from types import SimpleNamespace


def _predict(predictor, inputs, steps, temperature, top_k):
    import torch

    ids, past, tokens = None, None, []
    for step in range(steps):
        result = predictor(
            inputs_embeds=inputs if step == 0 else None, input_ids=ids,
            generation_steps=step, past_key_values=past, use_cache=True,
            attention_mask={"full_attention": None},
        )
        past = result.past_key_values
        logits = result.logits[:, -1].float() / temperature
        cutoff = torch.topk(logits, top_k).values[:, -1:]
        scores = logits.masked_fill(logits < cutoff, -float("inf"))
        ids = torch.multinomial(scores.softmax(dim=-1), num_samples=1)
        tokens.append(ids)
    return torch.cat(tokens, dim=1)


class PredictorGraphs:
    """Cache two batch shapes and require a seeded match with native generation."""

    def __init__(self, predictor):
        self.predictor = predictor
        self.native = predictor.generate
        self.graphs = {}
        self.disabled = False

    def clear(self):
        self.graphs.clear()

    def _capture(self, x, params):
        import torch

        if len(self.graphs) >= 2:
            self.graphs.pop(next(iter(self.graphs)))
        static = x.clone()
        stream = torch.cuda.Stream()
        stream.wait_stream(torch.cuda.current_stream())
        with torch.cuda.stream(stream):
            for _ in range(2):
                _predict(self.predictor, static, *params)
        torch.cuda.current_stream().wait_stream(stream)
        graph = torch.cuda.CUDAGraph()
        with torch.cuda.graph(graph, stream=stream):
            output = _predict(self.predictor, static, *params)
        return graph, static, output

    def __call__(self, *args, **kw):
        import torch

        x = kw.get("inputs_embeds")
        if (self.disabled or args or x is None or not x.is_cuda or x.shape[1] != 2
                or not kw.get("do_sample") or kw.get("top_p") != 1.0 or not kw.get("return_dict_in_generate")
                or kw.get("max_new_tokens") != 15 or kw.get("top_k") != 50 or kw.get("temperature") != 0.9
                or set(kw) - {"inputs_embeds", "max_new_tokens", "do_sample", "top_p", "top_k",
                              "temperature", "output_hidden_states", "return_dict_in_generate"}):
            return self.native(*args, **kw)
        key = (x.shape, x.dtype, x.device)
        if key not in self.graphs:
            try:
                with torch.random.fork_rng(devices=[x.device.index]):
                    params = (kw["max_new_tokens"], kw["temperature"], kw["top_k"])
                    graph, static, output = self._capture(x, params)
                    state = torch.cuda.get_rng_state(x.device)
                    expected = self.native(**kw).sequences
                    torch.cuda.set_rng_state(state, x.device)
                    graph.replay()
                    if not torch.equal(output, expected):
                        raise ValueError("Predictor tokens did not match native output")
                    self.graphs[key] = (graph, static, output)
                    print(f"CUDA graph verified for batch {x.size(0)}.")
            except Exception as exc:
                self.disabled = True
                self.clear()
                print(f"Using native Qwen predictor ({exc}).")
                return self.native(**kw)
        graph, static, output = self.graphs[key]
        static.copy_(x)
        graph.replay()
        return SimpleNamespace(sequences=output.clone())


def install(model):
    predictor = getattr(getattr(model.model, "talker", None), "code_predictor", None)
    if not callable(getattr(predictor, "generate", None)):
        return None
    wrapper = PredictorGraphs(predictor)
    predictor.generate = wrapper
    return wrapper
