"""Stereo binaural beats and rhythmic pulse synthesis shared by CLIs and Studio.

No model or GPU dependencies.
"""
from __future__ import annotations

import io
import math
from typing import Literal, NamedTuple

PulseShape = Literal["soft", "isochronic", "thump"]
PULSE_SHAPES: tuple[PulseShape, ...] = ("soft", "isochronic", "thump")

# Bound temporary allocations even on two-hour sessions (~43 s at 24 kHz).
_BLOCK = 1 << 20


def _is_finite_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def _apply_smooth_fades(audio, sr: int, fade_in_s: float = 3.0, fade_out_s: float = 4.0) -> None:
    """Apply smooth raised-cosine fade-in and fade-out in place."""
    import numpy as np

    n = audio.shape[0]
    dur_s = n / float(sr)
    fi_n = int(sr * min(fade_in_s, dur_s * 0.25))
    fo_n = int(sr * min(fade_out_s, dur_s * 0.30))
    if fi_n > 1:
        ramp = 0.5 * (1.0 - np.cos(np.linspace(0.0, math.pi, fi_n, dtype=np.float32)))
        if audio.ndim == 1:
            audio[:fi_n] *= ramp
        else:
            audio[:fi_n, :] *= ramp[:, None]
    if fo_n > 1:
        ramp = 0.5 * (1.0 - np.cos(np.linspace(0.0, math.pi, fo_n, dtype=np.float32)))
        if audio.ndim == 1:
            audio[-fo_n:] *= ramp[::-1]
        else:
            audio[-fo_n:, :] *= ramp[::-1, None]


def _loop_crossfade(audio, n_samples: int, sr: int):
    """Blend trailing overlap into the start when frequencies do not divide the loop length."""
    import numpy as np

    extra = audio.shape[0] - n_samples
    if extra <= 1:
        return audio[:n_samples]
    out = audio[:n_samples].copy()
    w = 0.5 * (1.0 - np.cos(np.linspace(0.0, math.pi, extra, dtype=np.float32)))
    if out.ndim == 1:
        out[:extra] = out[:extra] * w + audio[n_samples:] * (1.0 - w)
    else:
        out[:extra, :] = out[:extra, :] * w[:, None] + audio[n_samples:, :] * (1.0 - w[:, None])
    return out


class BinauralBeats(NamedTuple):
    beat_hz: float
    carrier_hz: float
    db: float

    def validate(self) -> None:
        if not _is_finite_number(self.beat_hz) or not 0.5 <= float(self.beat_hz) <= 40.0:
            raise ValueError("Binaural beat frequency must be 0.5–40 Hz.")
        if not _is_finite_number(self.carrier_hz) or not 80.0 <= float(self.carrier_hz) <= 500.0:
            raise ValueError("Binaural carrier pitch must be 80–500 Hz.")
        if not _is_finite_number(self.db) or not -45.0 <= float(self.db) <= -6.0:
            raise ValueError("Binaural volume must be between -45 and -6 dB.")

    def channel_frequencies(self) -> tuple[float, float]:
        half = float(self.beat_hz) / 2.0
        carrier = float(self.carrier_hz)
        return carrier - half, carrier + half

    def generate(self, n_samples: int, sr: int, *, fade: bool = True, loop: bool = False):
        """Generate stereo binaural beats normalized to unit RMS."""
        import numpy as np

        self.validate()
        if n_samples <= 0:
            return np.zeros((0, 2), dtype=np.float32)

        f_left, f_right = self.channel_frequencies()
        dur_s = n_samples / float(sr)
        exact_loop = (
            loop
            and abs(f_left * dur_s - round(f_left * dur_s)) < 1e-6
            and abs(f_right * dur_s - round(f_right * dur_s)) < 1e-6
        )
        xf = min(int(sr * 0.025), n_samples // 4) if (loop and not exact_loop) else 0
        total = n_samples + xf

        out = np.empty((total, 2), dtype=np.float32)
        w_left = 2.0 * math.pi * f_left / float(sr)
        w_right = 2.0 * math.pi * f_right / float(sr)
        sum_sq = 0.0
        for start in range(0, total, _BLOCK):
            end = min(start + _BLOCK, total)
            idx = np.arange(start, end, dtype=np.float64)
            left = np.sin(w_left * idx).astype(np.float32)
            right = np.sin(w_right * idx).astype(np.float32)
            out[start:end, 0] = left
            out[start:end, 1] = right
            if start < n_samples:
                take = min(end, n_samples) - start
                sum_sq += float(np.sum(left[:take].astype(np.float64) ** 2))
                sum_sq += float(np.sum(right[:take].astype(np.float64) ** 2))

        if xf:
            out = _loop_crossfade(out, n_samples, sr)
            sum_sq = float(np.sum(out.astype(np.float64) ** 2))

        rms = math.sqrt(sum_sq / (2.0 * n_samples)) + 1e-12
        out *= np.float32(1.0 / rms)
        if fade and not loop:
            _apply_smooth_fades(out, sr)
        return out


class Pulse(NamedTuple):
    rate_hz: float
    carrier_hz: float
    depth: float
    shape: PulseShape
    db: float

    def validate(self) -> None:
        if not _is_finite_number(self.rate_hz) or not 0.5 <= float(self.rate_hz) <= 40.0:
            raise ValueError("Pulse rate must be 0.5–40 Hz.")
        if not _is_finite_number(self.carrier_hz) or not 60.0 <= float(self.carrier_hz) <= 500.0:
            raise ValueError("Pulse tone pitch must be 60–500 Hz.")
        if not _is_finite_number(self.depth) or not 0.2 <= float(self.depth) <= 1.0:
            raise ValueError("Pulse depth must be 20–100%.")
        if self.shape not in PULSE_SHAPES:
            raise ValueError(f"Pulse shape must be one of: {', '.join(PULSE_SHAPES)}.")
        if not _is_finite_number(self.db) or not -45.0 <= float(self.db) <= -6.0:
            raise ValueError("Pulse volume must be between -45 and -6 dB.")

    def _envelope(self, phase):
        import numpy as np

        if self.shape == "soft":
            wave = 0.5 * (1.0 - np.cos(2.0 * math.pi * phase))
        elif self.shape == "isochronic":
            edge = 0.12
            wave = np.zeros_like(phase)
            rise = phase < edge
            hold = (phase >= edge) & (phase < 0.5)
            fall = (phase >= 0.5) & (phase < 0.5 + edge)
            wave[rise] = 0.5 * (1.0 - np.cos(math.pi * phase[rise] / edge))
            wave[hold] = 1.0
            wave[fall] = 0.5 * (1.0 + np.cos(math.pi * (phase[fall] - 0.5) / edge))
        else:  # thump: fast smooth rise, warm decay, quiet rest
            attack = 0.06
            decay_end = 0.45
            wave = np.zeros_like(phase)
            rise = phase < attack
            decay = (phase >= attack) & (phase < decay_end)
            wave[rise] = 0.5 * (1.0 - np.cos(math.pi * phase[rise] / attack))
            dec_t = (phase[decay] - attack) / (decay_end - attack)
            wave[decay] = (0.5 * (1.0 + np.cos(math.pi * dec_t))) ** 1.5
        depth = float(self.depth)
        return (1.0 - depth) + depth * wave

    def generate(self, n_samples: int, sr: int, *, fade: bool = True, loop: bool = False):
        """Generate stereo rhythmic pulse normalized for balanced mix loudness."""
        import numpy as np

        self.validate()
        if n_samples <= 0:
            return np.zeros((0, 2), dtype=np.float32)

        rate = float(self.rate_hz)
        carrier = float(self.carrier_hz)
        dur_s = n_samples / float(sr)
        exact_loop = (
            loop
            and abs(rate * dur_s - round(rate * dur_s)) < 1e-6
            and abs(carrier * dur_s - round(carrier * dur_s)) < 1e-6
        )
        xf = min(int(sr * 0.025), n_samples // 4) if (loop and not exact_loop) else 0
        total = n_samples + xf

        mono = np.empty(total, dtype=np.float32)
        w_carrier = 2.0 * math.pi * carrier / float(sr)
        rate_step = rate / float(sr)
        sum_sq = 0.0
        peak = 0.0
        for start in range(0, total, _BLOCK):
            end = min(start + _BLOCK, total)
            idx = np.arange(start, end, dtype=np.float64)
            phase = (idx * rate_step) % 1.0
            env = self._envelope(phase)
            chunk = (np.sin(w_carrier * idx) * env).astype(np.float32)
            mono[start:end] = chunk
            if start < n_samples:
                take = min(end, n_samples) - start
                part = chunk[:take]
                sum_sq += float(np.sum(part.astype(np.float64) ** 2))
                part_peak = max(float(part.max()), -float(part.min()))
                if part_peak > peak:
                    peak = part_peak

        if xf:
            mono = _loop_crossfade(mono, n_samples, sr)
            sum_sq = float(np.sum(mono.astype(np.float64) ** 2))
            peak = max(float(mono.max()), -float(mono.min()))

        rms = math.sqrt(sum_sq / n_samples) + 1e-12
        # Normalize to unit RMS while capping crest factor so sharp thumps never spike the limiter.
        denom = max(rms, peak / 2.5)
        mono *= np.float32(1.0 / denom)
        if fade and not loop:
            _apply_smooth_fades(mono, sr)
        return np.stack([mono, mono], axis=1)


BINAURAL_PRESETS: dict[str, BinauralBeats] = {
    "delta": BinauralBeats(beat_hz=2.0, carrier_hz=140.0, db=-24.0),
    "theta": BinauralBeats(beat_hz=6.0, carrier_hz=180.0, db=-24.0),
    "alpha": BinauralBeats(beat_hz=10.0, carrier_hz=200.0, db=-24.0),
    "beta": BinauralBeats(beat_hz=16.0, carrier_hz=240.0, db=-26.0),
}
BINAURAL_DEFAULT = BINAURAL_PRESETS["theta"]

PULSE_PRESETS: dict[str, Pulse] = {
    "slow": Pulse(rate_hz=1.0, carrier_hz=90.0, depth=1.0, shape="thump", db=-22.0),
    "delta": Pulse(rate_hz=2.0, carrier_hz=120.0, depth=0.9, shape="soft", db=-24.0),
    "theta": Pulse(rate_hz=6.0, carrier_hz=160.0, depth=1.0, shape="isochronic", db=-24.0),
    "alpha": Pulse(rate_hz=10.0, carrier_hz=200.0, depth=0.9, shape="isochronic", db=-24.0),
}
PULSE_DEFAULT = PULSE_PRESETS["theta"]


def binaural_from_options(options) -> BinauralBeats | None:
    if not getattr(options, "binaural", False):
        return None
    layer = BinauralBeats(
        beat_hz=float(options.binaural_beat_hz),
        carrier_hz=float(options.binaural_carrier_hz),
        db=float(options.binaural_db),
    )
    layer.validate()
    return layer


def pulse_from_options(options) -> Pulse | None:
    if not getattr(options, "pulse", False):
        return None
    layer = Pulse(
        rate_hz=float(options.pulse_rate_hz),
        carrier_hz=float(options.pulse_carrier_hz),
        depth=float(options.pulse_depth),
        shape=options.pulse_shape,
        db=float(options.pulse_db),
    )
    layer.validate()
    return layer


def add_arguments(parser) -> None:
    parser.add_argument("--binaural", action="store_true", help="Add stereo binaural beats layer (headphones)")
    parser.add_argument(
        "--binaural-beat-hz",
        type=float,
        default=BINAURAL_DEFAULT.beat_hz,
        help="Binaural beat frequency in Hz (0.5–40, default 6.0)",
    )
    parser.add_argument(
        "--binaural-carrier-hz",
        type=float,
        default=BINAURAL_DEFAULT.carrier_hz,
        help="Binaural carrier pitch in Hz (80–500, default 180.0)",
    )
    parser.add_argument(
        "--binaural-db",
        type=float,
        default=BINAURAL_DEFAULT.db,
        help="Binaural beats level in dB relative to voice (-45 to -6, default -24.0)",
    )
    parser.add_argument("--pulse", action="store_true", help="Add rhythmic pulse / isochronic tone layer")
    parser.add_argument(
        "--pulse-rate-hz",
        type=float,
        default=PULSE_DEFAULT.rate_hz,
        help="Pulse rate in Hz (0.5–40, default 6.0)",
    )
    parser.add_argument(
        "--pulse-carrier-hz",
        type=float,
        default=PULSE_DEFAULT.carrier_hz,
        help="Pulse tone pitch in Hz (60–500, default 160.0)",
    )
    parser.add_argument(
        "--pulse-depth",
        type=float,
        default=PULSE_DEFAULT.depth,
        help="Pulse modulation depth (0.2–1.0, default 1.0)",
    )
    parser.add_argument(
        "--pulse-shape",
        choices=list(PULSE_SHAPES),
        default=PULSE_DEFAULT.shape,
        help="Pulse envelope shape (soft, isochronic, or thump; default isochronic)",
    )
    parser.add_argument(
        "--pulse-db",
        type=float,
        default=PULSE_DEFAULT.db,
        help="Pulse level in dB relative to voice (-45 to -6, default -24.0)",
    )


def cli_args(options) -> list[str]:
    args: list[str] = []
    if getattr(options, "binaural", False):
        args.extend([
            "--binaural",
            "--binaural-beat-hz", str(options.binaural_beat_hz),
            "--binaural-carrier-hz", str(options.binaural_carrier_hz),
            "--binaural-db", str(options.binaural_db),
        ])
    if getattr(options, "pulse", False):
        args.extend([
            "--pulse",
            "--pulse-rate-hz", str(options.pulse_rate_hz),
            "--pulse-carrier-hz", str(options.pulse_carrier_hz),
            "--pulse-depth", str(options.pulse_depth),
            "--pulse-shape", str(options.pulse_shape),
            "--pulse-db", str(options.pulse_db),
        ])
    return args


def generate_pink_stereo(n_samples: int, sr: int, *, fade: bool = True, loop: bool = False):
    """Generate stereo 1/f pink noise normalized to unit RMS.

    FFT spectral shaping produces a circularly periodic signal, so loop=True wraps seamlessly.
    """
    import numpy as np

    rng = np.random.default_rng(42)

    def one_channel():
        white = rng.standard_normal(n_samples)
        spec = np.fft.rfft(white)
        freqs = np.fft.rfftfreq(n_samples)
        scale = np.ones_like(freqs)
        scale[1:] = 1.0 / np.sqrt(freqs[1:])
        scale[0] = 0.0
        pink = np.fft.irfft(spec * scale, n=n_samples).astype(np.float32)
        rms = float(np.sqrt(np.mean(pink.astype(np.float64) ** 2))) + 1e-12
        return pink / np.float32(rms)

    bed = np.stack([one_channel(), one_channel()], axis=1).astype(np.float32)
    if fade and not loop:
        _apply_smooth_fades(bed, sr)
    return bed


def render_preview_wav(
    *,
    bed: str = "none",
    bed_db: float = -24.0,
    binaural: BinauralBeats | None = None,
    pulse: Pulse | None = None,
    duration_s: float = 8.0,
    sr: int = 24000,
    loop: bool = True,
) -> bytes:
    """Synthesize a short stereo WAV preview of enabled background/entrainment options."""
    import numpy as np
    import soundfile as sf

    if bed not in ("none", "pink"):
        raise ValueError("Preview bed must be 'none' or 'pink'.")
    if not _is_finite_number(bed_db) or not -45.0 <= float(bed_db) <= -6.0:
        raise ValueError("Background volume must be between -45 and -6 dB.")
    if not _is_finite_number(duration_s) or not 2.0 <= float(duration_s) <= 15.0:
        raise ValueError("Preview duration must be 2–15 seconds.")
    if binaural is not None:
        binaural.validate()
    if pulse is not None:
        pulse.validate()
    if bed == "none" and binaural is None and pulse is None:
        raise ValueError("Enable at least one sound option to preview.")

    n_samples = int(round(float(duration_s) * sr))
    mixed = np.zeros((n_samples, 2), dtype=np.float32)

    # Reference level 1.0 RMS makes -24 dB comfortably audible (~-24 dBFS RMS)
    # while keeping relative dB balance exact across all combined layers.
    if bed == "pink":
        mixed += generate_pink_stereo(n_samples, sr, fade=not loop, loop=loop) * np.float32(10.0 ** (float(bed_db) / 20.0))
    if binaural is not None:
        mixed += binaural.generate(n_samples, sr, fade=not loop, loop=loop) * np.float32(10.0 ** (float(binaural.db) / 20.0))
    if pulse is not None:
        mixed += pulse.generate(n_samples, sr, fade=not loop, loop=loop) * np.float32(10.0 ** (float(pulse.db) / 20.0))

    if not loop:
        _apply_smooth_fades(mixed, sr, fade_in_s=0.15, fade_out_s=0.25)

    peak = float(np.max(np.abs(mixed)))
    if peak > 0.95:
        mixed *= np.float32(0.95 / peak)

    buf = io.BytesIO()
    sf.write(buf, mixed, sr, format="WAV", subtype="PCM_16")
    return buf.getvalue()
