#!/usr/bin/env python3
"""End-to-end hypnosis session pipeline: start LLM -> generate -> lint -> stop LLM -> render."""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import requests

PROJECT_ROOT = Path(__file__).resolve().parent
START_LLM_PS1 = PROJECT_ROOT / "start_llm.ps1"
LLAMA_SERVER_EXE = PROJECT_ROOT / "bin" / "llama" / "llama-server.exe"
DEFAULT_MODEL_GGUF = PROJECT_ROOT / "models" / "gemma-4-31B-it-abliterated-Q4_K_M.gguf"
SCRIPTS_DIR = PROJECT_ROOT / "scripts"
OUTPUT_DIR = PROJECT_ROOT / "output"
LOG_DIR = PROJECT_ROOT / "downloads" / "logs"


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
        r = requests.get(f"{base_url.rstrip('/')}/health", timeout=2)
        if r.status_code == 200:
            return True
    except requests.RequestException:
        pass
    return False


def read_ngl_from_start_script(default_ngl: int = 33) -> int:
    if START_LLM_PS1.exists():
        text = START_LLM_PS1.read_text(encoding="utf-8")
        m = re.search(r"-ngl\s+(\d+)", text)
        if m:
            return int(m.group(1))
    return default_ngl


def start_llama_server(
    port: int,
    ngl: int | None = None,
    ctx: int = 32768,
    model_path: Path = DEFAULT_MODEL_GGUF,
) -> tuple[subprocess.Popen[bytes], Path]:
    if not LLAMA_SERVER_EXE.exists():
        raise FileNotFoundError(f"llama-server.exe not found at {LLAMA_SERVER_EXE}")
    if not model_path.exists():
        raise FileNotFoundError(f"GGUF model not found at {model_path}")

    use_ngl = ngl if ngl is not None else read_ngl_from_start_script()
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log_path = LOG_DIR / "llama-server.log"

    cmd = [
        str(LLAMA_SERVER_EXE),
        "-m",
        str(model_path),
        "-c",
        str(ctx),
        "-ngl",
        str(use_ngl),
        "-fa",
        "on",
        "-ctk",
        "q8_0",
        "-ctv",
        "q8_0",
        "--jinja",
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
    ]
    print(f"Starting llama-server (-ngl {use_ngl}, -c {ctx}, port {port})...")
    print(f"Server log: {log_path}")
    log_file = open(log_path, "wb")
    creationflags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
    proc = subprocess.Popen(
        cmd,
        stdout=log_file,
        stderr=subprocess.STDOUT,
        cwd=str(PROJECT_ROOT),
        creationflags=creationflags,
    )
    proc._hypno_log_file = log_file  # type: ignore[attr-defined]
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
                f"Check {LOG_DIR / 'llama-server.log'}."
            )
        if is_server_healthy(base_url):
            print(f"llama-server is healthy at {base_url}.")
            return
        time.sleep(2.0)
    raise RuntimeError(f"Timed out waiting {timeout_s:.0f}s for llama-server at {base_url}.")


def stop_llama_server(proc: subprocess.Popen[bytes] | None, kill_any_running: bool = True) -> None:
    """Stop llama-server and confirm VRAM is released."""
    before = print_vram("Before stopping llama-server")

    if proc is not None and proc.poll() is None:
        print(f"Stopping llama-server (PID {proc.pid})...")
        proc.terminate()
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=10)

    if proc is not None:
        lf = getattr(proc, "_hypno_log_file", None)
        if lf is not None:
            lf.close()

    # Ensure no stray llama-server.exe remains in VRAM before TTS loads
    if kill_any_running and os.name == "nt":
        check = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq llama-server.exe", "/NH"],
            capture_output=True,
            text=True,
            check=False,
        )
        if "llama-server.exe" in check.stdout:
            print("Stopping existing llama-server.exe process so VRAM is free for TTS...")
            subprocess.run(
                ["taskkill", "/IM", "llama-server.exe", "/F"],
                capture_output=True,
                check=False,
            )

    # Wait briefly for WDDM/CUDA to reclaim VRAM and verify via nvidia-smi
    deadline = time.monotonic() + 15.0
    after = query_vram_mib()
    while time.monotonic() < deadline and before and after:
        if after[0] < before[0] - 500 or after[1] - after[0] >= 6000:
            break
        time.sleep(1.0)
        after = query_vram_mib()

    print_vram("After stopping llama-server (ready for TTS)")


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
        "input_path",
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
    parser.add_argument("--port", type=int, default=8080, help="llama-server port (default: 8080)")
    parser.add_argument("--ngl", type=int, default=None, help="Override GPU layers (-ngl)")
    parser.add_argument(
        "--style",
        choices=["classic", "mantra", "identity"],
        default="classic",
        help="Session style: classic (guided trance), mantra (framing & repetition), or identity ('you are' statements)",
    )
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
    parser.add_argument("--voice", default="serena", help="Default TTS speaker (default: serena)")
    parser.add_argument(
        "--bed",
        choices=["none", "pink", "binaural"],
        default="none",
        help="Optional background bed (default: none)",
    )
    parser.add_argument("--beat", type=float, default=6.0, help="Binaural beat Hz (default: 6.0)")
    parser.add_argument("--reverb", action="store_true", help="Apply light vocal reverb")
    parser.add_argument("--flac", action="store_true", help="Also export FLAC")
    parser.add_argument("--keep-chunks", action="store_true", help="Save per-line WAV chunks")
    parser.add_argument("--check", action="store_true", help="Verify chunks with faster-whisper")
    parser.add_argument("--line-gap", type=float, default=0.6, help="Default line gap (seconds)")
    parser.add_argument("--para-gap", type=float, default=1.2, help="Paragraph gap (seconds)")

    args = parser.parse_args()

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

    # If user passed a .txt script directly and didn't request generate, use it as the script
    if args.input_path.suffix.lower() == ".txt" and not do_gen:
        script_path = args.script or args.input_path
    else:
        script_path = args.script or (SCRIPTS_DIR / f"{args.input_path.stem}.txt")

    output_mp3 = args.output or (OUTPUT_DIR / f"{script_path.stem}.mp3")
    base_url = f"http://127.0.0.1:{args.port}"
    python_exe = sys.executable

    server_proc: subprocess.Popen[bytes] | None = None
    try:
        if do_gen:
            if is_server_healthy(base_url):
                print(f"Reusing already-running llama-server at {base_url}.")
            else:
                server_proc, _ = start_llama_server(port=args.port, ngl=args.ngl)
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
                args.style,
            ]
            if args.compact:
                gen_cmd.append("--compact")
            if args.stream_print:
                gen_cmd.append("--stream-print")
            if args.section:
                for sec in args.section:
                    gen_cmd.extend(["--section", sec])

            run_stage(gen_cmd, "Generate Script (LLM)")

        if do_lint:
            lint_cmd = [python_exe, str(PROJECT_ROOT / "lint.py"), str(script_path)]
            run_stage(lint_cmd, "Lint Script")

        # Always stop llama-server BEFORE loading TTS into VRAM
        if do_render:
            if server_proc is not None or is_server_healthy(base_url):
                stop_llama_server(server_proc, kill_any_running=True)
                server_proc = None
            else:
                print_vram("Before TTS render")

            render_cmd = [
                python_exe,
                str(PROJECT_ROOT / "render.py"),
                str(script_path),
                "-o",
                str(output_mp3),
                "--voice",
                args.voice,
                "--bed",
                args.bed,
                "--beat",
                str(args.beat),
                "--line-gap",
                str(args.line_gap),
                "--para-gap",
                str(args.para_gap),
            ]
            if args.reverb:
                render_cmd.append("--reverb")
            if args.flac:
                render_cmd.append("--flac")
            if args.keep_chunks:
                render_cmd.append("--keep-chunks")
            if args.check:
                render_cmd.append("--check")

            run_stage(render_cmd, "Render Audio (Qwen3-TTS)")
            print(f"\nSession finished: {output_mp3}")

    except Exception as exc:
        print(f"\nERROR: {exc}", file=sys.stderr)
        return 1
    finally:
        if server_proc is not None and server_proc.poll() is None:
            stop_llama_server(server_proc, kill_any_running=False)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
