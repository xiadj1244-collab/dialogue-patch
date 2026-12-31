"""Optional, offline vocal separation with the original HTDemucs 6-source checkpoint."""

import hashlib
import io
import os
import sys
from fractions import Fraction
from importlib.util import find_spec
from pathlib import Path

import numpy as np
from scipy import signal
from scipy.ndimage import gaussian_filter

# Only this specific HTDemucs checkpoint is accepted. Never fetch weights at runtime.
SHA256 = "34c22ccb381c6f9fdbf324f04e1e2fe21aaaf293f5ded163a162697ff9a02ddd"
RATE = 44100


def available() -> bool:
    """Check configuration cheaply. Imports and checksum verification happen on use."""
    try:
        return (
            sys.version_info >= (3, 11)
            and Path(os.getenv("DIALOGUE_PATCH_MODEL", "")).expanduser().is_file()
            and all(find_spec(name) is not None for name in ("demucs", "torch", "torchaudio"))
        )
    except (OSError, RuntimeError, ImportError):
        return False


def _load():
    if not available():
        raise ValueError("人声分离需要 Python 3.11 以上、Demucs 和本地模型 DIALOGUE_PATCH_MODEL。")
    path = Path(os.environ["DIALOGUE_PATCH_MODEL"]).expanduser()
    # Validate exactly the bytes to be loaded, even if the file changes concurrently.
    with path.open("rb") as f:
        data = f.read(54_996_327 + 1)
    if hashlib.sha256(data).hexdigest() != SHA256:
        raise ValueError("模型校验失败，请检查本地 5c90dfd2-34c22ccb.th 文件。")

    try:
        import torch
        from demucs.htdemucs import HTDemucs
        from demucs.states import load_model
    except (ImportError, OSError) as exc:
        raise ValueError("请检查 Demucs、torch 和 torchaudio 的版本是否兼容。") from exc

    torch.set_num_threads(min(4, torch.get_num_threads()))
    with torch.serialization.safe_globals([HTDemucs, Fraction]):
        package = torch.load(io.BytesIO(data), weights_only=True, map_location="cpu")
    if package["klass"] is not HTDemucs:
        raise ValueError("模型类型不匹配。")
    model = load_model(package).eval().requires_grad_(False)
    if model.samplerate != RATE:
        raise ValueError("模型采样率不匹配。")
    return model


def _vocals(model, x):
    import torch

    with torch.inference_mode():
        xt = torch.from_numpy(x.T.copy())
        if x.shape[1] == 1:
            xt = xt.repeat(2, 1)
        # An arithmetic channel mean may cancel out-of-phase stereo content.
        scale = xt.std().clamp_min(1e-5)
        result = model((xt / scale)[None])[0] * scale
        stem = result[model.sources.index("vocals")].T.numpy()
        return stem.copy() if x.shape[1] == 2 else stem.mean(axis=1, keepdims=True)


def _background(x, voice):
    """Reduce vocal bleed only in vocal-dominant bins with one mask for both channels."""
    size, overlap = 1536, 1152

    def spec(audio):
        return signal.stft(audio.T, RATE, nperseg=size, noverlap=overlap)[2]

    def amplitude(s):
        return gaussian_filter(np.abs(s).mean(axis=0), (0.9, 0.6))

    bg = spec(x - voice)
    v, r = amplitude(spec(voice)), amplitude(bg)
    w = np.clip((v / (v + r + 1e-7) - 0.53) / 0.36, 0, 1)
    gain = 1 - 0.97 * gaussian_filter(w * w * (3 - 2 * w), (0.8, 0.7))
    audio = signal.istft(bg * gain, RATE, nperseg=size, noverlap=overlap)[1]
    return audio.T[:len(x)]


def separate(inp, start, stop, progress=None):
    """Separate a bounded sample range, using adjacent sound for context."""
    if progress:
        progress(0.05, "加载本机人声分离模型")
    model = _load()
    window = int(model.segment * RATE)
    chunk, overlap = int(5.8 * RATE), int(0.35 * RATE)
    if stop - start <= window:
        chunk = window
    # Keep the STFT working set bounded as well as the inference window.
    vocal = np.empty((stop - start, inp.channels), np.float32)
    bed = np.empty_like(vocal)
    ramp = np.sin(np.linspace(0, np.pi / 2, overlap, dtype=np.float32))[:, None] ** 2
    left = start
    while left < stop:
        if progress:
            progress(0.12 + 0.6 * (left - start) / (stop - start), "分离原台词和环境声")
        right = min(left + chunk, stop)
        offset = max(0, min((left + right - window) // 2, inp.frames - window))
        inp.seek(offset)
        x = inp.read(window, dtype="float32", always_2d=True)
        if len(x) < right - offset or not np.isfinite(x).all():
            raise ValueError("人声分离所需的音频不完整。")
        y = _vocals(model, x)
        for dest, data in ((vocal, y), (bed, _background(x, y))):
            buf = data[left - offset:right - offset].copy()
            i = left - start
            if i:
                buf[:overlap] = dest[i:i + overlap] * (1 - ramp) + buf[:overlap] * ramp
            dest[i:i + len(buf)] = buf
        if right == stop:
            break
        left = right - overlap
    if not np.isfinite(vocal).all() or not np.isfinite(bed).all():
        raise ValueError("本机人声分离失败，请重新选择片段。")
    return vocal, bed
