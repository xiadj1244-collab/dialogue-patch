"""Make an original landscape and a short editable sound check, entirely offline."""
from pathlib import Path
import subprocess

import numpy as np
import soundfile as sf

from . import media

RATE = 44100


def landscape():
    """An evening ferry crossing rendered as layered ridgelines and reflected light."""
    h, w = 540, 960
    y, x = np.mgrid[0:h, 0:w]
    rng = np.random.default_rng(14)
    dist = np.hypot(x - 629, y - 206)
    sky = np.array([[63, 80, 122], [151, 134, 166], [252, 175, 139], [255, 205, 148]])
    rgb = np.stack([np.interp(y, [0, 105, 230, 327], ch) for ch in sky.T], axis=-1)
    rgb += np.exp(-dist[..., None]/145)*[55, 34, 6]
    rgb[dist < 44] = [255, 246, 196]
    for i, (col, base, slope) in enumerate([
            ([186, 116, 132], 260, .10), ([139, 92, 125], 291, .19),
            ([84, 71, 107], 329, .24), ([48, 50, 80], 356, .38)]):
        ridge = np.full(w, float(base)) - np.abs(np.arange(w) - (495+60*i)) * slope
        for step in [110, 41, 13, 6, 2]:
            ridge += np.interp(np.arange(w), np.arange(0,w,step),
                               rng.normal(0, step**.65, len(range(0,w,step))))
        rgb[y > ridge] = col
    shore = 347
    ripple = rng.normal(size=(h, 1)) * np.maximum(0, y-shore)/9 + 3*np.sin(x/15 + y)
    reflected = rgb[np.clip(2*shore - y - ripple, 0, h-1).astype(int), x]
    rgb[shore:] = reflected[shore:]*[.78, .81, .96] + [9, 14, 20]
    rgb[shore:] += (np.exp(-((x-629-ripple*3)**2)/(1000+28*(y-shore).clip(0)))[shore:,...,None]
                    * rng.uniform(.20, 1, (h-shore,1,1))*[114, 71, 36])
    # A little sailing boat.
    u, v = x-342, y-396
    boat = ((v >= 0) & (v < 9) & (abs(u) < 43-v*1.6)) | ((abs(u) <= 1) & (v >= -88) & (v < 3))
    rgb[boat] = [27, 32, 56]
    rgb[(u < -3) & (v < -5) & (-u < (v+87)*.44)] = [245, 191, 151]
    rgb[(u > 3) & (v < -5) & (u < (v+75)*.39)] = [255, 230, 185]
    for cx, cy, scale in [(425,123,14),(467,102,9),(513,133,7),(388,110,6)]:
        d = np.abs(x-cx) / scale
        rgb[(d < 1) & (abs(y-cy+np.sin(2*d)*scale*.29) < (1.5-d))] = [56,45,70]
    return np.clip(rgb+rng.normal(0, 1.8, (h,w,1)),0,255).astype('uint8')


def build(folder: Path):
    """Generate three tone patterns and a replacement for the middle one."""
    audio = np.zeros(8*RATE, dtype='float32')
    samples = []
    t = np.arange(round(.30*RATE))/RATE
    envelope = .35 * np.sin(t*np.pi/.30)**2
    for phrase in [[330,392,494,440],[494,587,494,440,330],[392,494,440,392],[494,659,494,440,330]]:
        samples.append(np.concatenate([envelope*np.sin(2*np.pi*f*t) for f in phrase]))
    for center, samples_i in zip([1.3,4.0,6.7],samples):
        a = round(center*RATE) - len(samples_i)//2
        audio[a:a+len(samples_i)] = samples_i
    sf.write(folder/'track.wav', audio, RATE)
    sf.write(folder/'example.wav', samples[-1], RATE)
    # Keep the input easy to decode even with a minimal CPU.
    cmd = [media.ffmpeg(), '-nostdin', '-loglevel','error', '-f','rawvideo', '-pixel_format','rgb24',
           '-video_size','960x540','-framerate','1','-i','pipe:0', '-i',str(folder/'track.wav'),
           '-vf','fps=24,format=yuv420p', '-c:v','libx264', '-preset','veryfast', '-crf','18',
           '-c:a','aac', '-b:a','192k', '-movflags','+faststart', str(folder/'demo.mp4')]
    picture = landscape().tobytes()
    subprocess.run(cmd,input=picture*8,check=True,timeout=45,capture_output=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
