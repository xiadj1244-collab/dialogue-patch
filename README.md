# 对白补丁 · Dialogue Patch

在本机修正视频或音频中的一句台词。选中说错的片段，导入替换录音，或配置本地语音模型后用原声改词，试听并调整，再导出。视频画面直接复制，音轨重新编码，也可以单独导出 WAV。

[![对白补丁演示 · 更换音色、修正读音、原声改词](docs/demo-cover.jpg)](https://raw.githubusercontent.com/xiadj1244-collab/dialogue-patch/main/docs/dialogue-patch-demo.mp4)

[▶ 观看完整演示（54 秒）](https://raw.githubusercontent.com/xiadj1244-collab/dialogue-patch/main/docs/dialogue-patch-demo.mp4) · 每项功能都能听到修改前后的对白对比。

Local dialogue replacement for macOS and Windows. Select a line, replace it with a recording or optional local speech synthesis, preview the result and export without re-encoding the picture.

## 从源码启动

先安装 Python 3.12、FFmpeg 和 FFprobe，确认终端能运行 `ffmpeg -version` 和 `ffprobe -version`。下载并解压仓库，在根目录打开终端。两套程序使用相同的 Python 包名，请分别使用独立环境。

### macOS · Apple 芯片 · 0.1.3

```sh
cd macos
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install .
python -m dialogue_patch
```

### Windows x64 · 0.1.3 W2

在 PowerShell 中运行以下命令。

```powershell
cd windows
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install .
.\.venv\Scripts\python.exe -m dialogue_patch
```

浏览器会打开本机编辑器。若浏览器没有自动打开，请复制终端显示的本机地址。保持终端开启，完成导出后按 Ctrl+C 结束服务。

## 第一次使用

1. 拖入一段带声音的 MP4 或 WAV，选中要换的台词。也可通过帮助菜单试用示例。
2. 导入长度接近选区的替换录音，先听接缝，再导出到新文件。
3. 需要中文错读定位、合成或保留背景音时，再按平台配置可选组件。

| 功能 | macOS | Windows |
| --- | --- | --- |
| 手动选区、导入录音、试听及导出 | 内置 | 内置 |
| 中文识别 | [配置识别](docs/asr.md) | [配置识别](docs/asr.md) |
| 本地配音 | [Qwen3-TTS MLX](docs/optional.md) | [Qwen3-TTS](windows/README.md) |
| 分离背景音 | [Demucs](docs/optional.md) | [Inworld Voice Isolator](windows/README.md) |

仅处理第一条视频流和第一条单声道或立体声轨道。独立字幕、额外音轨与章节不会随视频导出。软件不修改口型。请先用副本验证音画同步，保留原始工程。

## 源码范围与许可

本仓库发布两版编辑器与本地推理代码。通过 Python 启动，不含内测安装器、第三方运行时、模型权重、录音或个人工程。首次安装依赖、获取模型需要联网。各平台的补充说明见 [macOS](macos/README.md) 和 [Windows](windows/README.md)。

自有代码采用 [MIT](LICENSE)。外部程序、依赖和模型各自遵循其许可。请只使用获得授权的素材与声音。反馈问题时请附系统版本、复现步骤和脱敏后的报错，不要上传私人音视频。
