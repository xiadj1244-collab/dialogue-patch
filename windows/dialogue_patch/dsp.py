"""Sample-aligned local dialogue patches and matched A/B previews."""

import math
import subprocess
from pathlib import Path
from typing import Callable, Union

import numpy as np
import soundfile as sf
from scipy.ndimage import binary_closing, binary_opening

from .media import ffmpeg

RATE = 44100
HOP = RATE // 100  # 10 ms speech-energy blocks
MAX_SECONDS = 45


def _tell(progress, fraction, message):
    if progress:
        progress(fraction, message)


def _bounds(inp, start, end):
    if inp.samplerate != RATE or inp.channels not in (1, 2):
        raise ValueError("请先提取为 44100 Hz 单声道或立体声 WAV。")
    if not (math.isfinite(start) and math.isfinite(end) and 0 <= start < end):
        raise ValueError("请检查所选台词的开始和结束时间。")
    if end > (inp.frames + 0.5) / RATE:
        raise ValueError("结束时间超出了音轨范围。")
    lo, hi = round(start * RATE), round(end * RATE)
    if not RATE // 10 <= hi - lo <= MAX_SECONDS * RATE:
        raise ValueError(f"请选取 0.1 至 {MAX_SECONDS} 秒台词，两端留一点空隙。")
    return lo, hi


def _read(inp, a, b):
    inp.seek(a)
    data = inp.read(b - a, dtype="float32", always_2d=True)
    if len(data) != b - a or not np.isfinite(data).all() or np.max(np.abs(data)) > 16:
        raise ValueError("音频数据无效或不完整。")
    return data


def _rms(x):
    return float(np.sqrt(np.mean(x ** 2, dtype=np.float64)))


def _fade(x, n):
    """Apply a symmetric raised-cosine fade in place."""
    size = min(len(x) // 2, n)
    w = np.sin(np.linspace(0, np.pi / 2, size, dtype=np.float32)) ** 2
    if x.ndim == 2:
        w = w[:, None]
    if size:
        x[:size] *= w
        x[-size:] *= w[::-1]
    return x


def _energy(x):
    data = x.reshape(len(x), -1)
    padded = np.pad(data, ((0, (-len(x)) % HOP), (0, 0)))
    return np.sqrt(np.mean(padded.reshape(-1, HOP * data.shape[1]) ** 2, axis=1))


def _activity(x, min_pause):
    """Ignore isolated clicks and join nearby voiced blocks into phrases."""
    e = _energy(x)
    reference = max(float(e.max()) * 0.33, float(np.quantile(e, 0.87)))
    active = e > max(2e-6, reference * 0.052)
    padded = np.pad(active, (4, 4))
    stable = binary_opening(binary_closing(padded, np.ones(4)), np.ones(3))[4:-4]
    idx = np.flatnonzero(stable if np.any(stable) else active)
    if not len(idx):
        raise ValueError("没有找到有效的说话声，请确认原片与新配音。")
    segments = np.split(idx, np.flatnonzero(np.diff(idx) > min_pause * 100) + 1)
    return [
        (max(0, int(i[0]) * HOP - 2 * HOP), min(len(x), int(i[-1] + 1) * HOP + 3 * HOP))
        for i in segments
    ]


def _retain_pauses(raw, voice, bed):
    """Restore the original background between phrases after neural separation."""
    mask = np.zeros(len(raw), np.float32)
    width = 4 * HOP
    ramp = np.sin(np.linspace(0, np.pi / 2, width, dtype=np.float32)) ** 2
    for begin, end in _activity(voice, 0.28):
        a, b = max(0, begin - 3 * HOP), min(len(raw), end + 6 * HOP)
        left, right = max(0, a - width), min(len(raw), b + width)
        mask[a:b] = 1
        mask[left:a] = np.maximum(mask[left:a], ramp[width - (a - left):])
        mask[b:right] = np.maximum(mask[b:right], ramp[::-1][:right - b])
    return raw + (bed - raw) * mask[:, None]


def _level(x):
    """Approximate active RMS, ignoring long silences."""
    energy = _energy(x)
    idx = energy > max(np.quantile(energy, 0.88) * 0.09, np.max(energy) * 0.024)
    return _rms(energy[idx]) if np.any(idx) else 0.0


def _mono(x):
    y = x.mean(axis=1)
    # A near-inverted stereo pair would otherwise produce a silent reference.
    if _rms(y) < 0.35 * _rms(x):
        y = x[:, np.argmax(np.mean(x ** 2, axis=0))].copy()
    return y


def _take(path):
    with sf.SoundFile(path) as inp:
        if inp.channels not in (1, 2) or inp.samplerate != RATE:
            raise ValueError("请先将新台词转为 44100 Hz 单声道或立体声 WAV。")
        if not 3 * HOP <= inp.frames <= MAX_SECONDS * RATE:
            raise ValueError(f"请提供 0.03 至 {MAX_SECONDS} 秒的新配音。")
        y = _mono(_read(inp, 0, inp.frames))
    y -= y.mean()
    if _level(y) < 1e-5:
        raise ValueError("新配音没有有效声音，请重新配音。")
    return y


def _tempo(x, factor):
    """Use FFmpeg's WSOLA filter with padding to preserve final aspirates."""
    if abs(factor - 1) < 0.008:
        return x
    chain = []
    while factor > 1.9:
        chain.append("atempo=1.8")
        factor /= 1.8
    chain.append(f"atempo={factor:.9f}")
    padded = np.pad(x, (4 * HOP, 6 * HOP))
    args = [
        ffmpeg(), "-nostdin", "-v", "error", "-f", "f32le", "-ar", str(RATE),
        "-ac", "1", "-i", "pipe:0", "-filter_threads", "1", "-af", ",".join(chain),
        "-ar", str(RATE), "-ac", "1", "-f", "f32le", "pipe:1",
    ]
    proc = subprocess.run(args, input=padded.astype("<f4").tobytes(), capture_output=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), timeout=60)
    if proc.returncode or not proc.stdout:
        raise ValueError("新台词时长调整失败，请检查这段配音。")
    y = np.frombuffer(proc.stdout, dtype="<f4")
    (a, b), = _activity(y, float("inf"))
    return y[a:b]


def _fit(x, possible, target):
    # Avoid stretching short takes into unnatural slow speech. Leave a tail instead.
    factor = max(0.80, len(x) / target)
    for _ in range(4):
        if factor > 2.5:
            break
        y = _tempo(x, factor)
        if len(y) <= possible:
            return y, factor
        # Actual atempo sample counts depend on the signal.
        factor *= (len(y) + HOP) / possible
    raise ValueError("这段配音比选区长太多，请放宽起止时间或缩短台词。")


def _place(voice, take):
    """Align each phrase when pause counts and phrase lengths are compatible."""
    original = _activity(voice, 0.25)
    spoken = _activity(take, 0.14)
    notes = []
    # A tiny detection blip must not be matched to an entire clause.
    if len(original) != len(spoken) or any(
        not 0.38 < (d - c) / (b - a) < 2.5
        for (a, b), (c, d) in zip(original, spoken)
    ):
        if len(original) > 1 or len(spoken) > 1:
            notes.append("新旧停顿不同，请核对口型。")
        original = [(original[0][0], original[-1][1])]
        spoken = [(spoken[0][0], spoken[-1][1])]
    out = np.zeros_like(voice)
    tempos = []
    for i, ((a, b), (c, d)) in enumerate(zip(original, spoken)):
        # Borrow some silence before resorting to larger speed changes.
        left = 0 if i == 0 else (a + original[i - 1][1]) // 2
        right = len(voice) if i + 1 == len(original) else (b + original[i + 1][0]) // 2
        target = b - a
        if d - c > 1.16 * target:
            target = min(int((d - c) / 1.16), right - a + min(a - left, 9 * HOP))
        if d - c > 1.52 * target:
            target = max(target, min(int((d - c) / 1.52), right - left))
        y, factor = _fit(take[c:d], right - left, target)
        tempos.append(factor)
        if len(y) < 0.76 * (b - a):
            notes.append("新配音偏短，请试听句尾。")
        begin = min(a, right - len(y))
        level = max(1e-7, _level(y))
        gains = np.array([_level(ch) / level for ch in voice[a:b].T], dtype=np.float32)
        out[begin:begin + len(y)] = _fade(y[:, None] * gains, int(0.005 * RATE))
    if len(tempos) > 1:
        notes.append(f"按原声分成 {len(tempos)} 段，变速 {min(tempos):.2f} 至 {max(tempos):.2f} 倍。")
    else:
        notes.append(f"配音速度 {tempos[0]:.2f} 倍。")
    if max(tempos) > 1.28 or min(tempos) < 0.83:
        notes.append("时长差较大，语速可能不自然。")
    return out, "".join(dict.fromkeys(notes))


def _bed(path, inp, a, b):
    if path is None:
        raise ValueError("请先导入与原声起点对齐的完整背景音轨。")
    with sf.SoundFile(path) as bg:
        if bg.samplerate != RATE or bg.channels not in (1, 2):
            raise ValueError("请先将背景音转为 44100 Hz 单声道或立体声 WAV。")
        if abs(bg.frames - inp.frames) > 5 * HOP or bg.frames < b:
            raise ValueError("背景音时长需与完整原声一致，并覆盖所选台词。")
        x = _read(bg, a, b)
    if inp.channels == bg.channels:
        return x
    return x.mean(axis=1, keepdims=True) if inp.channels == 1 else np.repeat(x, 2, axis=1)


def _voice_context(audio, left, right):
    """Expand a short reference within one continuous phrase, never the edit."""
    selection = audio[left:right]
    if len(selection) >= 2 * RATE:
        # Bound the prompt even when fixing a long selection.
        return selection[:8 * RATE]
    # Do not combine turns across a pause, or guess between multiple speakers.
    runs = [(x, y) for x, y in _activity(audio, .18)
            if min(y, right) - max(x, left) >= 3 * HOP]
    if len(runs) != 1:
        return selection
    x, y = runs[0]
    if y-x <= right-left or _rms(selection) < .1 * _rms(audio[x:y]):
        return selection
    return audio[x:y]


def _prepare(source, start, end, mode, bed, progress, auto_voice=False):
    _tell(progress, 0, "读取所选台词")
    with sf.SoundFile(source) as inp:
        a, b = _bounds(inp, start, end)
        p, q = max(0, a - RATE // 2), min(inp.frames, b + RATE // 2)
        before = _read(inp, p, q)
        raw = before[a - p:b - p]
        if _level(raw) < 1e-5:
            raise ValueError("选区只有静音，请调整起止时间。")
        pad = 2 * RATE if auto_voice and b-a < 2 * RATE else 0
        lo, hi = max(0, a-pad), min(inp.frames, b+pad)
        if mode == "bed" and pad and bed:
            hi = max(b, min(hi, sf.info(bed).frames))
        window = _read(inp, lo, hi) if pad and mode != "auto" else raw
        if mode == "replace":
            full_voice, full_bg = window, np.zeros_like(window)
        elif mode == "bed":
            full_bg = _bed(bed, inp, lo, hi)
            full_voice = window - full_bg
        elif mode == "auto":
            from .separator import separate
            full_voice, full_bg = separate(inp, lo, hi, progress)
        else:
            raise ValueError("无法识别所选混音方式。")
        # Crop the mix and timing guide back to exactly the selected samples.
        voice = full_voice[a-lo:b-lo]
        bg = full_bg[a-lo:b-lo]
        if mode == "auto":
            bg = _retain_pauses(raw, voice, bg)

    level = _level(voice)
    ratio = level / _level(raw)
    if level < 1e-5 or ratio < 0.003:
        raise ValueError("没有提取到清楚的人声，请检查选区和背景音轨。")
    if ratio < 0.21:
        note = "人声较弱，请留意背景音和其他说话声。"
    elif max(_rms(voice[:HOP]), _rms(voice[-HOP:])) > level * 0.36:
        note = "选区边界有较强声音，请试听首尾是否完整。"
    else:
        note = ""
    if mode == "auto":
        note += "已混回估算的背景音，请试听原词有无残留。"
    ref_voice = _voice_context(full_voice, a-lo, b-lo) if auto_voice else voice
    return voice, bg, before, a - p, note, ref_voice


def _check_output(folder, names, *inputs):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    for name in names:
        path = folder / name
        if path.is_symlink() or (
            path.exists() and any(path.samefile(p) for p in inputs if p is not None)
        ):
            raise ValueError("输出文件不能覆盖输入文件，请更换保存位置。")
    return folder


def _write_reference(folder, voice):
    ref = _mono(voice)
    ref *= 0.86 / max(1e-6, np.max(np.abs(ref)))
    sf.write(folder / "ref.wav", _fade(ref, 110), RATE, subtype="PCM_16")


def reference(source, start, end, folder, *, mode="replace", bed=None, progress=None) -> str:
    """Write just the original dialogue reference for use in a separate recording tool."""
    folder = _check_output(folder, ["ref.wav"], source, bed)
    voice, _, _, _, note, _ = _prepare(source, start, end, mode, bed, progress)
    _write_reference(folder, voice)
    _tell(progress, 1, "参考音频已就绪")
    return note or "已提取原声参考。"


def render(
    source: Path, start: float, end: float, replacement: Union[Path, Callable[[Path], Path]], folder: Path,
    *, mode="replace", gain_db=0.0, bed=None, progress=None, auto_voice=False,
) -> str:
    """Render one patch. Times are relative to the decoded audio stream in seconds.

    Inputs must be 44.1 kHz mono/stereo WAVs. A supplied bed spans the complete
    audio track from sample zero. A callback can synthesize a take from ref.wav.
    Use a separate output folder for each patch.
    """
    if not math.isfinite(gain_db) or abs(gain_db) > 18:
        raise ValueError("配音增益应在 -18 到 +18 dB 之间。")
    names = ("ref.wav", "before.wav", "preview.wav", "patch.wav")
    folder = _check_output(folder, names, source, None if callable(replacement) else replacement, bed)
    voice, bg, before, offset, note, ref_voice = _prepare(
        source, start, end, mode, bed, progress, auto_voice=auto_voice)
    ref = folder / "ref.wav"
    _write_reference(folder, ref_voice)
    take = _take(replacement(ref) if callable(replacement) else replacement)
    _tell(progress, 0.78, "对齐发音、停顿与音量")
    corrected, timing = _place(voice, take)
    corrected *= 10 ** (gain_db / 20)
    mix = bg + corrected
    peak = float(np.max(np.abs(mix)))
    if peak > 0.99:
        # Attenuate the patch as a whole to avoid hard clipping or gain pumping.
        mix *= 0.99 / peak
        note += "混合峰值过高，已降低选区音量防止失真。"

    raw = before[offset:offset + len(voice)]
    patch = raw + _fade(mix - raw, int(0.009 * RATE))
    if not np.isfinite(patch).all():
        raise ValueError("混合音频包含无效样本。")
    patch = np.clip(patch, -1, 1)
    after = before.copy()
    after[offset:offset + len(voice)] = patch
    _tell(progress, 0.92, "写入试听片段")
    sf.write(folder / "before.wav", before, RATE, subtype="PCM_16")
    sf.write(folder / "preview.wav", after, RATE, subtype="PCM_16")
    sf.write(folder / "patch.wav", patch, RATE, subtype="FLOAT")
    _tell(progress, 1, "试听已就绪")
    return timing + note
