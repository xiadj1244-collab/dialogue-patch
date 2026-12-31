"""Inworld v1 host. Only the chosen region plus a short context enters the worker."""
from pathlib import Path
import os
import subprocess
import sys
import tempfile

import numpy as np
import soundfile as sf

RATE=44100
SIZE=256260128

def available():
    try:
        model=Path(os.environ['DIALOGUE_PATCH_ISOLATION'])
        return (model.is_file() and model.stat().st_size==SIZE
                and Path(os.environ['DIALOGUE_PATCH_ISOLATOR']).is_file()
                and Path(os.environ.get('DIALOGUE_PATCH_PYTHON',sys.executable)).is_file())
    except (KeyError, OSError):
        return False

def separate(inp,lo,hi,progress=None):
    if not available():
        raise ValueError('自动保留背景音未就绪。请检查本地模型和环境变量，或手动选择其他方式。')
    if inp.samplerate!=RATE or not (0<=lo<hi<=inp.frames) or hi-lo>46*RATE:
        raise ValueError('请重新选择台词范围。')
    if progress:progress(.12,'正在分离对白和背景音')
    first,last=max(0,lo-RATE//2),min(inp.frames,hi+RATE//2)
    inp.seek(first)
    original=inp.read(last-first,dtype='float32',always_2d=True)
    if len(original)!=last-first or not np.isfinite(original).all() or np.max(np.abs(original))>16:
        raise ValueError('原片的音轨数据异常。')
    program=os.environ['DIALOGUE_PATCH_ISOLATOR']
    python=os.environ.get('DIALOGUE_PATCH_PYTHON',sys.executable)
    env=dict(os.environ, HF_HUB_OFFLINE='1',HF_HUB_DISABLE_TELEMETRY='1')
    env.pop('PYTHONPATH',None)
    with tempfile.TemporaryDirectory(prefix='dp-voice-') as folder:
        source=Path(folder)/'mix.wav'
        dest=Path(folder)/'voice.wav'
        sf.write(source,original,RATE,subtype='FLOAT')
        try:
            result=subprocess.run([python,'-I','-B','-X','utf8',program,str(source),str(dest)],
                   stdin=subprocess.DEVNULL,capture_output=True,env=env,timeout=900,
                   creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        except subprocess.TimeoutExpired as exc:
            raise ValueError('分离超时。请先试一句较短的对白，未覆盖背景音。') from exc
        if result.returncode or not dest.is_file():
            detail=result.stderr.decode('utf-8',errors='replace').lower()
            if any(s in detail for s in ('memoryerror','out of memory','allocate memory','not enough memory','winerror 1455')):
                raise ValueError('分离时内存不足。请关闭其他程序，选一句短对白再试。')
            raise ValueError('背景音分离未完成（代码 %d）。请检查模型安装或手动改选其他方式。'%result.returncode)
        voice,rate=sf.read(dest,dtype='float32',always_2d=True)
    if rate!=RATE or voice.shape!=original.shape or not np.isfinite(voice).all() or np.max(np.abs(voice))>16:
        raise ValueError('分离后的音频不完整，请重新试听。')
    crop=slice(lo-first,hi-first)
    if progress:progress(.60,'已分离原对白')
    return voice[crop].copy(), original[crop]-voice[crop]
