"""Windows single-take worker for local Qwen 12 Hz Base models."""
import json
import math
import os
from pathlib import Path
import sys

LANGS = {'zh': 'Chinese', 'en': 'English', 'it': 'Italian'}
FILES = ('config.json', 'generation_config.json', 'merges.txt', 'model.safetensors',
         'tokenizer_config.json', 'preprocessor_config.json', 'vocab.json',
         'speech_tokenizer/config.json', 'speech_tokenizer/model.safetensors',
         'speech_tokenizer/preprocessor_config.json')


def model_root(path):
    root = Path(path).resolve(strict=True)
    for name in FILES:
        item = root / name
        if not item.is_file() or not item.stat().st_size:
            raise ValueError('模型文件缺失或为空 ' + name)
        if name.endswith('safetensors') and item.stat().st_size < 1024 * 1024:
            raise ValueError('权重不完整 ' + name)
    cfg = json.loads((root / 'config.json').read_text(encoding='utf-8'))
    if (cfg.get('tts_model_type') != 'base' or cfg.get('model_type') != 'qwen3_tts'
            or cfg.get('tokenizer_type') != 'qwen3_tts_tokenizer_12hz'
            or cfg.get('tts_model_size') not in ('0b6', '1b7')
            or cfg.get('quantization') or cfg.get('quantization_config')):
        raise ValueError('需要 PyTorch 原版 Qwen3-TTS 12Hz Base 0.6B 或 1.7B。')
    return root


def runtime(torch, device):
    if device == 'cpu':
        return dict(device_map='cpu', dtype=torch.float32)
    if device != 'cuda' or not torch.cuda.is_available():
        raise ValueError('当前环境未检出可用的 CUDA，请使用 CPU 模式。')
    dtype = torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16
    return dict(device_map='cuda:0', dtype=dtype)


def read_reference(filename):
    import numpy as np
    import soundfile as sf
    from scipy.signal import resample_poly
    path = Path(filename).resolve(strict=True)
    with sf.SoundFile(str(path)) as stream:
        sr = stream.samplerate
        if sr <= 0 or not 0 < len(stream) <= 60 * sr:
            raise ValueError('音色参考长度异常。')
        samples = stream.read(dtype='float32', always_2d=True).mean(axis=1)
    if sr != 24000:
        factor = math.gcd(sr, 24000)
        samples = resample_poly(samples, 24000 // factor, sr // factor)
    if not np.isfinite(samples).all() or np.max(np.abs(samples)) < 1e-6:
        raise ValueError('音色参考为空或异常。')
    # A numeric tuple forces local input. The upstream string parser can also accept URLs.
    return (np.ascontiguousarray(samples, dtype=np.float32), 24000)


def generate(model, data, reference=None):
    transcript = (data.get('transcript') or '').strip() or None
    return model.generate_voice_clone(
        text=data['text'], language=LANGS[data['lang']],
        ref_audio=reference if reference is not None else read_reference(data['reference']),
        ref_text=transcript, x_vector_only_mode=transcript is None,
        max_new_tokens=min(650, max(80, len(data['text']) * 9)), temperature=0.7,
    )


def main(data):
    os.environ.update(HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1', HF_HUB_DISABLE_TELEMETRY='1',
                      HF_HUB_DISABLE_PROGRESS_BARS='1', TOKENIZERS_PARALLELISM='false',
                      DO_NOT_TRACK='1', PYTHONNOUSERSITE='1')
    import torch
    import numpy as np
    import soundfile as sf
    from qwen_tts import Qwen3TTSModel
    settings = runtime(torch, os.environ.get('DP_DEVICE', 'cpu'))
    if not callable(getattr(Qwen3TTSModel, 'generate_voice_clone', None)):
        raise RuntimeError('Qwen3-TTS 接口不可用。')
    if data is None:
        print('Qwen3-TTS import OK', settings['device_map'], torch.__version__)
        return
    if settings['device_map'] == 'cpu':
        torch.set_num_threads(max(1, min(8, (os.cpu_count() or 2) // 2)))
    root = model_root(os.environ['DIALOGUE_PATCH_QWEN'])
    reference = read_reference(data['reference'])
    model = Qwen3TTSModel.from_pretrained(str(root), **settings, local_files_only=True,
                                         use_safetensors=True, attn_implementation='sdpa')
    torch.manual_seed(42)
    with torch.inference_mode():
        waves, rate = generate(model, data, reference)
    if len(waves) != 1 or not 0 < np.size(waves[0]) <= 45 * rate or not np.isfinite(waves[0]).all():
        raise ValueError('合成结果无效或超过 45 秒。')
    sf.write(data['dest'], np.asarray(waves[0]).ravel(), rate, subtype='PCM_16')


if __name__ == '__main__':
    main(None if sys.argv[1:] == ['--check'] else json.load(sys.stdin.buffer))
