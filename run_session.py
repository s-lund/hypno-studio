#!/usr/bin/env python3
"""End-to-end hypnosis session pipeline: start LLM -> generate -> lint -> stop LLM -> render."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import requests

import audio_layers
import generate
import model_catalog as catalog
import vocal_echo

PROJECT_ROOT = Path(__file__).resolve().parent
LLAMA_SERVER_EXE = catalog.LLAMA_SERVER
DEFAULT_CTX = 16384
SCRIPTS_DIR = PROJECT_ROOT / "scripts"
OUTPUT_DIR = PROJECT_ROOT / "output"
LOG_DIR = PROJECT_ROOT / "downloads" / "logs"
TUNING_DIR = PROJECT_ROOT / "downloads" / "tuning"
# Qwen deltas are CPU expert blocks. Gemma deltas are MiB reserved by llama.cpp.
PLACEMENTS = {"qwen4": (0, 2, -1), "gemma4": (0, 640, -256)}


def gpu_name() -> str:
    try:
        return subprocess.check_output(
            ["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"],
            text=True, timeout=5,
        ).splitlines()[0].strip()
    except (OSError, subprocess.SubprocessError, IndexError):
        return ""


def placement_delta(llm, vram, ctx, *, prefer_speed=False):
    """Reuse a measured adjustment only on matching hardware and context."""
    if not vram or ctx != DEFAULT_CTX:
        return 0
    try:
        profile = json.loads((TUNING_DIR / f"{llm}.json").read_text(encoding="utf-8"))
        delta = profile["offset"]
        if (type(delta) is int and delta in PLACEMENTS[llm] and profile["total_mib"] == vram[1]
                and profile["gpu"] and profile["gpu"] == gpu_name() and profile["ctx"] == ctx):
            if prefer_speed:
                # Respect the user's measured headroom, but skip the 3% tie-break.
                candidates = [r for r in profile.get("results", [])
                              if type(r["offset"]) is int and r["offset"] in PLACEMENTS[llm]
                              and r["min_free_mib"] >= profile.get("reserve_mib", 1280)]
                if candidates:
                    delta = max(candidates, key=lambda r: r["tokens_s"])["offset"]
            if delta < 0 and vram[1] - vram[0] < 11000:
                return 0  # Keep the normal reserve when other apps are using substantial VRAM.
            return delta
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return 0


def query_vram_mib() -> tuple[int, int] | None:
    """Return (used_mib, total_mib) from nvidia-smi, or None if unavailable."""
    try:
        proc = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=memory.used,memory.total",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
        )
        line = proc.stdout.strip().splitlines()[0]
        used_s, total_s = [p.strip() for p in line.split(",")[:2]]
        return int(used_s), int(total_s)
    except Exception:
        return None


def print_vram(label: str) -> tuple[int, int] | None:
    vram = query_vram_mib()
    if vram:
        used, total = vram
        free = total - used
        print(f"[VRAM] {label}: {used} MiB used / {total} MiB total ({free} MiB free)")
    else:
        print(f"[VRAM] {label}: nvidia-smi unavailable")
    return vram


def is_server_healthy(base_url: str) -> bool:
    try:
        r = requests.get(f"{base_url.rstrip('/')}/health", timeout=0.5)
        if r.status_code == 200:
            return True
    except requests.RequestException:
        pass
    return False


def identify_llm(base_url: str) -> str | None:
    """Only reuse an external server if its advertised model matches our selection."""
    try:
        response = requests.get(f"{base_url.rstrip('/')}/v1/models", timeout=3)
        response.raise_for_status()
        ids = {Path(item["id"]).name for item in response.json()["data"]}
        for key in catalog.LLMS:
            if key in ids or catalog.llm_files(key)[0].name in ids:
                return key
    except (requests.RequestException, KeyError, TypeError, ValueError):
        pass
    return None


def llama_command(
    port: int, llm: catalog.LlmId = catalog.DEFAULT_LLM, ngl: int | None = None, ctx: int = DEFAULT_CTX,
    *, offset: int | None = None, profile: catalog.Profile = "balanced",
) -> list[str]:
    files = catalog.llm_files(llm)
    for path in (LLAMA_SERVER_EXE, *files):
        if not path.is_file():
            raise FileNotFoundError(f"Missing {path}. See README.md for model setup.")
    cmd = [
        str(LLAMA_SERVER_EXE), "-m", str(files[0]), "--alias", llm,
        "-c", str(ctx), "-np", "1", "-fa", "on", "-ctk", "q8_0", "-ctv", "q8_0",
        "--jinja", "--host", "127.0.0.1", "--port", str(port),
    ]
    vram = query_vram_mib() if ngl is None else None
    if offset is None:
        offset = placement_delta(llm, vram, ctx, prefer_speed=profile == "speed")
    if profile == "background":
        cmd.extend(["--prio", "-1", "--threads", str(max(1, (os.cpu_count() or 4) // 4))])
        offset += 4 if llm == "qwen4" else 1536
    if llm == "qwen4":
        # llama.cpp b13146 cannot auto-fit with an explicit tensor override.
        # Keep the 11.5 GB PLE table on the CPU. Reserve room for dense layers,
        # KV, scratch and desktop use, then spend the rest on routed experts.
        cmd.extend(["-ot", "per_layer_token_embd=CPU", "--fit", "off"])
        if ngl is not None:
            cmd.extend(["-ngl", str(ngl)])
        else:
            free = vram[1] - vram[0] if vram else 12 * 1024
            # 40 active blocks. The last eight contain 562 MiB of experts
            # each, earlier ones at most 464 MiB in this specific quant.
            budget = free - 5500 - max(0, ctx - DEFAULT_CTX) // 16
            on_gpu = min(8, max(0, budget // 562))
            on_gpu += max(0, (budget - 8 * 562) // 464)
            on_cpu = max(0, min(40, 40 - on_gpu + (offset if on_gpu else 0)))
            cmd.extend(["-ngl", "all", "--n-cpu-moe", str(on_cpu)])
    elif ngl is not None:
        cmd.extend(["-ngl", str(ngl), "--fit", "off"])
    else:
        # WDDM can report more free memory to CUDA than is physically free.
        # Reserve desktop usage as well as headroom for the CUDA runtime.
        margin = max(1536, vram[0] + 384 + offset) if vram else 3328
        cmd.extend(["--fit", "on", "--fit-target", str(margin)])
    return cmd


def start_llama_server(
    port: int, ngl: int | None = None, ctx: int = DEFAULT_CTX, llm: catalog.LlmId = catalog.DEFAULT_LLM,
    profile: catalog.Profile = "balanced",
) -> tuple[subprocess.Popen[bytes], Path]:
    cmd = llama_command(port, llm, ngl, ctx, profile=profile)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log_path = LOG_DIR / f"llama-{llm}-{port}.log"
    print(f"Starting {catalog.LLMS[llm]} (GPU layers {ngl if ngl is not None else 'auto'}, context {ctx}, port {port})...")
    print(f"Server log: {log_path}")
    log_file = open(log_path, "wb")
    creationflags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
    with log_file:
        proc = subprocess.Popen(
            cmd, stdout=log_file, stderr=subprocess.STDOUT,
            cwd=str(PROJECT_ROOT), creationflags=creationflags,
        )
    return proc, log_path


def wait_for_llama_server(
    base_url: str,
    proc: subprocess.Popen[bytes] | None,
    timeout_s: float = 240.0,
) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if proc is not None and proc.poll() is not None:
            raise RuntimeError(
                f"llama-server exited prematurely with code {proc.returncode}. "
                f"Check the server log in {LOG_DIR}."
            )
        if is_server_healthy(base_url):
            print(f"llama-server is healthy at {base_url}.")
            return
        time.sleep(2.0)
    raise RuntimeError(f"Timed out waiting {timeout_s:.0f}s for llama-server at {base_url}.")


def stop_llama_server(proc: subprocess.Popen[bytes]) -> None:
    """Only stop the child we own. Other apps may have their own llama-server."""
    before = print_vram("Before stopping llama-server")

    if proc.poll() is None:
        print(f"Stopping llama-server (PID {proc.pid})...")
        proc.terminate()
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=10)

    # Wait briefly for WDDM/CUDA to reclaim VRAM and verify via nvidia-smi
    deadline = time.monotonic() + 15.0
    after = query_vram_mib()
    while time.monotonic() < deadline and before and after:
        if after[0] < before[0] - 500 or after[1] - after[0] >= 6000:
            break
        time.sleep(1.0)
        after = query_vram_mib()

    print_vram("After stopping llama-server")


def run_stage(cmd: list[str], stage_name: str) -> None:
    print(f"\n=== Stage: {stage_name} ===")
    print("+", " ".join(cmd))
    res = subprocess.run(cmd, cwd=str(PROJECT_ROOT))
    if res.returncode != 0:
        raise RuntimeError(f"Stage '{stage_name}' failed with exit code {res.returncode}.")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run the hypnosis audio pipeline end-to-end or by individual stage."
    )
    parser.add_argument(
        "input_path", nargs="?",
        type=Path,
        help="Path to a session brief (.md) or an existing script (.txt when skipping generation)",
    )
    parser.add_argument(
        "--only",
        choices=["generate", "lint", "render"],
        default=None,
        help="Run only a single stage",
    )
    parser.add_argument("--skip-generate", action="store_true", help="Skip LLM script generation")
    parser.add_argument("--skip-lint", action="store_true", help="Skip lint stage")
    parser.add_argument("--skip-render", action="store_true", help="Skip TTS rendering stage")

    # LLM / generate options
    parser.add_argument("--llm", choices=catalog.LLMS, default=catalog.DEFAULT_LLM)
    parser.add_argument("--ctx", type=int, default=DEFAULT_CTX, help="Context window in tokens")
    parser.add_argument("--serve", action="store_true", help="Run the selected text model in the foreground")
    parser.add_argument("--port", type=int, default=8080, help="llama-server port (default: 8080)")
    parser.add_argument("--ngl", type=int, default=None, help="Override GPU layers (-ngl)")
    parser.add_argument(
        "--style",
        choices=["classic", "mantra", "identity"],
        default=None,
        help="Session style: classic (guided trance), mantra (framing & repetition), or identity ('you are' statements). Defaults to the brief's Session style header, or classic.",
    )
    parser.add_argument(
        "--length",
        choices=list(generate.LENGTH_PRESETS),
        default="standard",
        help="Scale target length: short, standard, long, or extended (default: standard)",
    )
    parser.add_argument("--parts", nargs="+", choices=generate.SESSION_PARTS,
                        help="Select one or more session parts in playback order")
    parser.add_argument("--compact", action="store_true", help="Use compact system prompt")
    parser.add_argument(
        "--section",
        action="append",
        default=None,
        help="Generate only named section(s) from the brief",
    )
    parser.add_argument("--stream-print", action="store_true", help="Stream LLM output to stdout")

    # Script / output path overrides
    parser.add_argument("--script", type=Path, default=None, help="Explicit script path")
    parser.add_argument("-o", "--output", type=Path, default=None, help="Explicit output MP3 path")

    # Render options
    parser.add_argument("--profile", choices=catalog.PROFILES, default="balanced")
    parser.add_argument("--tts", choices=catalog.TTS, default="qwen3")
    parser.add_argument("--voice", help="Speaker ID for the selected speech model")
    parser.add_argument("--exaggeration", type=float, default=0.5, help="Chatterbox expression (0.25–1)")
    parser.add_argument("--cfg-weight", type=float, default=0.5, help="Chatterbox guidance (0.1–1)")
    parser.add_argument(
        "--bed",
        choices=["none", "pink", "binaural"],
        default="none",
        help="Optional background bed (default: none)",
    )
    parser.add_argument("--beat", type=float, default=6.0, help="Binaural beat Hz (default: 6.0)")
    parser.add_argument("--reverb", action="store_true", help="Apply light vocal reverb")
    vocal_echo.add_arguments(parser)
    audio_layers.add_arguments(parser)
    parser.add_argument("--flac", action="store_true", help="Also export FLAC")
    parser.add_argument("--keep-chunks", action="store_true", help="Save per-line WAV chunks")
    parser.add_argument("--check", action="store_true", help="Verify chunks with faster-whisper")
    parser.add_argument("--line-gap", type=float, default=0.6, help="Default line gap (seconds)")
    parser.add_argument("--para-gap", type=float, default=1.2, help="Paragraph gap (seconds)")

    args = parser.parse_args()
    if args.echo:
        try:
            vocal_echo.Echo(args.echo_delay_ms, args.echo_db, args.echo_repeats).validate()
        except ValueError as exc:
            parser.error(str(exc))
    try:
        audio_layers.binaural_from_options(args)
        audio_layers.pulse_from_options(args)
    except ValueError as exc:
        parser.error(str(exc))

    if args.serve:
        return subprocess.call(llama_command(args.port, args.llm, args.ngl, args.ctx, profile=args.profile))
    if args.input_path is None:
        parser.error("input_path is required unless using --serve")
    if not args.input_path.exists():
        print(f"ERROR: Input file not found: {args.input_path}", file=sys.stderr)
        return 1

    do_gen = not args.skip_generate
    do_lint = not args.skip_lint
    do_render = not args.skip_render

    if args.only == "generate":
        do_gen, do_lint, do_render = True, False, False
    elif args.only == "lint":
        do_gen, do_lint, do_render = False, True, False
    elif args.only == "render":
        do_gen, do_lint, do_render = False, False, True

    effective_style = (
        args.style
        or (generate.parse_brief_style(args.input_path) if args.input_path.suffix.lower() == ".md" else None)
        or "classic"
    )

    # If user passed a .txt script directly and didn't request generate, use it as the script
    if args.input_path.suffix.lower() == ".txt" and not do_gen:
        script_path = args.script or args.input_path
    else:
        try:
            script_path = args.script or SCRIPTS_DIR / generate.default_script_name(args.input_path, effective_style, args.parts)
        except ValueError as exc:
            parser.error(str(exc))

    output_mp3 = args.output or (OUTPUT_DIR / f"{script_path.stem}.mp3")
    base_url = f"http://127.0.0.1:{args.port}"
    python_exe = sys.executable

    server_proc: subprocess.Popen[bytes] | None = None
    try:
        server_running = (do_gen or do_render) and is_server_healthy(base_url)
        cache_only = server_running and do_render and not do_gen and not args.check
        if server_running and do_render and not cache_only:
            raise RuntimeError(f"Stop the external server at {base_url} before running a session with speech.")
        if do_gen:
            if server_running:
                if identify_llm(base_url) != args.llm:
                    raise RuntimeError(f"Stop the other model at {base_url} before selecting {args.llm}.")
                print(f"Reusing already-running llama-server at {base_url}.")
            else:
                server_proc, _ = start_llama_server(port=args.port, ngl=args.ngl, ctx=args.ctx, llm=args.llm, profile=args.profile)
                wait_for_llama_server(base_url, server_proc)
                print_vram("llama-server loaded")

            gen_cmd = [
                python_exe,
                str(PROJECT_ROOT / "generate.py"),
                str(args.input_path),
                "-o",
                str(script_path),
                "--base-url",
                base_url,
                "--style",
                effective_style,
            ]
            if args.length != "standard":
                gen_cmd.extend(["--length", args.length])
            if args.parts:
                gen_cmd.extend(["--parts", *args.parts])
            if args.compact:
                gen_cmd.append("--compact")
            if args.stream_print:
                gen_cmd.append("--stream-print")
            if args.section:
                for sec in args.section:
                    gen_cmd.extend(["--section", sec])

            run_stage(gen_cmd, "Generate Script (LLM)")

        if do_lint:
            lint_cmd = [python_exe, str(PROJECT_ROOT / "lint.py"), str(script_path), "--style", effective_style]
            run_stage(lint_cmd, "Lint Script")

        # Always stop llama-server BEFORE loading TTS into VRAM
        if do_render:
            if server_proc is not None:
                stop_llama_server(server_proc)
                server_proc = None
            else:
                print_vram("Before TTS render")

            render_cmd = [
                python_exe if cache_only else catalog.render_python(args.tts),
                str(PROJECT_ROOT / "render.py"),
                str(script_path),
                "-o",
                str(output_mp3),
                "--voice",
                args.voice or catalog.DEFAULT_VOICES[args.tts],
                "--tts", args.tts, "--profile", args.profile,
                "--exaggeration", str(args.exaggeration),
                "--cfg-weight", str(args.cfg_weight),
                "--bed",
                args.bed,
                "--beat",
                str(args.beat),
                "--line-gap",
                str(args.line_gap),
                "--para-gap",
                str(args.para_gap),
            ]
            if cache_only:
                print("External model loaded. Only cached audio can be remixed until you stop the server.")
                render_cmd.append("--cache-only")
            if args.reverb:
                render_cmd.append("--reverb")
            render_cmd.extend(vocal_echo.cli_args(args))
            render_cmd.extend(audio_layers.cli_args(args))
            if args.flac:
                render_cmd.append("--flac")
            if args.keep_chunks:
                render_cmd.append("--keep-chunks")
            if args.check:
                render_cmd.append("--check")

            run_stage(render_cmd, f"Render Audio ({catalog.TTS[args.tts]})")
            print(f"\nSession finished: {output_mp3}")

    except Exception as exc:
        print(f"\nERROR: {exc}", file=sys.stderr)
        return 1
    finally:
        if server_proc is not None and server_proc.poll() is None:
            stop_llama_server(server_proc)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
