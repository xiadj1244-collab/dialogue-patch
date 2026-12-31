"""A single editor session. Only opaque, server-issued file IDs cross the HTTP boundary."""
from pathlib import Path
import secrets
import shutil
import math
import tempfile

import soundfile as sf

from . import demo, dsp, media, recognition, separator, voices


def _id():
    return secrets.token_hex(16)


def _number(value):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError('请检查时间和音量设置。')
    return value


def _word(text, limit=200):
    if not isinstance(text, str) or len(text) > limit or '\0' in text:
        raise ValueError('输入过长或格式错误。')
    return text.strip()


def capabilities():
    return dict(asr=recognition.available(), isolation=separator.available(),
                qwen=voices.has_qwen())


def _auto_transcript(reference, lang):
    """Transcribe only the isolated speaker prompt. Audio-only is a valid fallback."""
    if lang != 'zh' or not recognition.available():
        return ''
    try:
        rows = recognition.scan(reference)
    except (ValueError, OSError, RuntimeError, ImportError):
        return ''
    text = '，'.join(row['text'].strip() for row in rows if row['text'].strip())
    return text if 1 < len(text) <= 200 else ''


class Project:
    def __init__(self, root):
        self.root = Path(root)
        self.id = _id()
        self.links = {}
        self.kept = []
        self.draft = None
        self.take = self.bed = None
        self.take_name = self.bed_name = ''
        self.wav = self.root / 'audio.wav'
        self.demo = ''
        self.meta = {}

    def _file(self, path, name=None):
        key = _id()
        self.links[key] = (path, name)
        return '/file/' + key

    def open(self, upload=None, name=''):
        if upload is None:
            demo.build(self.root)
            self.demo = 'tones'
            self.src = self.root / 'demo.mp4'
            name = '暮色渡口.mp4'
            self.take = self.root / 'example.wav'
            self.take_name = '替换提示音.wav'
        else:
            self.src = self.root / ('source' + upload.suffix)
            upload.rename(self.src)
        self.meta = media.decode(self.src, self.wav)
        if self.meta['duration'] - max(0, self.meta['offset']) < .1:
            raise ValueError('没有与画面重合的可编辑音频。')
        self.name = name
        self.clip = self._file(self.src)
        self.audio = self._file(self.wav)
        # About one peak every 5 ms in a seven-minute cut. Cap the payload for long files.
        limit = min(120000, max(2400, self.meta['frames'] // 220))
        self.peaks = [round(p, 4) for p in media.peaks(self.wav, limit)]
        return self.state()

    def state(self):
        return dict(project=self.id, name=self.name, meta=self.meta, clip=self.clip, audio=self.audio, peaks=self.peaks,
                    demo=self.demo, take=self.take_name, bed=self.bed_name, edits=self.edits(),
                    capabilities=capabilities())

    def edits(self):
        return [item['summary'] for item in self.kept]

    def _delete(self, directory):
        for key, (path, _) in list(self.links.items()):
            if directory in path.parents:
                self.links.pop(key, None)
        shutil.rmtree(directory, ignore_errors=True)

    def _discard(self):
        if self.draft:
            self._delete(self.draft['folder'])
            self.draft = None

    def upload(self, kind, src, name):
        output = self.root / (_id() + '.wav')
        if kind == 'take':
            media.decode_take(src, output)
        elif kind == 'bed':
            media.decode(src, output)
        else:
            raise ValueError('文件类别无效。')
        self._discard()
        previous = getattr(self, kind)
        if previous:
            previous.unlink(missing_ok=True)
        setattr(self, kind, output)
        setattr(self, kind+'_name', name)
        return dict(name=name)

    def scan(self, data):
        aliases = data.get('aliases', [])
        if not isinstance(aliases, list) or len(aliases) > 32:
            raise ValueError('请填写至多 32 个错读词。')
        rows = recognition.scan(self.wav, _word(data.get('target', ''), 16),
                                [_word(x, 16) for x in aliases])
        for row in rows:
            for item in [row] + row.get('words', []):
                for key in ('start', 'end', 'name_start', 'name_end'):
                    if key in item:
                        item[key] = min(self.meta['duration'], max(0, round(item[key]+self.meta['offset'], 4)))
        return dict(rows=rows)

    def _bounds(self, data):
        offset = self.meta['offset']
        a, b = (_number(data.get(key)) for key in ('start', 'end'))
        first = round((a-offset)*media.RATE)
        last = round((b-offset)*media.RATE)
        if a < 0 or first < -23 or last > self.meta['frames']+23:
            raise ValueError('选区超出音轨。')
        first, last = max(first, 0), min(self.meta['frames'], last)
        if not .1*media.RATE <= last-first <= 45*media.RATE:
            raise ValueError('请选择 0.1 至 45 秒的一段台词。')
        return first, last

    def render(self, data, reference=False):
        a, b = self._bounds(data)
        mode = data.get('mode', 'replace' if self.demo=='tones' else 'auto')
        if mode == 'auto' and not separator.available():
            raise ValueError('分离模型未就绪，请重启安装程序或手动选择其他背景处理方式。')
        if mode not in ('auto', 'replace', 'bed') or (mode == 'bed' and not self.bed):
            raise ValueError('请检查背景处理模式，或导入与原片对齐的纯背景音轨。')
        args = self.wav, a/media.RATE, b/media.RATE
        options = dict(mode=mode, bed=self.bed if mode == 'bed' else None)
        folder = Path(tempfile.mkdtemp(dir=self.root))
        try:
            if reference:
                note = dsp.reference(*args, folder, **options)
                return dict(note=note, url=self._file(folder/'ref.wav', 'reference.wav'))
            voice_info = {}
            engine = data.get('engine', 'file')
            if engine == 'file':
                if not self.take:
                    raise ValueError('请先导入替换录音。')
                take = self.take
                label = self.take_name
            elif engine == 'qwen':
                if data.get('consent') is not True:
                    raise ValueError('请确认已获原声音色使用授权。')
                lang = data.get('lang', 'zh')
                label = _word(data.get('text'))
                if not label:
                    raise ValueError('请输入正确台词。')
                raw = folder/'voice.wav'
                manual = _word(data.get('original', ''))
                options['auto_voice'] = not manual and data.get('context', True) is True
                # Reuse the reference extracted during background preparation.
                def synthesize(reference):
                    transcript = manual or _auto_transcript(reference, lang)
                    voice_info['source'] = ('manual' if manual else
                                            'recognized' if transcript else 'audio')
                    voice_info['seconds'] = round(sf.info(reference).duration, 2)
                    voices.qwen(label, lang, reference, transcript, raw)
                    filename = folder/'take.wav'
                    media.decode_take(raw, filename)
                    return filename
                take = synthesize
            else:
                raise ValueError('不支持该配音方式。请选择原声改词或导入录音。')
            note = dsp.render(*args, take, folder, gain_db=_number(data.get('gain', 0)), **options)
        except Exception:
            self._delete(folder)
            raise
        self._discard()
        summary = dict(id=_id(), label=label, start=data['start'], end=data['end'],
                       before=self._file(folder/'before.wav'), after=self._file(folder/'preview.wav'),
                       ref=self._file(folder/'ref.wav', 'reference.wav'))
        self.draft = dict(summary=summary, first=a, last=b, folder=folder)
        return dict(note=note, draft=summary, voice=voice_info)

    def update(self, op, key):
        if op == 'keep':
            item = self.draft
            if not item or item['summary']['id'] != key:
                raise ValueError('试听已过期，请重新生成。')
            if any(x['first'] < item['last'] and item['first'] < x['last'] for x in self.kept):
                raise ValueError('与已确认的修改重叠。请先移除旧修改或调整时间。')
            self.kept.append(item)
            self.kept.sort(key=lambda x: x['first'])
            self.draft = None
        else:
            item = next((x for x in self.kept if x['summary']['id'] == key), None)
            if not item:
                raise ValueError('未找到该处修改。')
            self.kept.remove(item)
            self._delete(item['folder'])
        return dict(edits=self.edits())

    def export(self):
        edits = [(x['first'], x['last'], x['folder']/'patch.wav') for x in self.kept]
        dest = self.root/_id()
        files = media.export(self.src, self.wav, self.meta, edits, dest)
        if hasattr(self, 'last_export'):
            self._delete(self.last_export)
        self.last_export = dest
        self.export_key = _id()
        self.export_files = files
        return {key:self._file(path, 'dialogue-patched'+path.suffix) for key,path in files.items() if path}
