"""Synthetic tests; only the optional smoke test needs a local ASR model."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np
import soundfile as sf

from dialogue_patch import recognition as asr


def _phones(chars):
    """Model only the two homophones used in this fixture, without an ASR install."""
    return tuple({"溪": "西", "宁": "凝"}.get(c, c) for c in chars)


class RecognitionTests(unittest.TestCase):
    @patch.dict(os.environ, {"DIALOGUE_PATCH_ASR": ""})
    def test_missing_optional_setup(self):
        self.assertFalse(asr.available())
        with self.assertRaisesRegex(ValueError, "docs/asr.md"):
            asr.scan(Path("unused.wav"))

    def test_tampered_weights_are_rejected(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "model.int8.onnx").write_bytes(b"invalid")
            with self.assertRaisesRegex(ValueError, "校验失败"):
                asr._verify(root)

    def test_term_validation(self):
        self.assertEqual(asr._terms(" 西宁 ", ["西京", ""]), ("西宁", ["西京"]))
        for target, aliases in [("", ["西京"]), ("西宁", "西京"), ("西宁", [None]),
                                ("西宁" * 9, []), ("西宁", ["西 京"]), ("西宁", ["西京"] * 33)]:
            with self.subTest(target=target, aliases=aliases):
                with self.assertRaises(ValueError):
                    asr._terms(target, aliases)

    @patch.object(asr, "_phones", _phones)
    def test_longest_match_and_pauses(self):
        self.assertEqual(
            asr._matches("西京站", [0, .2, .4], "西宁", ["西京", "西京站"]),
            {0: (3, True)},
        )
        self.assertEqual(asr._matches("西京", [0, .9], "西宁", ["西京"]), {})
        self.assertEqual(asr._matches("溪凝", [0, .2], "西宁", ["溪凝"]), {0: (2, False)})
        self.assertEqual(asr._matches("西京", [0, .2], "西宁", []), {})

    def test_plain_transcription_needs_no_terms(self):
        x = np.zeros(16000)
        rows = asr._lines([("你", .2), ("好", .4)], x, 1.2, 1., "", [])
        self.assertEqual(rows[0]["text"], "你好")
        self.assertFalse(rows[0]["flag"])
        self.assertNotIn("name_start", rows[0])
        with self.assertRaises(ValueError):
            asr._tokenize(SimpleNamespace(tokens=["你"], timestamps=[]), 1., .24)

    @patch.object(asr, "_phones", _phones)
    def test_mid_sentence_match_preserves_context_and_local_range(self):
        info = list(zip("我们在南站见再会", [.2, .4, .6, .8, 1., 1.2, 2.2, 2.4]))
        audio = np.zeros(3 * 16000)
        expected = asr._lines(info, audio, 3., 3., "", [])
        for target, aliases in [("北站", ["南站"]), ("南站", [])]:
            with self.subTest(target=target):
                rows = asr._lines(info, audio, 3., 3., target, aliases)
                self.assertEqual([r["text"] for r in rows], ["我们在南站见", "再会"])
                self.assertEqual(rows[0]["suggest"], "我们在" + target + "见")
                self.assertEqual(rows[0]["words"], expected[0]["words"])
                self.assertEqual(rows[0]["name_start"], 3.785)
                self.assertEqual(rows[0]["name_end"], 4.185)
                self.assertNotIn("name_text", rows[1])

    @patch.object(asr, "_phones", _phones)
    def test_repeat_in_one_sentence_does_not_replace_both(self):
        info = list(zip("西京去西京站", [.2, .4, .9, 1.1, 1.3, 1.5]))
        a, b = asr._lines(info, np.zeros(2 * 16000), 0., 2., "西宁", ["西京"])
        self.assertEqual(a["text"], "西京，去西京站")
        self.assertEqual(a["suggest"], "西宁，去西京站")
        self.assertEqual(b["suggest"], "西京，去西宁站")
        self.assertLessEqual(a["name_end"], b["name_start"])
        self.assertIsNot(a["words"][0], b["words"][0])

    @patch.object(asr, "_phones", _phones)
    @patch.object(asr, "_load")
    def test_scan_timebase_homophones_and_flags(self, load):
        stream = Mock()
        stream.result = SimpleNamespace(
            tokens=list("西京到了溪凝"),
            timestamps=[.44, .64, .84, 1.04, 1.34, 1.54],
        )
        load.return_value.create_stream.return_value = stream
        with TemporaryDirectory() as tmp:
            wav = Path(tmp) / "test.wav"
            samples = .05 * np.sin(np.arange(2 * 44100) * .05)
            sf.write(wav, np.stack((samples, -samples), axis=1), 44100)
            rows = asr.scan(wav, "西宁", ["西京"])
        self.assertEqual([r["flag"] for r in rows], [True, False])
        self.assertEqual([r["name_text"] for r in rows], ["西京", "溪凝"])
        self.assertEqual([r["suggest"] for r in rows], ["西宁到了溪凝", "西京到了西宁"])
        rate, audio = stream.accept_waveform.call_args.args
        self.assertEqual(rate, 16000)
        self.assertGreater(float(np.std(audio)), .01)
        self.assertLessEqual(rows[0]["name_end"], rows[1]["name_start"])
        for row in rows:
            self.assertTrue(0 <= row["start"] <= row["name_start"]
                            < row["name_end"] <= row["end"] <= 2)
            for word in row["words"]:
                self.assertTrue(row["start"] <= word["start"] < word["end"] <= row["end"])
        json.dumps(rows, allow_nan=False)

    def test_long_clip_cuts_have_no_gaps(self):
        with TemporaryDirectory() as tmp:
            wav = Path(tmp) / "silence.wav"
            sf.write(wav, np.zeros(44100 * 27), 44100)
            stop = 0
            for start, length, data in asr._read_chunks(wav):
                self.assertAlmostEqual(start, stop)
                self.assertLessEqual(length, 14.)
                self.assertAlmostEqual(len(data) / 16000, length, places=4)
                stop = start + length
            self.assertAlmostEqual(stop, 27.)

    @unittest.skipUnless(asr.available(), "optional local Chinese ASR model not configured")
    def test_local_recognizer(self):
        self.assertEqual(asr._phones("溪凝"), asr._phones("西宁"))
        with TemporaryDirectory() as tmp:
            wav = Path(tmp) / "tone.wav"
            sf.write(wav, .05 * np.sin(np.arange(44100) * .05), 44100)
            result = asr.scan(wav)
        json.dumps(result, allow_nan=False)
        for row in result:
            self.assertTrue(0 <= row["start"] < row["end"] <= 1.)


if __name__ == "__main__":
    unittest.main()
