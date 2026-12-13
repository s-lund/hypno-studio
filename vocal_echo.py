"""Vocal delay shared by both CLIs and Studio. No model or GPU dependencies."""
from __future__ import annotations

from typing import NamedTuple


class Echo(NamedTuple):
    delay_ms: int
    db: float
    repeats: int

    def validate(self):
        if not isinstance(self.delay_ms, int) or not 40 <= self.delay_ms <= 2000:
            raise ValueError("Echo delay must be 40–2000 milliseconds.")
        if not -36 <= self.db <= -6:
            raise ValueError("First echo level must be between -36 and -6 dB.")
        if not isinstance(self.repeats, int) or not 1 <= self.repeats <= 6:
            raise ValueError("Choose 1–6 echo repeats.")

    def apply(self, voice, sr):
        """Mix delayed copies of the original track, retaining the final decay."""
        import numpy as np

        self.validate()
        delay = max(1, round(sr * self.delay_ms / 1000))
        mixed = np.zeros(len(voice) + delay * self.repeats, dtype=np.float32)
        mixed[:len(voice)] = voice
        gain = 10 ** (self.db / 20)
        # Bound temporary allocations even on long sessions.
        block = 1 << 20
        for repeat in range(1, self.repeats + 1):
            offset = repeat * delay
            for start in range(0, len(voice), block):
                part = voice[start:start + block]
                mixed[offset + start:offset + start + len(part)] += part * gain
            gain *= 0.5
        peak = max(float(mixed.max()), -float(mixed.min()))
        if peak > 0.98:
            mixed *= 0.98 / peak
        return mixed


LONG = Echo(1000, -21, 4)
SHORT = Echo(40, -23, 3)


def add_arguments(parser):
    parser.add_argument("--echo", action="store_true", help="Add fading repeats to the voice only")
    parser.add_argument("--echo-delay-ms", type=int, default=LONG.delay_ms,
                        help="Delay between repeats in milliseconds (40–2000, default 1000)")
    parser.add_argument("--echo-db", type=float, default=LONG.db,
                        help="First echo relative to the voice in dB (-36 to -6, default -21)")
    parser.add_argument("--echo-repeats", type=int, default=LONG.repeats,
                        help="Number of repeats (1–6, default 4). Each repeat is about 6 dB quieter.")


def cli_args(options):
    if not options.echo:
        return []
    return ["--echo", "--echo-delay-ms", str(options.echo_delay_ms),
            "--echo-db", str(options.echo_db), "--echo-repeats", str(options.echo_repeats)]
