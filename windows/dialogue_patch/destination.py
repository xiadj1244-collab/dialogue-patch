"""One native, session-scoped export destination. Never take paths from the page."""
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import sys
import unicodedata
from contextlib import ExitStack

RESERVED = re.compile(r'^(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:LPT|COM)[0-9¹²³]) *(?:\.|$)', re.I)
UNSAFE = re.compile(r'[\\/:*?"<>|\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]')
SUFFIX = re.compile(r'(?:\.(?:mp4|mov|m4v|mkv|wav|mp3|flac|aiff?|aac|m4a|ogg|webm))+$', re.I)


def safe_base(name):
    if not isinstance(name, str):
        raise ValueError('请填写文件名。')
    name = SUFFIX.sub('', unicodedata.normalize('NFC', name).strip()).strip()
    if not name or name.startswith('.') or name.endswith('.') or UNSAFE.search(name) or RESERVED.match(name):
        raise ValueError('请填写有效的 Windows 文件名，不要输入路径或保留名称。')
    if len(name.encode('utf8')) > 210:
        raise ValueError('文件名太长，请缩短后再保存。')
    return name


def suggested_name(name):
    stem = UNSAFE.sub('_', Path(name).stem).strip(' .')
    stem = stem.encode('utf8')[:190].decode('utf8','ignore').strip(' .')
    return (stem or '对白') + '_改配'


def pick(previous):
    """Choose a directory via Windows Shell on this request's STA thread."""
    if sys.platform != 'win32':
        raise ValueError('请使用浏览器下载。')
    import ctypes as ct
    from ctypes import wintypes as wt

    class BrowseInfo(ct.Structure):
        _fields_ = [('owner', wt.HWND), ('root', ct.c_void_p), ('display', wt.LPWSTR),
                    ('title', wt.LPCWSTR), ('flags', wt.UINT), ('callback', ct.c_void_p),
                    ('param', wt.LPARAM), ('icon', ct.c_int)]

    shell, ole = ct.WinDLL('shell32'), ct.WinDLL('ole32')
    ole.CoInitializeEx.argtypes = [ct.c_void_p, wt.DWORD]
    ole.CoInitializeEx.restype = ct.c_long
    ole.CoTaskMemFree.argtypes = [ct.c_void_p]
    ole.CoTaskMemFree.restype = None
    ole.CoUninitialize.restype = None
    shell.SHBrowseForFolderW.argtypes = [ct.POINTER(BrowseInfo)]
    shell.SHBrowseForFolderW.restype = ct.c_void_p
    shell.SHGetPathFromIDListW.argtypes = [ct.c_void_p, wt.LPWSTR]
    shell.SHGetPathFromIDListW.restype = wt.BOOL
    if ole.CoInitializeEx(None, 2) < 0:
        raise ValueError('无法打开系统选择器，请使用浏览器下载。')
    try:
        display = ct.create_unicode_buffer(260)
        info = BrowseInfo(None, None, ct.cast(display, wt.LPWSTR), '对白补丁 · 选择成品保存文件夹',
                          0x51, None, 0, 0)
        item = shell.SHBrowseForFolderW(ct.byref(info))
        if not item:
            return None
        try:
            path = ct.create_unicode_buffer(260)
            if not shell.SHGetPathFromIDListW(item, path) or not Path(path.value).is_absolute():
                raise ValueError('无法使用所选位置，请选一个路径较短的本地文件夹。')
            return Path(path.value)
        finally:
            ole.CoTaskMemFree(item)
    finally:
        ole.CoUninitialize()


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
                        handle = (directory / name).open('xb')
                    except FileExistsError:
                        break
                    outputs.append(handles.enter_context(handle))
                    owned[name] = _identity(os.fstat(handle.fileno()))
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
                        if _identity((directory / name).lstat()) == identity:
                            (directory / name).unlink()
                    except OSError:
                        pass
    raise ValueError('同名文件过多，请换一个文件名。')


class Destination:
    def __init__(self, temporary_root):
        self.root = Path(temporary_root).resolve()
        self.folder = self.identity = self.token = None

    def info(self):
        return dict(available=sys.platform == 'win32', token=self.token,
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
            if self.folder.resolve(strict=True) != self.folder or _identity(self.folder.stat()) != self.identity:
                raise ValueError('文件夹已被移动或替换，请重新选择。')
            names = _write_group(self.folder, sources, base)
        except OSError as exc:
            raise ValueError('未能完整保存，请检查文件夹权限和剩余空间，或换个文件夹重试。') from exc
        return dict(names=names, path=str(self.folder))
