"""Invoke the separately installed Windows voice worker."""
import os
from pathlib import Path
import subprocess
import sys
import json


def has_qwen():
    model = os.getenv('DIALOGUE_PATCH_QWEN')
    worker = os.getenv('DIALOGUE_PATCH_WORKER')
    return bool(model and worker and Path(worker).is_file()
                and (Path(model) / 'config.json').is_file()
                and Path(os.getenv('DIALOGUE_PATCH_PYTHON', sys.executable)).is_file())


def qwen(text, lang, reference, transcript, dest):
    if not has_qwen():
        raise ValueError('本机原声引擎未就绪，请检查本地模型和环境变量，或导入替换录音。')
    if lang not in ('zh', 'en', 'it'):
        raise ValueError('请检查配音语言。')
    transcript = (transcript or '').strip() or None
    env = dict(os.environ, HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1', HF_HUB_DISABLE_TELEMETRY='1',
               PYTHONUTF8='1', PYTHONIOENCODING='utf-8')
    env.pop('PYTHONPATH', None)
    data = dict(text=text, lang=lang, reference=str(reference), transcript=transcript, dest=str(dest))
    try:
        proc = subprocess.run([os.getenv('DIALOGUE_PATCH_PYTHON', sys.executable), os.environ['DIALOGUE_PATCH_WORKER']],
                              input=json.dumps(data).encode(), capture_output=True, env=env, timeout=1800,
                              creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except subprocess.TimeoutExpired as exc:
        raise ValueError('合成已超过 30 分钟。请缩短台词或导入替换录音。') from exc
    if proc.returncode or not dest.is_file():
        detail = proc.stderr.decode('utf8', errors='replace').lower() if isinstance(proc.stderr, bytes) else ''
        if any(word in detail for word in ('out of memory', 'memoryerror', 'not enough memory', 'allocate memory', 'winerror 1455')):
            raise ValueError('内存或显存不足，请关闭其他程序后用更短的一句重试。')
        if 'cuda' in detail:
            raise ValueError('请检查显卡驱动或尝试 CPU 模式。也可导入录音替换。')
        raise ValueError('本地配音失败（代码 %d）。请检查安装状态，选一句清晰的单人对白重试。' % proc.returncode)
