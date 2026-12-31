"""Optional offline Chinese speech timing and pronunciation review. No downloads."""
from __future__ import annotations

import hashlib
import importlib.util
import math
import os
from pathlib import Path
import re

import numpy as np
import soundfile as sf
from scipy.signal import butter, resample_poly, sosfilt

_RATE = 16000
_MODEL = "model.int8.onnx"
_TOKENS = "tokens.txt"
_SHA256 = {
    _MODEL: "f36a0433bcf096bd6d6f11b80a3ac8bed110bdca632fe0d731df8d1a84475945",
    _TOKENS: "59aba8873a2ed1e122c25fee421e25f283b63290efbde85c1f01a853d83cb6e6",
}
_HAN = re.compile(r"[\u3400-\u9fff]")


def available() -> bool:
    """Cheap readiness check. Files are authenticated just before model loading."""
    directory = os.getenv("DIALOGUE_PATCH_ASR")
    if not directory:
        return False
    try:
        root = Path(directory).expanduser()
        return all((root / name).is_file() for name in _SHA256) and all(
            importlib.util.find_spec(module) is not None
            for module in ("sherpa_onnx", "pypinyin")
        )
    except (OSError, RuntimeError, ImportError):
        return False


def _verify(root):
    # Native recognition libraries may abort on malformed weights or vocabulary.
    for name, expected in _SHA256.items():
        sha = hashlib.sha256()
        with (root / name).open("rb") as source:
            for block in iter(lambda: source.read(1024 * 1024), b""):
                sha.update(block)
        if sha.hexdigest() != expected:
            raise ValueError(f"{name} 校验失败，请核对中文识别模型和词表。")


def _load():
    if not available():
        raise ValueError("中文识别组件未配置。可先手动选段，或按 docs/asr.md 安装。")
    root = Path(os.environ["DIALOGUE_PATCH_ASR"]).expanduser()
    try:
        _verify(root)
        import sherpa_onnx
        return sherpa_onnx.OfflineRecognizer.from_paraformer(
            paraformer=str(root / _MODEL), tokens=str(root / _TOKENS),
            num_threads=3, provider="cpu",
        )
    except (ImportError, OSError, RuntimeError) as exc:
        raise ValueError("无法加载中文识别组件，请核对依赖版本和模型目录。") from exc


def _terms(target, aliases):
    if aliases is None:
        aliases = []
    if not isinstance(target, str) or not isinstance(aliases, list) or len(aliases) > 32:
        raise ValueError("请提供一个正确词和最多 32 个疑似错读词。")
    terms = []
    for term in [target, *aliases]:
        if not isinstance(term, str):
            raise ValueError("每个词应为一段中文文字。")
        term = term.strip()
        if len(term) > 16 or not all(_HAN.fullmatch(c) for c in term):
            raise ValueError("每个词限 1 至 16 个汉字，不含空格和标点。")
        terms.append(term)
    target, aliases = terms[0], list(filter(None, terms[1:]))
    if aliases and not target:
        raise ValueError("请先填写正确词，再提供疑似错读词。")
    return target, aliases


def _phones(chars):
    from pypinyin import lazy_pinyin

    # Use the same per-character reading for references and recognized tokens.
    return tuple(lazy_pinyin(c)[0] if _HAN.fullmatch(c) else "" for c in chars)


def _matches(chars, times, target, aliases):
    """Map token starts to exclusive ends and whether a supplied misreading matched."""
    if not target:
        return {}
    patterns = {_phones(alias): True for alias in aliases}
    patterns[_phones(target)] = False  # homophones never prove a wrong reading
    lengths = sorted({len(key) for key in patterns}, reverse=True)
    phones = _phones(chars)
    hits = {}
    i = 0
    while i < len(chars):
        for size in lengths:
            end = i + size
            if end > len(chars) or phones[i:end] not in patterns:
                continue
            if any(times[k] - times[k - 1] > .7 for k in range(i + 1, end)):
                continue
            hits[i] = (end, patterns[phones[i:end]])
            i = end
            break
        else:
            i += 1
    return hits


def _read_chunks(path):
    """Choose quiet cuts for long clips, yielding audio timestamps before resampling."""
    with sf.SoundFile(path) as f:
        rate = f.samplerate
        if f.channels not in (1, 2) or rate < 1000:
            raise ValueError("台词识别需要单声道或立体声素材。")
        div = math.gcd(rate, _RATE)
        while f.tell() < len(f):
            start = f.tell()
            block = f.read(14 * rate, dtype="float32", always_2d=True)
            if not len(block):
                break
            if not np.isfinite(block).all():
                raise ValueError("音轨包含无效数据，无法识别。")
            x = block.mean(axis=1)
            if np.std(x) < .15 * np.std(block):
                x = block[:, 0]
            if f.tell() < len(f):
                # Find the quietest consecutive 400 ms between 7 and 12 seconds.
                step = rate // 50
                window = x[7 * rate : 7 * rate + step * 250].reshape(250, step)
                energy = np.mean(window ** 2, axis=1)
                k = int(np.argmin(np.convolve(energy, np.ones(20), "valid"))) + 10
                x = x[:7 * rate + k * step]
                f.seek(start + len(x))
            length = len(x) / rate
            if rate != _RATE:
                x = resample_poly(x, _RATE // div, rate // div)
            yield start / rate, length, x


def _envelope(x):
    """Speech-sensitive energy at 10 ms intervals for choosing the tail of a word."""
    filtered = sosfilt(butter(2, 155, "highpass", fs=_RATE, output="sos"), x)
    windows = np.pad(filtered, (0, -len(x) % 160)).reshape(-1, 160)
    v = np.mean(windows ** 2, axis=1)
    return 10 * np.log10(np.maximum(1.e-12, np.convolve(v, [.25, .5, .25], mode="same")))


def _tail(env, start, end):
    first, last = round(100 * start), round(100 * end)
    region = env[first:last]
    if len(region) < 5:
        return end
    highest = np.percentile(region, 90)
    threshold = min(highest - 11, max(highest - 23., np.percentile(region, 10) + 5.))
    nz = np.flatnonzero(region >= threshold)
    if len(nz) < 2:
        return end
    j = max(nz[-1] + 1, len(region) - 40)
    return min(end, (first + j) / 100 + .075)


def _tokenize(result, length, pad):
    times = list(result.timestamps)
    tokens = list(result.tokens)
    if not tokens:
        return []
    if len(times) != len(tokens):
        raise ValueError("未能定位台词，请先手动选取时间段。")
    info = []
    for token, t in zip(tokens, times):
        text = token.replace("@@", "").strip()
        if text and not text.startswith("<"):
            info.append((text, min(length, max(0., float(t) - pad))))
    return info


def _lines(info, x, offset, length, target, aliases):
    if not info:
        return []
    chars = [s for s, t in info]
    times = [t for s, t in info] + [length]
    env = _envelope(x)
    hits = _matches(chars, times, target, aliases)
    inside = {i for first, (end, _) in hits.items() for i in range(first + 1, end)}
    cuts = [0]
    for i in range(1, len(chars)):
        if i in inside:
            continue
        gap = times[i] - times[i - 1]
        if gap > .57 or (
            times[i] - times[cuts[-1]] > 9.5 or i - cuts[-1] >= 48
        ):
            cuts.append(i)
    cuts.append(len(chars))

    def stamp(t):
        return min(offset + length, round(float(offset + t), 3))

    def onset(i):
        margin = .10 if not i or times[i] - times[i - 1] > .42 else .015
        return max(0., times[i] - margin)

    def finish(i):
        begin = times[i - 1]
        limit = onset(i) if i < len(chars) else length
        if limit - begin < .31:
            return limit
        hi = _tail(env, max(0., begin - .04), min(limit, begin + .56))
        return min(limit, max(hi, begin + .23))

    rows = []
    for first, last in zip(cuts, cuts[1:]):
        a, b = onset(first), finish(last)
        if b - a < .09:
            continue
        words, units, positions = [], [], {}
        for i in range(first, last):
            if i > first and i not in inside and times[i] - times[i-1] > .41:
                units.append("，")
            token = chars[i]
            if i > first and token.isascii() and chars[i-1].isascii() and units[-1] != "，":
                units.append(" ")
            if i in hits:
                positions[i] = len(units)
            units.append(token)
            u = stamp(a if i == first else times[i])
            v = stamp(b if i == last - 1 else finish(i + 1))
            if v > u:
                words.append(dict(text=token, start=u, end=v))
        text = "".join(units)
        if not _HAN.search(text):
            continue
        row = dict(start=stamp(a), end=stamp(b), text=text, flag=False, suggest=text, words=words)
        # Keep the sentence intact. Each result edits one occurrence only.
        matched = False
        for index, pos in positions.items():
            stop, flag = hits[index]
            left, right = stamp(onset(index)), stamp(finish(stop))
            if right <= left:
                continue
            # Project.scan adjusts timestamps in place, so rows must own their words.
            rows.append(dict(row, words=[w.copy() for w in words], flag=flag,
                             name_text="".join(chars[index:stop]), name_start=left, name_end=right,
                             suggest="".join(units[:pos] + [target] + units[pos + stop - index:])))
            matched = True
        if not matched:
            rows.append(row)
    return rows


def scan(wav: Path, target: str = "", aliases: list[str] | None = None) -> list[dict]:
    """Return approximate Chinese lines and optional term matches in WAV-relative seconds."""
    target, aliases = _terms(target, aliases)
    recognizer = _load()
    lines = []
    for offset, length, x in _read_chunks(wav):
        if length < .16 or float(np.max(np.abs(x))) < 1.e-4:
            continue
        stream = recognizer.create_stream()
        pad = .24
        stream.accept_waveform(_RATE, np.pad(x, round(pad * _RATE)))
        recognizer.decode_stream(stream)
        tokens = _tokenize(stream.result, length, pad)
        lines.extend(_lines(tokens, x, offset, length, target, aliases))
    return lines
