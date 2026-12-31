# 配音和背景的可选组件

录音替换可以独立使用。仅为需要的功能安装依赖，模型放在源码目录之外。以下命令在对应平台的源码目录、已激活主环境的终端中运行。环境变量在启动前设置，变更后重启。中文错读定位另见 [离线识别](asr.md)。

## 在 Apple 芯片 Mac 上沿用授权音色

1. 准备完整的本地 [Qwen3-TTS Base MLX 模型目录](https://huggingface.co/mlx-community/Qwen3-TTS-12Hz-1.7B-Base-8bit)，包括分词器和语音编码器文件。这里使用 Base 版。先核对模型及声音的使用许可。
2. 用单独的 Python 环境运行 MLX，避免与识别和分离依赖混用。本机测试组合为 Python 3.12 和 mlx-audio 0.6.1。下面假设模型放在用户目录的 models/qwen-base 下。

```sh
python3.12 -m venv "$HOME/.venvs/dialogue-mlx"
"$HOME/.venvs/dialogue-mlx/bin/python" -m pip install "mlx-audio==0.6.1" soundfile
export DIALOGUE_PATCH_PYTHON="$HOME/.venvs/dialogue-mlx/bin/python"
export DIALOGUE_PATCH_QWEN="$HOME/models/qwen-base"
dialogue-patch
```

3. 选择一段单人对白。在「原声改词」里填入正确台词，确保已获声音使用授权后点「确认授权并试听」。在「更多设置」里可选普通话、英语或意大利语，也可以手动校正原台词。若参考音色不稳，可以改选整句。
4. 若原片有人声以外的内容，优先用同步背景轨或下方的分离模式。请分别检查说话人、字音和停顿，合成结果可能和原声有差异。

## 从混音中估计背景

在 Python 3.11 或更高版本的主环境运行以下命令。请为 torch 和 torchaudio 使用相匹配的版本。测试使用 2.8.0 组合。处理仅使用 CPU。

```sh
python -m pip install '.[separation]' 'torch==2.8.0' 'torchaudio==2.8.0'
```

从 [Demucs 模型来源](https://github.com/facebookresearch/demucs) 核对用途和许可后，单独取得 [HTDemucs 六轨模型](https://dl.fbaipublicfiles.com/demucs/hybrid_transformer/5c90dfd2-34c22ccb.th)，保存至本机。示例路径如下。

```sh
export DIALOGUE_PATCH_MODEL="$HOME/models/5c90dfd2-34c22ccb.th"
dialogue-patch
```

仅接受 SHA-256 为 `34c22ccb381c6f9fdbf324f04e1e2fe21aaaf293f5ded163a162697ff9a02ddd` 的文件。启动后选择“分离原人声，保留背景”。若出现串音或环境声断裂，优先改用与原片同步的独立背景轨。多个人同时说话时，分离器无法只删除指定的说话人。
