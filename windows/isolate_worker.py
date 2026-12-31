"""Bounded offline CPU worker. Process exits before the voice synthesis worker starts."""
from pathlib import Path
import hashlib
import os
import sys

SIZE=256260128
DIGEST='647335a6aeb4dc706b895532c209d51e0e84a4849d17b339f00d4392a050ae53'

def checked_weights():
    path=Path(os.environ['DIALOGUE_PATCH_ISOLATION'])
    if path.suffix!='.safetensors' or not path.is_file() or path.stat().st_size!=SIZE:
        raise ValueError('Missing Voice Isolator model')
    with path.open('rb') as f:
        if hashlib.file_digest(f,'sha256').hexdigest()!=DIGEST:
            raise ValueError('Incorrect Voice Isolator checksum')
    return str(path.resolve())

def estimate(x, run):
    """Prefer a single common stem for centred vocals to preserve the stereo side."""
    import numpy as np
    if x.shape[1]==1:
        return run(x[:,0])[:,None]
    mid=x.mean(axis=1)
    side=(x[:,0]-x[:,1])*.5
    # A loud stereo side may itself contain non-central dialogue. Process the
    # channels sequentially in that case, including inverted or one-sided clips.
    if np.mean(side**2) <= .25*np.mean(mid**2):
        stem=run(mid)
        power=float(stem@stem)
        if power>1e-8:
            offset=float(stem@side)/power
            if abs(offset)<=.05:
                return np.column_stack((stem,stem))
            if abs(offset)<.35:
                return np.column_stack((stem*(1+offset),stem*(1-offset)))
    return np.column_stack([run(ch) if np.any(ch) else np.zeros_like(ch) for ch in x.T])

def main():
    os.environ.update(HF_HUB_OFFLINE='1', HF_HUB_DISABLE_TELEMETRY='1', DO_NOT_TRACK='1')
    weights=checked_weights()
    import torch
    import numpy as np
    import soundfile as sf
    from inworld.voice_isolation import VoiceIsolator, scan
    torch.set_num_threads(max(1,min(4,(os.cpu_count() or 2)//2)))
    torch.set_num_interop_threads(1)
    # Reduce temporary tensors in the plain CPU scan. Do not load CUDA or modify weights.
    scan.BLOCK=8
    model=VoiceIsolator(weights, device='cpu', precision='fp32', mode='offline')
    if sys.argv[1:]==['--check']:
        print('Voice isolation model loaded on CPU')
        return
    data,rate=sf.read(sys.argv[1],dtype='float32',always_2d=True)
    if rate!=44100 or data.shape[1] not in (1,2) or not 0<len(data)<=51*rate or not np.isfinite(data).all():
        raise ValueError('Invalid source window')
    def run(ch):
        # Short selections at file boundaries still need enough STFT context.
        n=len(ch)
        array=np.ascontiguousarray(ch,dtype=np.float32)
        if n<rate//2:
            array=np.pad(array,(0,rate//2-n))
        with torch.inference_mode():
            result=model.isolate(array,rate,chunk_seconds=2.5,overlap_seconds=.65)
        return np.asarray(result,dtype=np.float32)[:n]
    voice=estimate(data,run)
    if voice.shape!=data.shape or not np.isfinite(voice).all() or np.max(np.abs(voice))>16:
        raise ValueError('Invalid separation output')
    sf.write(sys.argv[2],voice,rate,subtype='FLOAT',format='WAV')

if __name__=='__main__':
    main()
