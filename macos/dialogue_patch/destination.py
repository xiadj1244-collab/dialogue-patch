"""One native, session-scoped export destination. Never take paths from the page."""
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import subprocess
import sys
import unicodedata
from contextlib import ExitStack

PICKER = Path(sys.executable).resolve().parent.parent.parent / 'tools' / 'FolderPicker'
UNSAFE = re.compile(r'[\\/:\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]')
SUFFIX = re.compile(r'(?:\.(?:mp4|mov|m4v|mkv|wav|mp3|flac|aiff?|aac|m4a|ogg|webm))+$', re.I)


def safe_base(name):
    if not isinstance(name, str):
        raise ValueError('请填写文件名。')
    name = SUFFIX.sub('', unicodedata.normalize('NFC', name).strip()).strip()
    if not name or name.startswith('.') or name.endswith('.') or UNSAFE.search(name):
        raise ValueError('请填写有效的文件名，勿输入文件夹路径或以点开头。')
    if len(name.encode('utf8')) > 210:
        raise ValueError('文件名太长，请缩短后再保存。')
    return name


def suggested_name(name):
    stem = UNSAFE.sub('_', Path(name).stem).strip(' .')
    stem = stem.encode('utf8')[:190].decode('utf8','ignore').strip(' .')
    return (stem or '对白') + '_改配'


def pick(previous):
    if not PICKER.is_file():
        raise ValueError('文件夹选择器不可用，请改用浏览器下载。')
    args = [str(PICKER)]
    if previous and previous.is_dir():
        args.append(str(previous))
    try:
        result = subprocess.run(args, capture_output=True, timeout=300)
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError('未能打开或完成文件夹选择，请重试。') from exc
    if result.returncode == 2:
        return None
    if result.returncode or not result.stdout:
        raise ValueError('未能选择文件夹，请重试。')
    selected = Path(result.stdout.decode('utf8'))
    if not selected.is_absolute():
        raise ValueError('所选文件夹不可用。')
    return selected


def _identity(info):
    return info.st_dev, info.st_ino


def _write_group(directory, sources, base):
    """Reserve the entire group without clobbering existing files, even on exFAT."""
    for number in range(1, 10001):
        stem = base if number == 1 else f'{base} ({number})'
        names = [stem + src.suffix for src in sources]
        owned = {}
        committed = False
        try:
            with ExitStack() as handles:
                outputs = []
                for name in names:
                    try:
                        fd = os.open(name, os.O_CREAT | os.O_WRONLY | os.O_EXCL, 0o600,
                                     dir_fd=directory)
                    except FileExistsError:
                        break
                    outputs.append(handles.enter_context(os.fdopen(fd, 'wb')))
                    owned[name] = _identity(os.fstat(fd))
                if len(outputs) != len(sources):
                    continue
                for src, out in zip(sources, outputs):
                    with src.open('rb') as original:
                        shutil.copyfileobj(original, out, length=1024 * 1024)
                    out.flush()
                    if os.fstat(out.fileno()).st_size != src.stat().st_size:
                        raise OSError('incomplete copy')
            committed = True
            return names
        finally:
            if not committed:
                for name, identity in owned.items():
                    try:
                        if _identity(os.stat(name, dir_fd=directory, follow_symlinks=False)) == identity:
                            os.unlink(name, dir_fd=directory)
                    except OSError:
                        pass
    raise ValueError('同名文件过多，请换一个文件名。')


class Destination:
    def __init__(self, temporary_root):
        self.root = Path(temporary_root).resolve()
        self.folder = self.identity = self.token = None

    def info(self):
        return dict(available=PICKER.is_file(), token=self.token,
                    path=str(self.folder) if self.folder else '')

    def choose(self):
        choice = pick(self.folder)
        if choice is None:
            return dict(self.info(), cancelled=True)
        try:
            folder = choice.resolve(strict=True)
            info = folder.stat()
        except OSError as exc:
            raise ValueError('无法打开该文件夹，请另选保存位置。') from exc
        if not stat.S_ISDIR(info.st_mode) or folder.is_relative_to(self.root):
            raise ValueError('请在应用的临时目录之外选择保存位置。')
        self.folder = folder
        self.identity = _identity(info)
        self.token = secrets.token_hex(16)
        return self.info()

    def save(self, data, project):
        if not self.token or data.get('folder') != self.token:
            raise ValueError('保存位置已更改，请重新选择文件夹。')
        if not getattr(project, 'export_key', None) or data.get('export') != project.export_key:
            raise ValueError('这次导出已过期，请重新导出。')
        kind = data.get('kind')
        if kind not in ('video', 'wav', 'both'):
            raise ValueError('请选择需要保存的成品。')
        keys = ('video', 'wav') if kind == 'both' else (kind,)
        sources = [project.export_files.get(key) for key in keys]
        if not all(sources):
            raise ValueError('本次导出只有 WAV 音轨。')
        base = safe_base(data.get('name'))
        try:
            fd = os.open(self.folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                if _identity(os.fstat(fd)) != self.identity:
                    raise ValueError('文件夹已被移动或替换，请重新选择。')
                names = _write_group(fd, sources, base)
            finally:
                os.close(fd)
        except OSError as exc:
            raise ValueError('未能完整保存，请检查文件夹权限和剩余空间，或换个文件夹重试。') from exc
        return dict(names=names, path=str(self.folder))
