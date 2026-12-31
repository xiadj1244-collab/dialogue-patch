"""Exercise the project and the browser boundary without model files."""
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock
import json
import threading

import numpy as np
import soundfile as sf

from dialogue_patch import media, dsp
from dialogue_patch.project import Project
from dialogue_patch.server import Local


class ProjectTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        project = self.root / 'project'
        project.mkdir()
        self.editor = Project(project)
        t = np.arange(media.RATE * 4) / media.RATE
        self.raw = (.25 * np.sin(2 * np.pi * 250 * t)).astype('float32')
        sf.write(self.root/'old.wav', self.raw, media.RATE, subtype='FLOAT')
        sf.write(self.root/'new.wav', .25 * np.sin(2 * np.pi * 440 * t[:22050]), media.RATE)
        self.editor.open(self.root/'old.wav', 'old.wav')
        self.editor.upload('take', self.root/'new.wav', 'new.wav')

    def test_demo_only_uses_generated_tones(self):
        folder = self.root / 'demo'
        folder.mkdir()
        demo = Project(folder)
        with mock.patch('dialogue_patch.voices.qwen') as generate:
            state = demo.open()
            self.assertEqual(state['demo'], 'tones')
            self.assertEqual(state['take'], '替换提示音.wav')
            preview = demo.render(dict(start=2.78, end=5.22, engine='file'))
            self.assertEqual(preview['draft']['label'], state['take'])
            self.assertEqual(preview['voice'], {})
            generate.assert_not_called()

    def test_confirm_only_and_remove(self):
        p = self.editor
        with self.assertRaises(ValueError):
            p.export()
        a = p.render(dict(start=.5, end=1))
        p.update('keep', a['draft']['id'])
        b = p.render(dict(start=2, end=2.5))
        url = p.export()['wav']
        result, _ = sf.read(p.links[url[6:]][0], dtype='float32')
        self.assertTrue(np.array_equal(result[:22050], self.raw[:22050]))
        self.assertFalse(np.array_equal(result[22050:44100], self.raw[22050:44100]))
        self.assertTrue(np.array_equal(result[44100:], self.raw[44100:]))
        p.update('keep', b['draft']['id'])
        self.assertEqual(len(p.edits()), 2)
        c = p.render(dict(start=.9, end=1.4))
        with self.assertRaises(ValueError):
            p.update('keep', c['draft']['id'])
        p.update('remove', a['draft']['id'])
        p.update('keep', c['draft']['id'])
        self.assertEqual([e['start'] for e in p.edits()], [.9, 2])
        self.assertNotIn(a['draft']['after'][6:], p.links)

    def test_ref_timing_reuse_and_consent(self):
        p = self.editor
        params = dict(start=.2, end=.7, engine='qwen', original='南', text='北')
        with self.assertRaises(ValueError):
            p.render(params)
        def generate(text, lang, reference, transcript, out):
            self.assertEqual((text, lang, transcript), ('北','zh','南'))
            self.assertEqual(sf.info(reference).frames, 22050)
            out.write_bytes((self.root/'new.wav').read_bytes())
        with mock.patch('dialogue_patch.voices.qwen', side_effect=generate), \
             mock.patch('dialogue_patch.dsp._prepare', wraps=dsp._prepare) as prep:
            p.render(dict(**params, consent=True))
            self.assertEqual(prep.call_count, 1)

    def test_stale_preview_and_bad_interval(self):
        p = self.editor
        first = p.render(dict(start=.2, end=.7))['draft']['id']
        p.render(dict(start=1, end=1.5))
        with self.assertRaises(ValueError):
            p.update('keep', first)
        for a,b in [(-.01, .5), (0,.09), (3.8,4.1), (float('nan'),1)]:
            with self.assertRaises(ValueError):
                p.render(dict(start=a,end=b))

    def test_loopback_session(self):
        p = self.editor
        with Local(0,self.root) as server:
            server.project = p
            threading.Thread(target=server.serve_forever, daemon=True).start()
            def call(method, path, headers=None, data=None):
                conn = HTTPConnection(server.host, timeout=5)
                try:
                    conn.request(method, path, body=data, headers=headers or {})
                    res = conn.getresponse()
                    return res.status, res.read()
                finally:
                    conn.close()
            try:
                self.assertEqual(call('GET','/',{'Host':'invalid'})[0],403)
                self.assertEqual(call('GET','/../pyproject.toml')[0],404)
                self.assertEqual(call('POST','/api/status')[0],403)
                headers={'X-Editor':server.key}
                self.assertEqual(call('POST','/api/status',dict(headers,Origin='https://invalid.example'))[0],403)
                self.assertEqual(call('POST','/api/export',headers)[0],400)
                self.assertEqual(json.loads(call('POST','/api/status',headers)[1])['project'],p.id)
                self.assertEqual(call('GET',p.clip,{'Range':'bytes=0-3'}),(206,b'RIFF'))
                headers['X-Project']=p.id
                response=call('POST','/api/draft',headers,b'{"start":0.5,"end":1}')
                self.assertEqual(response[0],200)
                key=json.loads(response[1])['draft']['id']
                self.assertEqual(call('POST','/api/keep',headers,json.dumps({'id':key}))[0],200)
                url=json.loads(call('POST','/api/export',headers)[1])['wav']
                self.assertEqual(call('GET',url,{'Range':'bytes=0-3'}),(206,b'RIFF'))
            finally:
                server.shutdown()
