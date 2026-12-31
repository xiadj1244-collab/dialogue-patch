"""Local Qwen voice replacement. No automatic model downloads."""
import os
from pathlib import Path
import subprocess
import sys
import json


def has_qwen():
    model = os.getenv('DIALOGUE_PATCH_QWEN')
    return bool(model and (Path(model) / 'config.json').is_file()
                and Path(os.getenv('DIALOGUE_PATCH_PYTHON', sys.executable)).is_file())


def qwen(text, lang, reference, transcript, dest):
    if not has_qwen():
        raise ValueError('本机原声引擎未就绪。请检查 Qwen3-TTS 配置，或导入替换录音。')
    if lang not in ('zh', 'en', 'it'):
        raise ValueError('请检查配音语言。')
    # MLX selects the audio-only speaker encoder only with None, not an empty string.
    transcript = (transcript or '').strip() or None
    env = dict(os.environ, HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1', HF_HUB_DISABLE_TELEMETRY='1')
    env.pop('PYTHONPATH', None)
    data = dict(text=text, lang=lang, reference=str(reference), transcript=transcript, dest=str(dest))
    proc = subprocess.run([os.getenv('DIALOGUE_PATCH_PYTHON', sys.executable), os.environ.get('DIALOGUE_PATCH_WORKER', str(Path(__file__).resolve()))],
                          input=json.dumps(data).encode(), capture_output=True, env=env, timeout=240)
    if proc.returncode or not dest.is_file():
        raise ValueError('本地配音失败。请检查 MLX 环境、模型文件和原声长度，或直接导入录音。')


def _run(data):
    import mlx.core as mx
    from mlx_audio.tts.utils import load_model
    import numpy as np
    import soundfile as sf

    model = load_model(str(Path(os.environ['DIALOGUE_PATCH_QWEN']).resolve()))
    if getattr(model, 'speaker_encoder', None) is None:
        raise ValueError('需要带音色编码器的 Base 模型。')
    mx.random.seed(42)
    parts = []
    for chunk in model.generate(text=data['text'], ref_audio=data['reference'], ref_text=data['transcript'],
                                lang_code={'zh': 'Chinese', 'en': 'English', 'it': 'Italian'}[data['lang']],
                                max_tokens=min(800, max(75, len(data['text']) * 9)), temperature=.7, verbose=False):
        parts.append(np.asarray(chunk.audio).ravel())
        rate = chunk.sample_rate
    sf.write(data['dest'], np.concatenate(parts), rate, subtype='PCM_16')


if __name__ == '__main__':
    _run(json.load(sys.stdin))
