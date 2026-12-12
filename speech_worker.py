"""Private, sequential render worker. No network listener. Parent closes stdin on exit."""
import json
import subprocess
import sys
import threading
import time
import uuid
from collections import deque
from pathlib import Path


class SpeechWorker:
    """Hold only one engine. The pipeline manager grants exclusive access per job."""

    def __init__(self, idle_seconds: int):
        self.idle_seconds = idle_seconds
        self._lock = threading.RLock()
        self._proc = None
        self._engine = None
        self._timer = None
        self._closed = False
        self.parked = False
        self.deadline = None

    @property
    def engine(self):
        with self._lock:
            if self._proc and self._proc.poll() is None:
                return self._engine
            return None

    @property
    def expires_in(self):
        with self._lock:
            return max(0, self.deadline - time.monotonic()) if self.deadline else None

    def stop(self, *, shutdown=False):
        with self._lock:
            if shutdown:
                self._closed = True
            if self._timer:
                self._timer.cancel()
                self._timer = None
            self.deadline = None
            proc, self._proc = self._proc, None
            self._engine = None
            self.parked = False
            if proc is not None:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait()
                proc.stdin.close()
                proc.stdout.close()

    def _expire(self):
        with self._lock:
            if self._timer is threading.current_thread():
                self.stop()

    def _begin(self, python, engine):
        with self._lock:
            if self._closed:
                raise RuntimeError("Studio is shutting down.")
            if self._timer:
                self._timer.cancel()
                self._timer = None
            self.deadline = None
            if self.engine != engine:
                self.stop()
                self._proc = subprocess.Popen(
                    [python, "-X", "utf8", "-u", str(Path(__file__).resolve())],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    encoding="utf-8", errors="replace", cwd=Path(__file__).resolve().parent,
                )
                self._engine = engine
            return self._proc

    def park(self):
        # Keep the expiry timer from racing the request and starting a new process.
        with self._lock:
            if not self.engine or self.parked:
                return
            try:
                for line in self.run(None, self.engine, None):
                    print(line)
            except (OSError, RuntimeError) as exc:
                print(f"Could not park the speech worker ({exc}). Releasing it.")
                self.stop()

    def run(self, python, engine, args, job=None):
        proc = self._begin(python, engine)
        marker = uuid.uuid4().hex
        tail = deque(maxlen=8)
        timeout = None
        success = False
        try:
            if job:
                with job.lock:
                    if job.cancel_event.is_set():
                        raise InterruptedError("Render cancelled.")
                    job.subprocess = proc
            else:
                timeout = threading.Timer(30 if args is None else 300, proc.kill)
                timeout.daemon = True
                timeout.start()
            proc.stdin.write(json.dumps({"args": args, "marker": marker}) + "\n")
            proc.stdin.flush()
            for raw in proc.stdout:
                line = raw.rstrip()
                if line.startswith(marker + " "):
                    success = line == marker + " 0"
                    break
                if line:
                    tail.append(line)
                    yield line
            if not success:
                raise RuntimeError("Speech worker stopped. " + "\n".join(tail))
        except Exception as exc:
            if job and job.cancel_event.is_set():
                raise InterruptedError("Render cancelled.") from exc
            raise
        finally:
            if timeout:
                timeout.cancel()
            if job:
                with job.lock:
                    job.subprocess = None
            with self._lock:
                if proc is self._proc:
                    self.parked = args is None
                    if success and self.idle_seconds:
                        self.deadline = time.monotonic() + self.idle_seconds
                        self._timer = threading.Timer(self.idle_seconds, self._expire)
                        self._timer.daemon = True
                        self._timer.start()
                    else:
                        self.stop()


def serve():
    from render import SpeechSession, main

    session = SpeechSession()
    for message in sys.stdin:
        request = json.loads(message)
        if request["args"] is None:
            session.park()
            code = 0
        else:
            code = main(request["args"], session)
        # Separate the response from library progress output, including partial lines.
        print(f"\n{request['marker']} {code}", flush=True)
        if code:
            break  # Discard model state after any failed request.


if __name__ == "__main__":
    serve()
