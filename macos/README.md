# Dialogue Patch · macOS

在此目录运行 `python -m pip install .`，随后运行 `python -m dialogue_patch`。需要 FFmpeg 和 FFprobe。可选组件见 [本地语音及背景分离](../docs/optional.md) 和 [中文识别](../docs/asr.md)。

在此目录执行 `python -m unittest discover -s tests` 运行测试。服务测试需要本机回环网络权限。
