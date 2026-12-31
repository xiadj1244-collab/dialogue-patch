"""The audio fixtures are generated from scratch. No recordings or network required."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
import soundfile as sf

from dialogue_patch import dsp, separator

RATE = dsp.RATE


def tone(freq, seconds=1, amplitude=0.2):
    t = np.arange(round(RATE * seconds)) / RATE
    return (amplitude * np.sin(2 * np.pi * freq * t)).astype("float32")


class AudioPatchTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.out = self.root / "result"
        self.source = self.wav("source", tone(220, 2))
        self.take = self.wav("take", tone(440))

    def wav(self, name, samples, rate=RATE):
        path = self.root / (name + ".wav")
        sf.write(path, samples, rate, subtype="FLOAT")
        return path

    def read(self, name):
        samples, rate = sf.read(self.out / (name + ".wav"), dtype="float32")
        self.assertEqual(rate, RATE)
        self.assertTrue(np.isfinite(samples).all())
        return samples

    def test_exact_region_and_matching_preview_context(self):
        a, b = RATE // 3 + 1, RATE + RATE // 3 + 1
        before = self.source.read_bytes()
        ticks = []
        dsp.render(self.source, a / RATE, b / RATE, self.take, self.out,
                   progress=lambda f, _: ticks.append(f))
        self.assertEqual(ticks, sorted(ticks))
        self.assertEqual(ticks[-1], 1)
        self.assertEqual(self.source.read_bytes(), before)
        selected = self.read("patch")
        self.assertEqual(len(selected), RATE)
        self.assertEqual(sf.info(self.out / "patch.wav").subtype, "FLOAT")
        for name in ("before", "preview", "ref"):
            self.assertEqual(sf.info(self.out / (name + ".wav")).subtype, "PCM_16")
        old, new = self.read("before"), self.read("preview")
        self.assertEqual(len(old), b + RATE // 2)
        np.testing.assert_array_equal(old[:a], new[:a])
        np.testing.assert_array_equal(old[b:], new[b:])
        np.testing.assert_allclose(new[a:b], selected, atol=1 / 32768)
        self.assertEqual(new[a], old[a])
        self.assertEqual(new[b - 1], old[b - 1])
        self.assertEqual(np.argmax(abs(np.fft.rfft(selected))), 440)

    def test_stereo_bed_preserves_side_signal(self):
        ambient = tone(100, 2, 0.04)
        stereo = np.column_stack([ambient, -ambient])
        bed = self.wav("bg", stereo)
        source = self.wav("mixed", stereo + tone(220, 2)[:, None])
        dsp.render(source, 0.5, 1.5, self.take, self.out, mode="bed", bed=bed)
        patch = self.read("patch")
        self.assertEqual(patch.shape, (RATE, 2))
        np.testing.assert_allclose(patch[:, 0] - patch[:, 1], 2 * tone(100, 1, 0.04), atol=1e-6)
        self.assertEqual(np.argmax(abs(np.fft.rfft(self.read("ref")))), 220)

    def test_reference_and_mono_to_stereo_bed(self):
        bed = self.wav("ambient", tone(110, 2, 0.05))
        source = self.wav("stereo", np.tile((tone(220, 2) + tone(110, 2, 0.05))[:, None], (1, 2)))
        dsp.reference(source, 0, 1, self.out, mode="bed", bed=bed)
        self.assertEqual(list(self.out.iterdir()), [self.out / "ref.wav"])
        ref = self.read("ref")
        self.assertEqual(ref.shape, (RATE,))
        self.assertEqual(np.argmax(abs(np.fft.rfft(ref))), 220)

    def test_adjust_gain_and_prevent_clipping(self):
        dsp.render(self.source, 1, 2, self.take, self.out, gain_db=-6)
        self.assertAlmostEqual(dsp._level(self.read("patch")), 0.071, delta=0.004)
        dsp.render(self.source, 1, 2, self.take, self.out, gain_db=18)
        self.assertLessEqual(np.max(abs(self.read("patch"))), 1)
        self.assertEqual(len(self.read("preview")), RATE + RATE // 2)

    def test_align_matching_phrase_pauses(self):
        pause = np.zeros(RATE // 2)
        source = self.wav("two", np.concatenate([tone(200), pause, tone(250)]))
        take = self.wav("long", np.concatenate([tone(380, 1.1), pause, tone(400, 0.9)]))
        dsp.render(source, 0, 2.5, take, self.out)
        patch = self.read("patch")
        self.assertEqual(len(patch), 5 * RATE // 2)
        self.assertLess(dsp._rms(patch[round(1.15 * RATE):round(1.35 * RATE)]), 1e-6)

    def test_adapt_duration_preserving_pitch(self):
        for speed in (0.8, 1.4, 2.2):
            with self.subTest(speed=speed):
                y = dsp._tempo(tone(224), speed)
                hz = np.argmax(abs(np.fft.rfft(y))) * RATE / len(y)
                self.assertAlmostEqual(hz, 224, delta=3)
                self.assertAlmostEqual(len(y) / RATE, 1 / speed, delta=0.09)

    def test_reject_unusable_edits(self):
        silent = self.wav("silence", np.zeros(RATE))
        bad = self.wav("bad", np.full(RATE, np.nan))
        wrong_rate = self.wav("rate", tone(330), 22050)
        for a, b in ((0, 0.05), (2, 1), (-1, 1), (0, 2.1), (0, float("nan")), (0, 0.2)):
            with self.subTest(a=a, b=b), self.assertRaises(ValueError):
                dsp.render(self.source, a, b, self.take, self.out)
        for options in (
            {"gain_db": float("inf")}, {"gain_db": 40}, {"mode": "invalid"},
            {"mode": "bed"}, {"mode": "bed", "bed": self.take},
        ):
            with self.subTest(options=options), self.assertRaises(ValueError):
                dsp.render(self.source, 0, 1, self.take, self.out, **options)
        for invalid in (silent, bad, wrong_rate):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                dsp.render(self.source, 0, 1, invalid, self.out)
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                dsp.render(invalid, 0, 1, self.take, self.out)
        self.assertFalse((self.out / "patch.wav").exists())

    def test_refuse_to_overwrite_input(self):
        source = self.wav("patch", tone(300))
        before = source.read_bytes()
        with self.assertRaises(ValueError):
            dsp.render(source, 0, 1, self.take, self.root)
        self.assertEqual(source.read_bytes(), before)

    def test_separator_is_optional_and_rejects_bad_weights_before_torch(self):
        with mock.patch.dict(os.environ, {"DIALOGUE_PATCH_MODEL": ""}):
            self.assertFalse(separator.available())
            with self.assertRaises(ValueError):
                dsp.render(self.source, 0, 1, self.take, self.out, mode="demucs")
        with mock.patch.dict(os.environ, {"DIALOGUE_PATCH_MODEL": str(self.take)}):
            with mock.patch.object(separator, "available", return_value=True):
                with self.assertRaisesRegex(ValueError, "校验"):
                    separator._load()


if __name__ == "__main__":
    unittest.main()
