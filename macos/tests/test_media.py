"""Synthetic media fixtures only. No recordings, network or model required."""
import hashlib
from pathlib import Path
import subprocess
import tempfile
import unittest

import numpy as np
import soundfile as sf

from dialogue_patch import media


class MediaTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.wav = self.folder / "decoded.wav"
        self.dest = self.folder / "exports"

    def sound(self, name, data, rate=media.RATE):
        path = self.folder / name
        sf.write(path, np.asarray(data, dtype=np.float32), rate, subtype="FLOAT")
        return path

    def run_ffmpeg(self, *args):
        return subprocess.check_output(
            [media.ffmpeg(), "-nostdin", "-v", "error", *map(str, args)]
        )

    def movie(self, folder, video_start, audio_start):
        path = folder / "素材 with spaces.mp4"
        self.run_ffmpeg(
            "-itsoffset", video_start, "-f", "lavfi", "-i", "testsrc2=s=160x90:r=24:d=2",
            "-itsoffset", audio_start, "-f", "lavfi", "-i",
            "sine=frequency=440:sample_rate=44100:duration=2",
            "-map", "0:v:0", "-map", "1:a:0", "-c:v", "libx264", "-c:a", "aac", path,
        )
        return path

    def video_hash(self, path):
        # Hash the coded video packets, not decoded frames or container tags.
        return self.run_ffmpeg(
            "-i", path, "-map", "0:v:0", "-c:v", "copy", "-f", "hash", "-hash", "sha256", "-"
        )

    def test_video_copy_with_audio_lead_and_lag(self):
        for video_start, audio_start in ((0.0, 0.0), (0.25, 0.0), (0.0, 0.25)):
            with self.subTest(video_start=video_start, audio_start=audio_start):
                work = self.folder / f"{video_start}-{audio_start}"
                work.mkdir()
                src = self.movie(work, video_start, audio_start)
                wav = work / "source.wav"
                digest = hashlib.sha256(src.read_bytes()).digest()
                meta = media.decode(src, wav)
                self.assertAlmostEqual(meta["offset"], audio_start - video_start, delta=0.03)
                self.assertAlmostEqual(meta["duration"], 2 + audio_start - video_start, delta=0.01)
                # A known silent gap lets us verify actual sound timing in
                # addition to reported timestamps (AAC carries priming samples).
                start = media.RATE // 2
                stop = start + media.RATE // 4
                patch = self.sound("patch.wav", np.zeros(stop - start))
                out = media.export(src, wav, meta, [(start, stop, patch)], work / "exports")
                self.assertEqual(digest, hashlib.sha256(src.read_bytes()).digest())
                self.assertEqual(self.video_hash(src), self.video_hash(out["video"]))
                output_meta = media.decode(out["video"], work / "check.wav")
                self.assertAlmostEqual(meta["offset"], output_meta["offset"], delta=0.03)
                self.assertAlmostEqual(meta["duration"], output_meta["duration"], delta=0.01)
                self.assertEqual(sf.info(out["wav"]).frames, meta["frames"])
                result, rate = sf.read(work / "check.wav")
                midpoint = round((start + stop) / 2)
                audible = np.flatnonzero(np.abs(result) > 0.02)
                gap = (audible[audible < midpoint][-1], audible[audible > midpoint][0])
                for sample, boundary in zip(gap, (start, stop)):
                    self.assertAlmostEqual(output_meta["offset"] + sample / rate,
                                           meta["offset"] + boundary / rate, delta=0.005)

    def test_float_stereo_preserves_all_other_samples(self):
        raw = np.random.default_rng(12).normal(0, 0.1, (24000, 2)).astype("float32")
        src = self.sound("original.wav", raw)
        meta = media.decode(src, self.wav)
        self.assertEqual((meta["channels"], meta["frames"], meta["offset"]), (2, len(raw), 0))
        self.assertEqual(meta["video"], "")
        a = self.sound("a.wav", np.zeros((4, 2)))
        b = self.sound("b.wav", np.full((4, 2), -0.5))
        # Unsorted patches, edits touching at an edge, and edits at either end.
        patches = [(100, 104, a), (0, 4, a), (len(raw) - 4, len(raw), b), (104, 108, b)]
        out = media.export(src, self.wav, meta, patches, self.dest)
        self.assertIsNone(out["video"])
        self.assertEqual(sf.info(out["wav"]).subtype, "FLOAT")
        raw[:4] = raw[100:104] = 0
        raw[104:108] = raw[-4:] = -0.5
        actual, rate = sf.read(out["wav"], dtype="float32")
        self.assertEqual(rate, media.RATE)
        np.testing.assert_array_equal(actual, raw)
        with self.assertRaises(ValueError):
            media.export(src, self.wav, meta, patches, self.dest)
        np.testing.assert_array_equal(sf.read(out["wav"], dtype="float32")[0], raw)

    def test_bad_patches_cannot_leave_a_partial_export(self):
        src = self.sound("original.wav", np.zeros(800))
        meta = media.decode(src, self.wav)
        patch = self.sound("patch.wav", np.zeros(10))
        broken = self.sound("bad.wav", [np.nan] * 10)
        for patches in ([], [(0, 10, patch), (9, 19, patch)], [(0, 9, patch)],
                        [(799, 809, patch)], [(-1, 9, patch)], [(0, 10, broken)]):
            with self.subTest(patches=patches), self.assertRaises(ValueError):
                media.export(src, self.wav, meta, patches, self.dest)
            self.assertFalse(self.dest.exists() and any(self.dest.iterdir()))

    def test_take_conversion_and_duration_limit(self):
        src = self.sound("take.wav", np.zeros((8000 * 45, 2)), 8000)
        media.decode_take(src, self.wav)
        info = sf.info(self.wav)
        self.assertEqual((info.samplerate, info.channels, info.frames),
                         (media.RATE, 1, 45 * media.RATE))
        self.assertEqual(max(media.peaks(self.wav)), 0.0)
        self.wav.unlink()
        long = self.sound("long.wav", np.zeros(8000 * 45 + 1), 8000)
        with self.assertRaisesRegex(ValueError, "45"):
            media.decode_take(long, self.wav)
        self.assertFalse(self.wav.exists())

    def test_peaks_no_overwrite_and_rejected_inputs(self):
        src = self.sound("original.wav", np.linspace(0.0, 0.8, 16001))
        values = media.peaks(src)
        self.assertLessEqual(len(values), 2400)
        self.assertGreaterEqual(min(values), 0.0)
        self.assertEqual(max(values), 1.0)
        with self.assertRaises(ValueError):
            media.decode(src, src)
        surround = self.sound("surround.wav", np.zeros((16000, 6)))
        with self.assertRaises(ValueError):
            media.decode(surround, self.wav)
        # A misleading extension must not let a playlist open other local files.
        script = self.folder / "playlist.mp4"
        script.write_text("ffconcat version 1.0\nfile original.wav\n", encoding="ascii")
        with self.assertRaises(ValueError):
            media.decode(script, self.wav)
        self.assertFalse(self.wav.exists())


if __name__ == "__main__":
    unittest.main()
