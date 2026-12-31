"""Loopback editor with single-writer operations and byte-range media playback."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import json
import re
import secrets
import shutil
import subprocess
import tempfile
import threading
from urllib.parse import unquote, quote

from .destination import Destination, safe_base, suggested_name

from .project import Project, capabilities

UI = Path(__file__).with_name('ui')
TYPES = {
    '.mp4': 'video/mp4', '.m4v': 'video/mp4', '.mov':'video/quicktime', '.mkv':'video/x-matroska',
    '.webm':'video/webm', '.wav':'audio/wav', '.aiff':'audio/aiff', '.aif':'audio/aiff',
    '.flac':'audio/flac', '.mp3':'audio/mpeg', '.m4a':'audio/mp4', '.ogg':'audio/ogg',
    '.opus':'audio/ogg', '.aac':'audio/aac', '.caf':'audio/x-caf',
}
STATIC = {'/':'index.html', '/app.js':'app.js', '/app.css':'app.css', '/mark.svg':'mark.svg'}
MIME = {'.html':'text/html', '.js':'text/javascript', '.css':'text/css', '.svg':'image/svg+xml'}


class Local(ThreadingHTTPServer):
    daemon_threads = False
    allow_reuse_address = False

    def __init__(self, port, root):
        self.root = Path(root)
        self.key = secrets.token_urlsafe(32)
        self.lock = threading.Lock()
        self.project = None
        self.destination = Destination(self.root)
        super().__init__(('127.0.0.1', port), Editor)
        self.host = f'127.0.0.1:{self.server_port}'
        self.origin = 'http://' + self.host


class Editor(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(90)

    def _valid_host(self):
        return (self.headers.get('Host') == self.server.host and
                self.headers.get('Origin', self.server.origin) == self.server.origin and
                self.headers.get('Sec-Fetch-Site', 'none') in ('none','same-origin'))

    def _headers(self, status, kind, length):
        self.send_response(status)
        self.send_header('Content-Type', kind)
        self.send_header('Content-Length', str(length))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Cross-Origin-Resource-Policy', 'same-origin')
        self.send_header('Content-Security-Policy', "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                         "object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")

    def _reply(self, obj, status=200):
        body = json.dumps(obj, allow_nan=False).encode()
        self._headers(status, 'application/json', len(body))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if not self._valid_host():
            return self.send_error(403)
        if self.path in STATIC:
            f = UI / STATIC[self.path]
            data = f.read_bytes().replace(b'__EDITOR_KEY__', self.server.key.encode())
            self._headers(200, MIME[f.suffix]+'; charset=utf-8', len(data))
            self.end_headers()
            return self.wfile.write(data)
        project = self.server.project
        if project and self.path.startswith('/file/'):
            key, marker, encoded = self.path[6:].partition('?name=')
            entry = project.links.get(key)
            if entry:
                try:
                    path, download = entry
                    if marker:
                        if not download or path not in getattr(project, 'export_files', {}).values():
                            return self.send_error(404)
                        download = safe_base(unquote(encoded)) + path.suffix
                    return self._serve(path, download)
                except ValueError:
                    return self.send_error(400)
                except (ConnectionError, TimeoutError):
                    return
                except FileNotFoundError:
                    pass
        self.send_error(404)

    def _serve(self, path, download):
        with path.open('rb') as f:
            size = f.seek(0, 2)
            start, end = 0, size-1
            hdr = self.headers.get('Range')
            if hdr:
                m = re.fullmatch(r'bytes=(\d*)-(\d*)', hdr.strip())
                if not m or not any(m.groups()):
                    return self.send_error(416)
                if m[1]:
                    start = int(m[1])
                    if m[2]:
                        end = min(end, int(m[2]))
                else:
                    start = max(0, size-int(m[2]))
                if start > end:
                    return self.send_error(416)
            left = end-start+1
            self._headers(206 if hdr else 200, TYPES.get(path.suffix, 'application/octet-stream'), left)
            self.send_header('Accept-Ranges', 'bytes')
            if hdr:
                self.send_header('Content-Range', f'bytes {start}-{end}/{size}')
            if download:
                # Encode UTF-8 and all delimiters, including quotes and newlines.
                encoded = quote(download, safe='')
                self.send_header('Content-Disposition',
                                 f"attachment; filename*=UTF-8''{encoded}")
            self.end_headers()
            f.seek(start)
            while left:
                data = f.read(min(262144,left))
                if not data:
                    return
                self.wfile.write(data)
                left -= len(data)

    def do_POST(self):
        server = self.server
        if not self._valid_host() or self.headers.get('X-Editor') != server.key:
            return self._reply({'error':'请从本机的编辑页操作。'},403)
        if not server.lock.acquire(blocking=False):
            return self._reply({'error':'已有任务在处理，请稍候。'},409)
        try:
            self._reply(self._action())
        except (BrokenPipeError, ConnectionResetError):
            pass
        except (ValueError, TypeError, OverflowError) as error:
            self._reply({'error':str(error)[:180] if isinstance(error, ValueError) else '输入参数有误。'},400)
        except (subprocess.SubprocessError, OSError, RuntimeError, ImportError):
            self._reply({'error':'处理未完成。请检查源文件、FFmpeg、模型环境和可用磁盘空间。'},422)
        finally:
            server.lock.release()

    def _action(self):
        server = self.server
        project = server.project
        if not self.path.startswith('/api/'):
            raise ValueError('未知操作。')
        op = self.path[5:]
        size = int(self.headers.get('Content-Length','0'))
        upload = op in ('open','take','bed')
        if not 0 <= size <= (8 * 1024**3 if upload else 16384) or self.headers.get('Transfer-Encoding'):
            raise ValueError('文件超过 8 GiB 或请求过长。')
        if op == 'status':
            return project.state() if project else {'capabilities': capabilities()}
        if (self.headers.get('X-Project', '') != (project.id if project else '')):
            raise ValueError('其他页面已切换素材，请刷新本页。')
        if op not in ('open','demo') and not project:
            raise ValueError('请导入素材。')
        if upload or op == 'demo':
            with tempfile.TemporaryDirectory(dir=server.root) as tmp:
                name = unquote(self.headers.get('X-Name',''))[:255]
                src = None
                if upload:
                    ext = Path(name).suffix.lower()
                    if ext not in TYPES or not size:
                        raise ValueError('请选择受支持的非空影音文件。')
                    if size * 2 > shutil.disk_usage(tmp).free:
                        raise ValueError('本机临时存储空间不足。')
                    src = Path(tmp)/('input'+ext)
                    with src.open('xb') as f:
                        while size:
                            part = self.rfile.read(min(size, 512*1024))
                            if not part:
                                raise ValueError('读取素材中断。')
                            size -= len(part)
                            f.write(part)
                    if op != 'open':
                        return project.upload(op, src, name)
                new = Project(tempfile.mkdtemp(dir=server.root))
                try:
                    state = new.open(src, name)
                except Exception:
                    shutil.rmtree(new.root, ignore_errors=True)
                    raise
                server.project = new
                if project:
                    shutil.rmtree(project.root, ignore_errors=True)
                return state
        data = json.loads(self.rfile.read(size) or b'{}')
        if not isinstance(data, dict):
            raise ValueError('请求格式错误。')
        if op == 'scan':
            return project.scan(data)
        if op in ('draft','reference'):
            return project.render(data, reference=op=='reference')
        if op in ('keep','remove'):
            return project.update(op, data.get('id'))
        if op == 'export':
            files = project.export()
            return dict(files, export=project.export_key, folder=server.destination.info(),
                        name=suggested_name(project.name),
                        videoExt=project.export_files['video'].suffix if files.get('video') else '')
        if op == 'choose-folder':
            return server.destination.choose()
        if op == 'save':
            return server.destination.save(data, project)
        raise ValueError('未知操作。')
