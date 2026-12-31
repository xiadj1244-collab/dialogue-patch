"""Session-scoped native folder selection and lossless export naming."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, mock

from dialogue_patch import destination


class DestinationTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root = self.base / 'temporary'
        self.root.mkdir()
        self.out = self.base / '输出 片段'
        self.out.mkdir()
        self.dest = destination.Destination(self.root)
        files = {'video': self.root / 'dialogue.mp4', 'wav': self.root / 'dialogue.wav'}
        for kind, src in files.items():
            src.write_bytes(kind.encode())
        self.project = SimpleNamespace(export_key='first', export_files=files)
        with mock.patch.object(destination, 'pick', return_value=self.out):
            info = self.dest.choose()
        self.request = dict(kind='both', name='对白', folder=info['token'], export='first')

    def save(self, **changes):
        return self.dest.save(dict(self.request, **changes), self.project)

    def contents(self):
        return {p.name: p.read_bytes() for p in self.out.iterdir()}

    def test_pair_reserves_one_free_number_even_with_only_one_collision(self):
        (self.out / '对白.wav').write_bytes(b'old wave')
        (self.out / '对白 (2).mp4').write_bytes(b'old video')
        result = self.save(name='  对白.MP4  ')
        self.assertEqual(result['names'], ['对白 (3).mp4', '对白 (3).wav'])
        self.assertEqual(result['path'], str(self.out))
        self.assertEqual(self.contents(), {
            '对白.wav': b'old wave', '对白 (2).mp4': b'old video',
            '对白 (3).mp4': b'video', '对白 (3).wav': b'wav',
        })

    def test_single_files_and_audio_only_export(self):
        self.save(kind='video')
        self.project.export_files['video'] = None
        self.save(kind='wav', name='对白.mp4.wav')
        self.save(kind='wav')
        for kind in ('both', 'video', 'unknown'):
            with self.assertRaises(ValueError):
                self.save(kind=kind)
        self.assertEqual(self.contents(), {
            '对白.mp4': b'video', '对白.wav': b'wav', '对白 (2).wav': b'wav',
        })

    def test_no_file_path_or_hidden_name(self):
        for name in (None, '', ' ', '.', '..', '.hidden', 'bad.', 'a:b', 'a/b',
                     '../escape', r'a\b', 'a\x00b', 'a\nb', 'a\u202eb', '长' * 71):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.save(name=name)
        self.assertEqual(self.contents(), {})
        self.assertFalse((self.base / 'escape.mp4').exists())

    def test_default_name(self):
        self.assertEqual(destination.suggested_name('视频 (3).mp4'), '视频 (3)_改配')
        suggested = destination.suggested_name('长' * 200 + '.mov')
        self.assertEqual(destination.safe_base(suggested), suggested)

    def test_picker_cancel_retains_destination_and_new_choice_expires_it(self):
        target = self.base / '新位置'
        target.mkdir()
        previous = self.dest.info()
        with mock.patch.object(destination, 'pick', side_effect=[None, target]) as pick:
            self.assertTrue(self.dest.choose()['cancelled'])
            self.assertEqual(self.dest.info(), previous)
            current = self.dest.choose()
            pick.assert_called_with(self.out)
        self.assertNotEqual(previous['token'], current['token'])
        with self.assertRaises(ValueError):
            self.save()
        self.assertEqual(self.contents(), {})
        self.save(folder=current['token'], kind='video')
        self.assertEqual((target / '对白.mp4').read_bytes(), b'video')

    def test_picker_protocol_without_opening_native_ui(self):
        with mock.patch.object(destination, 'PICKER', self.root / 'dialogue.wav'), \
             mock.patch.object(destination.subprocess, 'run') as run:
            run.return_value = SimpleNamespace(returncode=0, stdout=str(self.out).encode())
            self.assertEqual(destination.pick(self.out), self.out)
            self.assertEqual(run.call_args.args[0][-1], str(self.out))
            run.return_value = SimpleNamespace(returncode=2, stdout=b'')
            self.assertIsNone(destination.pick(None))
            for code, path in ((0, b''), (0, b'relative'), (1, b'')):
                run.return_value = SimpleNamespace(returncode=code, stdout=path)
                with self.assertRaises(ValueError):
                    destination.pick(None)

    def test_bad_directory_does_not_replace_previous_choice(self):
        sub = self.root / 'staging'
        sub.mkdir()
        previous = self.dest.info()
        for choice in (self.root, sub, self.base / 'missing', self.project.export_files['wav']):
            with mock.patch.object(destination, 'pick', return_value=choice), self.assertRaises(ValueError):
                self.dest.choose()
            self.assertEqual(self.dest.info(), previous)

    def test_directory_replaced_at_same_path(self):
        self.out.rename(self.base / 'renamed')
        self.out.mkdir()
        with self.assertRaises(ValueError):
            self.save()
        self.assertEqual(self.contents(), {})

    def test_stale_export_or_forged_folder(self):
        with self.assertRaises(ValueError):
            self.save(folder=str(self.out))
        self.project.export_key = 'second'
        with self.assertRaises(ValueError):
            self.save()
        self.assertEqual(self.contents(), {})

    def test_failure_during_second_copy_removes_only_new_files(self):
        (self.out / '对白.mp4').write_bytes(b'existing')
        def fail_on_audio(src, dst, **kwargs):
            if src.name.endswith('.wav'):
                dst.write(b'partial')
                raise OSError('disk full')
            dst.write(src.read())
        with mock.patch.object(destination.shutil, 'copyfileobj', side_effect=fail_on_audio) as copy:
            with self.assertRaises(ValueError):
                self.save()
            self.assertEqual(copy.call_count, 2)
        self.assertEqual(self.contents(), {'对白.mp4': b'existing'})
