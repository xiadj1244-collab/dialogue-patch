# Dialogue Patch · Windows W2

基础编辑器可直接运行，无需模型。请先按[主说明](../README.md)创建 Python 3.12 x64 环境并安装本项目。下列命令都在 windows 目录的同一个 PowerShell 窗口中执行。

## 可选语音功能

在单独环境里安装推理依赖。先安装 Microsoft Visual C++ 运行库和 SoX，将 sox.exe 所在目录加入 PATH。依赖清单沿用 W2，默认使用 CPU。

```powershell
py -3.12 -m venv .venv-voice
$env:DIALOGUE_PATCH_PYTHON = (Resolve-Path .\.venv-voice\Scripts\python.exe).Path
& $env:DIALOGUE_PATCH_PYTHON -m pip install -r requirements.in
```

### 原声改词

准备完整的 [Qwen3-TTS 12Hz Base 0.6B](https://huggingface.co/Qwen/Qwen3-TTS-12Hz-0.6B-Base) 或 1.7B PyTorch 原版目录，保留 speech_tokenizer 子目录。将示例路径替换为实际位置。

```powershell
$env:DIALOGUE_PATCH_QWEN = "D:\Models\Qwen3-TTS-12Hz-0.6B-Base"
$env:DIALOGUE_PATCH_WORKER = (Resolve-Path .\worker.py).Path
& $env:DIALOGUE_PATCH_PYTHON .\worker.py --check
```

### 自动保留背景音

从 [Inworld Voice Isolator](https://huggingface.co/inworld/voice-isolator) 获取 denoiser.safetensors。W2 仅加载与 isolate_worker.py 中大小及 SHA-256 一致的权重。

```powershell
& $env:DIALOGUE_PATCH_PYTHON -m pip install inworld-voice-isolation==1.0.0
$env:DIALOGUE_PATCH_ISOLATION = "D:\Models\voice-isolator\denoiser.safetensors"
$env:DIALOGUE_PATCH_ISOLATOR = (Resolve-Path .\isolate_worker.py).Path
```

设置完成后在同一窗口运行 `.\.venv\Scripts\python.exe -m dialogue_patch`。环境变量仅在当前会话生效。中文定位另见[识别配置](../docs/asr.md)。
