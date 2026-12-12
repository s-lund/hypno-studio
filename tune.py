"""Benchmark local text-model placement. Run with Studio idle and its model unloaded."""
import argparse
import json
import statistics
import subprocess

import requests

import model_catalog as catalog
import run_session as session


def measure(llm, offset, port):
    url = f"http://127.0.0.1:{port}"
    cmd = session.llama_command(port, llm, offset=offset)
    session.LOG_DIR.mkdir(parents=True, exist_ok=True)
    log = session.LOG_DIR / f"tune-{llm}-{offset}.log"
    samples = []
    with log.open("wb") as stream:
        proc = subprocess.Popen(cmd, stdout=stream, stderr=subprocess.STDOUT)
        try:
            session.wait_for_llama_server(url, proc)
            if session.identify_llm(url) != llm:
                raise RuntimeError("Unexpected server on the benchmark port.")
            for i, count in enumerate((24, 96, 96)):
                response = requests.post(url + "/completion", json={
                    "prompt": f"{i}. Describe the soft and gentle breeze moving through the garden in at least five hundred words.",
                    "n_predict": count, "temperature": 0, "ignore_eos": True,
                    "seed": 7, "cache_prompt": False,
                }, timeout=150)
                response.raise_for_status()
                rate = response.json()["timings"]["predicted_per_second"]
                free = int(subprocess.check_output([
                    "nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"
                ], text=True, timeout=5).splitlines()[0])
                samples.append((rate, free))
        finally:
            session.stop_llama_server(proc)
    return {"offset": offset, "tokens_s": statistics.mean(s[0] for s in samples[1:]),
            "min_free_mib": min(s[1] for s in samples)}


def choose(results, min_free_mib=1280):
    safe = [r for r in results if r["min_free_mib"] >= min_free_mib]
    if not safe:
        raise RuntimeError("No placement retained enough GPU memory. Close other GPU apps and retry.")
    best = max(safe, key=lambda r: r["tokens_s"])
    # Avoid consuming extra VRAM for differences within normal run-to-run variation.
    similar = [r for r in safe if r["tokens_s"] >= best["tokens_s"] * 0.97]
    return max(similar, key=lambda r: r["min_free_mib"])


def tune(llm, port, apply, min_free_mib, reuse):
    vram = session.query_vram_mib()
    gpu = session.gpu_name()
    if not gpu or not vram or (not reuse and vram[1] - vram[0] < 11000):
        raise RuntimeError("Unload other models first. Tuning requires nvidia-smi and 11000 MiB free.")
    path = session.TUNING_DIR / f"{llm}.json"
    if reuse:
        profile = json.loads(path.read_text(encoding="utf-8"))
        if (profile["gpu"], profile["total_mib"], profile["ctx"]) != (gpu, vram[1], session.DEFAULT_CTX):
            raise RuntimeError("Hardware or context changed. Run again without --reuse.")
        results = profile["results"]
    else:
        if session.is_server_healthy(f"http://127.0.0.1:{port}"):
            raise RuntimeError("Benchmark port is in use.")
        results = []
        for offset in session.PLACEMENTS[llm]:
            print(f"Testing {llm} placement offset {offset} on {gpu}", flush=True)
            result = measure(llm, offset, port)
            results.append(result)
            print(result, flush=True)
    selected = choose(results, min_free_mib)
    print("Selected", selected)
    if apply:
        session.TUNING_DIR.mkdir(parents=True, exist_ok=True)
        profile = {"gpu": gpu, "total_mib": vram[1], "ctx": session.DEFAULT_CTX,
                   "offset": selected["offset"], "reserve_mib": min_free_mib, "results": results}
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(profile, indent=2) + "\n", encoding="utf-8")
        tmp.replace(path)
        print(f"Saved {path}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--llm", choices=[*catalog.LLMS, "both"], default="both")
    parser.add_argument("--port", type=int, default=18976)
    parser.add_argument("--apply", action="store_true", help="Save the selection locally for future launches")
    parser.add_argument("--min-free-mib", type=int, default=1280, help="Minimum measured VRAM headroom (default 1280)")
    parser.add_argument("--reuse", action="store_true", help="Reselect from existing measurements")
    args = parser.parse_args()
    if args.min_free_mib < 0:
        parser.error("--min-free-mib cannot be negative")
    for model in (catalog.LLMS if args.llm == "both" else [args.llm]):
        tune(model, args.port, args.apply, args.min_free_mib, args.reuse)
