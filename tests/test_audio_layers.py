"""DSP, validation, CLI, preview and mix tests for binaural beats and rhythmic pulse."""
from __future__ import annotations

import argparse
import io
import math
import unittest

import numpy as np
import soundfile as sf

import audio_layers
import render


class AudioLayersDSP(unittest.TestCase):
    def test_binaural_validation_and_channel_frequencies(self):
        theta = audio_layers.BINAURAL_PRESETS["theta"]
        theta.validate()
        self.assertEqual(theta.channel_frequencies(), (177.0, 183.0))

        for bad in (
            audio_layers.BinauralBeats(0.4, 180.0, -24.0),
            audio_layers.BinauralBeats(40.5, 180.0, -24.0),
            audio_layers.BinauralBeats(float("nan"), 180.0, -24.0),
            audio_layers.BinauralBeats(6.0, 75.0, -24.0),
            audio_layers.BinauralBeats(6.0, 505.0, -24.0),
            audio_layers.BinauralBeats(6.0, 180.0, -46.0),
            audio_layers.BinauralBeats(6.0, 180.0, -5.0),
            audio_layers.BinauralBeats(True, 180.0, -24.0),
        ):
            with self.assertRaises(ValueError):
                bad.validate()

    def test_binaural_generation_produces_exact_stereo_frequencies_and_clean_loop(self):
        sr = 24000
        dur = 4.0
        n = int(sr * dur)
        layer = audio_layers.BinauralBeats(beat_hz=8.0, carrier_hz=200.0, db=-20.0)
        stereo = layer.generate(n, sr, fade=False, loop=True)
        self.assertEqual(stereo.shape, (n, 2))
        self.assertEqual(stereo.dtype, np.float32)

        rms = float(np.sqrt(np.mean(stereo.astype(np.float64) ** 2)))
        self.assertAlmostEqual(rms, 1.0, places=3)

        freqs = np.fft.rfftfreq(n, d=1.0 / sr)
        left_peak = float(freqs[int(np.argmax(np.abs(np.fft.rfft(stereo[:, 0]))))])
        right_peak = float(freqs[int(np.argmax(np.abs(np.fft.rfft(stereo[:, 1]))))])
        self.assertAlmostEqual(left_peak, 196.0, places=2)
        self.assertAlmostEqual(right_peak, 204.0, places=2)
        self.assertAlmostEqual(right_peak - left_peak, 8.0, places=2)

        # Exact-cycle loop wraps continuously from last sample to first sample.
        self.assertLess(abs(float(stereo[-1, 0] - stereo[0, 0])), 0.08)
        self.assertLess(abs(float(stereo[-1, 1] - stereo[0, 1])), 0.08)

        # Non-exact frequency also crossfades cleanly without NaN or spikes.
        odd = audio_layers.BinauralBeats(beat_hz=5.3, carrier_hz=181.7, db=-24.0).generate(n, sr, fade=False, loop=True)
        self.assertTrue(np.isfinite(odd).all())
        self.assertEqual(odd.shape, (n, 2))

        # Non-looping mix layer fades cleanly at start and end.
        faded = layer.generate(sr * 10, sr, fade=True, loop=False)
        self.assertAlmostEqual(float(np.abs(faded[0]).max()), 0.0, places=5)
        self.assertAlmostEqual(float(np.abs(faded[-1]).max()), 0.0, places=5)

    def test_pulse_validation_and_shapes(self):
        for preset in audio_layers.PULSE_PRESETS.values():
            preset.validate()

        for bad in (
            audio_layers.Pulse(0.4, 160.0, 1.0, "isochronic", -24.0),
            audio_layers.Pulse(41.0, 160.0, 1.0, "isochronic", -24.0),
            audio_layers.Pulse(6.0, 55.0, 1.0, "isochronic", -24.0),
            audio_layers.Pulse(6.0, 510.0, 1.0, "isochronic", -24.0),
            audio_layers.Pulse(6.0, 160.0, 0.15, "isochronic", -24.0),
            audio_layers.Pulse(6.0, 160.0, 1.05, "isochronic", -24.0),
            audio_layers.Pulse(6.0, 160.0, 1.0, "square", -24.0),  # type: ignore[arg-type]
            audio_layers.Pulse(6.0, 160.0, 1.0, "soft", -5.0),
            audio_layers.Pulse(6.0, 160.0, 1.0, "soft", -46.0),
        ):
            with self.assertRaises(ValueError):
                bad.validate()

    def test_pulse_generation_envelope_depth_and_headroom(self):
        sr = 24000
        n = sr * 4  # 4 seconds
        for shape in audio_layers.PULSE_SHAPES:
            with self.subTest(shape=shape):
                p = audio_layers.Pulse(rate_hz=2.0, carrier_hz=180.0, depth=1.0, shape=shape, db=-20.0)
                stereo = p.generate(n, sr, fade=False, loop=True)
                self.assertEqual(stereo.shape, (n, 2))
                np.testing.assert_array_equal(stereo[:, 0], stereo[:, 1])
                self.assertTrue(np.isfinite(stereo).all())
                # Verify peak headroom cap for sharp shapes.
                self.assertLessEqual(float(np.abs(stereo).max()), 2.55)

                # Dominant frequency should be centered at carrier_hz.
                freqs = np.fft.rfftfreq(n, d=1.0 / sr)
                peak_hz = float(freqs[int(np.argmax(np.abs(np.fft.rfft(stereo[:, 0]))))])
                self.assertAlmostEqual(peak_hz, 180.0, delta=0.5)

                # Full depth (1.0) should produce clear quiet troughs in the cycle.
                cycle = sr // 2  # 0.5 s at 2 Hz
                one_cycle = np.abs(stereo[:cycle, 0])
                if shape in ("isochronic", "thump"):
                    self.assertLess(float(np.max(one_cycle[int(cycle * 0.7) : int(cycle * 0.9)])), 1e-4)
                else:
                    self.assertLess(float(np.mean(one_cycle[: int(cycle * 0.05)])), 0.1 * float(np.max(one_cycle)))

        # Partial depth (0.4) should never drop to silence in troughs.
        partial = audio_layers.Pulse(rate_hz=2.0, carrier_hz=180.0, depth=0.4, shape="isochronic", db=-20.0)
        sig = partial.generate(n, sr, fade=False, loop=True)[:, 0]
        cycle = sr // 2
        trough_rms = float(np.sqrt(np.mean(sig[int(cycle * 0.7) : int(cycle * 0.9)] ** 2)))
        peak_rms = float(np.sqrt(np.mean(sig[int(cycle * 0.2) : int(cycle * 0.4)] ** 2)))
        self.assertGreater(trough_rms, 0.5 * peak_rms)
        self.assertLess(trough_rms, 0.7 * peak_rms)

    def test_preview_wav_rendering_and_volume_scaling(self):
        with self.assertRaisesRegex(ValueError, "Enable at least one"):
            audio_layers.render_preview_wav(bed="none", binaural=None, pulse=None)

        quiet = audio_layers.render_preview_wav(
            binaural=audio_layers.BinauralBeats(6.0, 180.0, -30.0),
            duration_s=2.0,
        )
        loud = audio_layers.render_preview_wav(
            binaural=audio_layers.BinauralBeats(6.0, 180.0, -12.0),
            duration_s=2.0,
        )
        q_wav, q_sr = sf.read(io.BytesIO(quiet), dtype="float32")
        l_wav, l_sr = sf.read(io.BytesIO(loud), dtype="float32")
        self.assertEqual((q_sr, l_sr), (24000, 24000))
        self.assertEqual(q_wav.shape, (48000, 2))
        q_rms = float(np.sqrt(np.mean(q_wav**2)))
        l_rms = float(np.sqrt(np.mean(l_wav**2)))
        db_diff = 20.0 * math.log10(l_rms / q_rms)
        self.assertAlmostEqual(db_diff, 18.0, delta=0.4)

        # Combined max-volume layers stay safely peak-limited.
        combo = audio_layers.render_preview_wav(
            bed="pink",
            bed_db=-6.0,
            binaural=audio_layers.BinauralBeats(6.0, 180.0, -6.0),
            pulse=audio_layers.Pulse(6.0, 160.0, 1.0, "thump", -6.0),
            duration_s=2.0,
        )
        c_wav, c_sr = sf.read(io.BytesIO(combo), dtype="float32")
        self.assertEqual((c_sr, c_wav.shape), (24000, (48000, 2)))
        self.assertLessEqual(float(np.abs(c_wav).max()), 0.96)

    def test_finish_mix_combines_voice_pink_binaural_and_pulse(self):
        sr = 24000
        voice = np.full(sr * 2, 0.2, dtype=np.float32)
        binaural = audio_layers.BinauralBeats(6.0, 180.0, -20.0)
        pulse = audio_layers.Pulse(4.0, 140.0, 0.8, "soft", -22.0)

        mixed = render.finish_mix(
            voice,
            sr,
            ffmpeg_bin="ffmpeg",
            reverb=False,
            delay=None,
            bed="pink",
            beat_hz=6.0,
            bed_db=-24.0,
            binaural=binaural,
            pulse=pulse,
        )
        self.assertEqual(mixed.shape, (len(voice), 2))
        self.assertLessEqual(float(np.abs(mixed).max()), 0.98)
        # Binaural creates genuine stereo difference between L and R.
        self.assertGreater(float(np.max(np.abs(mixed[:, 0] - mixed[:, 1]))), 0.01)

    def test_cli_arguments_round_trip(self):
        parser = argparse.ArgumentParser()
        audio_layers.add_arguments(parser)
        args = parser.parse_args([
            "--binaural",
            "--binaural-beat-hz", "10.5",
            "--binaural-carrier-hz", "220",
            "--binaural-db", "-18",
            "--pulse",
            "--pulse-rate-hz", "1.5",
            "--pulse-carrier-hz", "95",
            "--pulse-depth", "0.75",
            "--pulse-shape", "thump",
            "--pulse-db", "-20",
        ])
        b = audio_layers.binaural_from_options(args)
        p = audio_layers.pulse_from_options(args)
        self.assertEqual(b, audio_layers.BinauralBeats(10.5, 220.0, -18.0))
        self.assertEqual(p, audio_layers.Pulse(1.5, 95.0, 0.75, "thump", -20.0))
        flags = audio_layers.cli_args(args)
        reparsed = parser.parse_args(flags)
        self.assertEqual(audio_layers.binaural_from_options(reparsed), b)
        self.assertEqual(audio_layers.pulse_from_options(reparsed), p)


if __name__ == "__main__":
    unittest.main()
