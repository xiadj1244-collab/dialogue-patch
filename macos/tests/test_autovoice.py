"""Automatic references must never change the boundaries of the actual correction."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

import numpy as np
import soundfile as sf

from dialogue_patch import dsp, project, voices, recognition

R = dsp.RATE


class VoiceTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.editor = project.Project(self.root)
        raw = np.zeros(6 * R, 'float32')
        raw[R:3*R] = .12*np.sin(2*np.pi*210*np.arange(2*R)/R)
        raw[4*R:5*R] = .65*np.sin(2*np.pi*385*np.arange(R)/R)
        sf.write(self.root/'original.wav', raw, R, subtype='FLOAT')
        self.editor.open(self.root/'original.wav', 'sample.wav')

    def run_take(self, **kw):
        opts = dict(start=1.5, end=2, engine='qwen', text='北站', consent=True)
        opts.update(kw)
        self.input_voice = None
        def voice(text, lang, ref, transcript, path):
            self.input_voice = (text, lang, sf.read(ref)[0], transcript)
            sf.write(path, .12*np.sin(2*np.pi*500*np.arange(R//2)/R), R)
        with mock.patch.object(voices, 'qwen', side_effect=voice):
            return self.editor.render(opts)

    def test_retired_engine_is_never_used(self):
        self.assertNotIn('system', self.editor.state()['capabilities'])
        with mock.patch.object(voices.subprocess, 'run') as run:
            with self.assertRaisesRegex(ValueError, '不支持'):
                self.run_take(engine='system')
            run.assert_not_called()
        self.assertIsNone(self.input_voice)
        self.assertIsNone(self.editor.draft)

    def test_qwen_unavailable_or_failed_does_not_substitute_a_voice(self):
        opts = dict(start=1, end=3, engine='qwen', text='新台词', original='原台词', consent=True)
        for ready in (False, True):
            with self.subTest(ready=ready), \
                 mock.patch.object(voices, 'has_qwen', return_value=ready), \
                 mock.patch.object(voices.subprocess, 'run', return_value=mock.Mock(returncode=1)) as run:
                with self.assertRaisesRegex(ValueError, '未就绪|本地配音失败'):
                    self.editor.render(opts)
                self.assertEqual(run.call_count, int(ready))
                self.assertIsNone(self.editor.draft)

    def test_short_word_only_borrows_its_phrase(self):
        with mock.patch.object(recognition, 'available', return_value=True), \
             mock.patch.object(recognition, 'scan', return_value=[{'text':'我们在南站见'}]):
            result = self.run_take()
        text, _, reference, transcript = self.input_voice
        self.assertEqual((text, transcript), ('北站', '我们在南站见'))
        self.assertTrue(1.9 < len(reference)/R < 2.1)
        self.assertEqual(result['voice']['source'], 'recognized')
        self.editor.update('keep', result['draft']['id'])
        url = self.editor.export()['wav']
        output = sf.read(self.editor.links[url[6:]][0])[0]
        original = sf.read(self.editor.wav)[0]
        np.testing.assert_array_equal(output[:R*3//2], original[:R*3//2])
        np.testing.assert_array_equal(output[R*2:], original[R*2:])
        self.assertFalse(np.array_equal(original, output))

    def test_single_pass_and_no_surrounding_speech_when_disabled(self):
        from dialogue_patch import separator
        def separate(f,a,b,progress):
            f.seek(a)
            data = f.read(b-a,always_2d=True,dtype='float32')
            return data, np.zeros_like(data)
        with mock.patch.object(separator,'separate',side_effect=separate) as call, \
             mock.patch.object(recognition, 'available', return_value=False):
            self.run_take(mode='demucs', context=False)
        self.assertEqual(call.call_count,1)
        self.assertEqual(len(self.input_voice[2]),R//2)
        self.assertFalse(self.input_voice[3])

    def test_missing_or_failed_transcription_keeps_voice(self):
        with mock.patch.object(recognition,'available',return_value=True), \
             mock.patch.object(recognition,'scan',side_effect=ValueError('bad input')) as scan:
            for lang in ('zh','it','en'):
                self.assertEqual(self.run_take(lang=lang)['voice']['source'],'audio')
                self.assertEqual(self.input_voice[3],'')
                self.assertGreater(len(self.input_voice[2]),0)
            self.assertEqual(scan.call_count,1)

    def test_uses_null_instead_of_blank_text_for_mlx(self):
        def capture(command, input, **kwargs):
            data = json.loads(input)
            self.assertIsNone(data['transcript'])
            self.assertEqual(data['reference'],'test.wav')
            Path(data['dest']).touch()
            return mock.Mock(returncode=0)
        with mock.patch.object(voices, 'has_qwen', return_value=True), \
             mock.patch.object(voices.subprocess,'run',side_effect=capture):
            voices.qwen('北站','zh','test.wav','  ',self.root/'fake.wav')

    def test_no_implicit_permission(self):
        with self.assertRaisesRegex(ValueError,'授权'):
            self.run_take(consent=False)
        self.assertIsNone(self.input_voice)
