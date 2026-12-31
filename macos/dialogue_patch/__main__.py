import argparse
from pathlib import Path
import tempfile
import webbrowser

from . import media, dsp, __version__
from .server import Local


def main():
    parser = argparse.ArgumentParser(prog='dialogue-patch')
    parser.add_argument('--version', action='version', version=__version__)
    sub = parser.add_subparsers(dest='action')
    serve = sub.add_parser('serve', help='open the local editor')
    serve.add_argument('--port', type=int, default=0)
    serve.add_argument('--no-browser', action='store_true')
    patch = sub.add_parser('patch', help='replace one interval from a recording')
    patch.add_argument('source', type=Path)
    patch.add_argument('take', type=Path)
    patch.add_argument('--start', type=float, required=True)
    patch.add_argument('--end', type=float, required=True)
    patch.add_argument('--output', type=Path, required=True)
    patch.add_argument('--gain', type=float, default=0)
    group = patch.add_mutually_exclusive_group()
    group.add_argument('--bed', type=Path)
    group.add_argument('--demucs', action='store_true')
    args = parser.parse_args()
    try:
        media.ffmpeg()
        media.ffprobe()
        with tempfile.TemporaryDirectory(prefix='dialogue-patch-') as tmp:
            root = Path(tmp)
            if args.action == 'patch':
                wav, take = root/'source.wav', root/'new.wav'
                meta = media.decode(args.source, wav)
                media.decode_take(args.take, take)
                bed = None
                if args.bed:
                    bed = root/'background.wav'
                    media.decode(args.bed, bed)
                mode = 'bed' if bed else 'demucs' if args.demucs else 'replace'
                start, stop = args.start-meta['offset'], args.end-meta['offset']
                print(dsp.render(wav, start, stop, take, root/'edit', mode=mode, bed=bed, gain_db=args.gain))
                edit = (round(start*media.RATE),round(stop*media.RATE),root/'edit/patch.wav')
                for file in media.export(args.source, wav, meta, [edit], args.output).values():
                    if file:
                        print(file)
                return
            with Local(getattr(args, 'port', 0), root) as server:
                print(f'{server.origin}/   •   Ctrl+C 停止服务并清除临时文件', flush=True)
                if not getattr(args, 'no_browser', False):
                    webbrowser.open(server.origin+'/')
                server.serve_forever()
    except KeyboardInterrupt:
        pass
    except (ValueError, OSError, RuntimeError) as exc:
        parser.error(str(exc))


if __name__ == '__main__':
    main()
