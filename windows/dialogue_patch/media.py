"""Local media I/O. UI times are relative to the first picture frame.

Edit boundaries are integer sample indices in the decoded 44.1 kHz float WAV.
The WAV carries all samples outside those half-open intervals unchanged.
"""
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

import numpy as np
import soundfile as sf

RATE = 44100
BLOCK = 65536
# Explicitly exclude playlists, concatenation scripts and image sequences.
# Use the same rules on BOTH probe and decode paths, including the final mux.
_FORMATS = "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,wav,mp3,flac,aac,aiff,caf,ogg"
_INPUT = ("-protocol_whitelist", "file", "-format_whitelist", _FORMATS)


def _binary(name: str) -> str:
    key = name.upper() + "_BINARY"
    binary = shutil.which(os.environ.get(key, name))
    if not binary and name == "ffmpeg" and key not in os.environ:
        try:
            import imageio_ffmpeg
            binary = imageio_ffmpeg.get_ffmpeg_exe()
        except (ImportError, RuntimeError):
            pass
    if not binary:
        raise ValueError(f"找不到 {name}。请安装 FFmpeg 工具套件，或设置 {key} 为可执行文件路径。")
    return binary


def ffmpeg() -> str:
    return _binary("ffmpeg")


def ffprobe() -> str:
    return _binary("ffprobe")


def _run(command, message, timeout=1800):
    try:
        return subprocess.run(
            command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, timeout=timeout, check=True,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        ).stdout
    except subprocess.TimeoutExpired as exc:
        raise ValueError("媒体处理超时，请截取较短的片段再试。") from exc
    except (OSError, subprocess.CalledProcessError) as exc:
        raise ValueError(message) from exc


def _number(value):
    if value is None or value == "N/A":
        return 0.0
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("素材时间信息损坏，请先重新封装。")
    return result


def _probe(src):
    if not src.is_file():
        raise ValueError("找不到本地素材，请重新选择文件。")
    fields = ("stream=index,codec_type,codec_name,start_time,duration,channels,width,height"
              ":stream_disposition=attached_pic:format=format_name")
    data = _run(
        [ffprobe(), "-v", "error", *_INPUT, "-show_entries", fields,
         "-of", "json", str(src.resolve())],
        "无法读取素材，请使用完整的本地视频或音频文件，不支持播放列表。", 60,
    )
    info = json.loads(data)
    tracks = info.get("streams", [])
    audio = next((s for s in tracks if s.get("codec_type") == "audio"), None)
    if not audio:
        raise ValueError("素材没有音轨，请选择带声音的文件。")
    if audio.get("channels") not in (1, 2):
        raise ValueError("请选择单声道或立体声素材，多声道请先混缩为双声道。")
    video = next((s for s in tracks if s.get("codec_type") == "video"
                  and not s.get("disposition", {}).get("attached_pic")), {})
    if video and not video.get("codec_name"):
        raise ValueError("无法识别画面编码，请先转换为 H.264 的 MP4 素材。")
    vstart = _number(video.get("start_time"))
    astart = _number(audio.get("start_time"))
    return {
        "video": video.get("codec_name", ""), "vindex": video.get("index"),
        "width": video.get("width", 0), "height": video.get("height", 0),
        "vstart": vstart, "offset": astart - vstart if video else 0.0,
        "aduration": _number(audio.get("duration")),
        "audio": audio.get("codec_name", ""), "channels": audio["channels"],
        "format": info.get("format", {}).get("format_name", ""),
    }


def _new(path):
    if path.exists() or path.is_symlink():
        raise ValueError("目标文件已存在，请使用新的文件名或输出目录。")


def _publish(staged, target):
    """Publish on the same filesystem without replacing concurrent writers."""
    try:
        os.link(staged, target)
    except FileExistsError as exc:
        raise ValueError("目标文件已存在，请使用新的文件名或输出目录。") from exc
    except OSError:
        # Removable media such as exFAT may not support hard links.
        with staged.open("rb") as src, target.open("xb") as dst:
            shutil.copyfileobj(src, dst)


def _decode(src, wav, take):
    src, wav = Path(src), Path(wav)
    _new(wav)
    meta = _probe(src)
    # Decode one extra sample to detect oversized takes even without reliable
    # metadata. MP4 edit lists can specify the true end before AAC tail padding.
    filters = [f"aresample={RATE}"]
    if take:
        filters.append(f"atrim=end_sample={45 * RATE + 1}")
    if meta["audio"] == "aac" and "mov" in meta["format"] and meta["aduration"] > 0:
        filters.append(f"atrim=end_sample={round(meta['aduration'] * RATE)}")
    wav.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=wav.parent) as tmp:
        out = Path(tmp) / "decoded.wav"
        _run(
            [ffmpeg(), "-v", "error", "-nostdin", "-n", "-xerror", *_INPUT,
             "-i", str(src.resolve()), "-map", "0:a:0", "-map_metadata", "-1",
             "-af", ",".join(filters), "-ac", "1" if take else str(meta["channels"]),
             "-c:a", "pcm_f32le", "-rf64", "auto", str(out.resolve())],
            "解码失败，请检查素材是否完整，以及磁盘剩余空间。",
        )
        info = sf.info(out)
        if info.frames < 1 or info.samplerate != RATE:
            raise ValueError("素材没有可编辑的声音。")
        if take and info.frames > 45 * RATE:
            raise ValueError("替换录音不能超过 45 秒，请先剪短。")
        meta.update(frames=info.frames, duration=meta["offset"] + info.frames / RATE)
        _publish(out, wav)
    return meta


def decode(src: Path, wav: Path) -> dict:
    """Decode first audio stream and return timeline metadata (seconds)."""
    return _decode(src, wav, False)


def decode_take(src: Path, wav: Path) -> None:
    """Normalize a correction recording to mono and enforce the 45 s limit."""
    _decode(src, wav, True)


def peaks(wav: Path, limit: int = 2400) -> list:
    """Return at most limit visual peaks, normalized to [0, 1]."""
    with sf.SoundFile(wav) as f:
        window = max(1, (len(f) + limit - 1) // limit)
        result = []
        for data in f.blocks(blocksize=window * max(1, 65536 // window), dtype="float32", always_2d=True):
            signal = np.max(np.abs(data), axis=1)
            if not np.isfinite(signal).all():
                raise ValueError("声音含无效样本，请检查源文件。")
            signal = np.pad(signal, (0, -len(signal) % window))
            result.extend(signal.reshape(-1, window).max(axis=1).tolist())
        maximum = max(max(result, default=0), 1e-8)
        return [(p / maximum) ** 0.65 for p in result]


def _copy(source, target, count):
    while count:
        block = source.read(min(BLOCK, count), dtype="float32", always_2d=True)
        if not len(block) or not np.isfinite(block).all():
            raise ValueError("音轨不完整或含无效样本，请重新导入。")
        target.write(block)
        count -= len(block)


def _splice(wav, meta, patches, target):
    with sf.SoundFile(wav) as source:
        if (source.samplerate, source.channels, source.frames) != (
            RATE, meta["channels"], meta["frames"]
        ):
            raise ValueError("原音轨已变化，请重新导入。")
        fmt = "RF64" if source.frames * 4 * source.channels >= 2**32 - 4096 else "WAV"
        with sf.SoundFile(target, "x", RATE, source.channels, subtype="FLOAT", format=fmt) as out:
            for start, stop, patch in sorted(patches, key=lambda p: p[0]):
                if not (type(start) is int and type(stop) is int
                        and source.tell() <= start < stop <= source.frames):
                    raise ValueError("选区重叠或超出音轨，请检查起止时间。")
                _copy(source, out, start - source.tell())
                with sf.SoundFile(patch) as clip:
                    if (clip.frames, clip.samplerate, clip.channels) != (
                        stop - start, RATE, source.channels
                    ):
                        raise ValueError("试听音频与选区长度或声道不匹配，请重新生成。")
                    _copy(clip, out, clip.frames)
                source.seek(stop)
            _copy(source, out, source.frames - source.tell())
    if sf.info(target).frames != meta["frames"]:
        raise ValueError("导出前后采样数不一致，请重新导入。")


def _mux(src, wav, meta):
    codec = meta["video"]
    ext = ".mp4" if codec in ("h264", "hevc", "av1", "mpeg4") else (
        ".mov" if "mov" in meta["format"] else ".mkv"
    )
    target = wav.with_suffix(ext)
    # Normalize the earlier of the two streams to t=0. Using -copyts avoids
    # subtracting the container start (which may belong to another stream).
    offset = meta["offset"]
    shift = max(0.0, -offset) - meta["vstart"]
    args = [ffmpeg(), "-v", "error", "-nostdin", "-n", "-copyts",
            "-itsoffset", f"{shift:.9f}", *_INPUT, "-i", str(src.resolve()),
            "-itsoffset", f"{max(0.0, offset):.9f}", *_INPUT, "-i", str(wav.resolve()),
            "-map", f"0:{meta['vindex']}", "-map", "1:a:0",
            "-map_metadata", "-1", "-map_chapters", "-1", "-c:v", "copy",
            "-c:a", "aac", "-b:a", "256k"]
    if ext != ".mkv":
        args.extend(["-movflags", "+faststart"])
        if codec == "hevc":
            args.extend(["-tag:v", "hvc1"])
    _run(args + [str(target.resolve())], "视频封装失败，请尝试 H.264 的 MP4 素材。")
    actual = _probe(target)
    # One AAC priming packet (1024 samples) and container timescale rounding
    # may affect the reported start even when decoded sounds remain in sync.
    if (any(actual[k] != meta[k] for k in ("video", "width", "height", "channels"))
            or abs(actual["offset"] - offset) > 0.03):
        raise ValueError("导出音画校验未通过，请检查原片的起始时间和编码。")
    return target


def export(src: Path, wav: Path, meta: dict, patches: list, dest: Path) -> dict:
    """Apply disjoint (start, stop, path) patches and copy the video bitstream."""
    if not patches:
        raise ValueError("请先选择至少一处试听结果。")
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    if any(dest.iterdir()):
        raise ValueError("请使用空的输出目录，避免覆盖已有文件。")
    with TemporaryDirectory(dir=dest) as tmp:
        audio = Path(tmp) / "dialogue.wav"
        _splice(wav, meta, patches, audio)
        movie = _mux(Path(src), audio, meta) if meta["video"] else None
        for path in [audio] + ([movie] if movie else []):
            _publish(path, dest / path.name)
    return {"wav": dest / audio.name, "video": dest / movie.name if movie else None}
