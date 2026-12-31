# 离线定位中文台词

想在长片中找出某个词的几次读法时，可以安装这个可选组件。只换一句且已知道位置时，直接手选音频范围即可。

## 安装与启用

1. 在对应平台的源码目录，用运行本软件的 Python 环境安装识别依赖。

   ```sh
   python -m pip install '.[asr]'
   ```

2. 从 [Paraformer 中文模型文件页](https://huggingface.co/csukuangfj/sherpa-onnx-paraformer-zh-2023-09-14/tree/main) 下载 `model.int8.onnx` 和 `tokens.txt`，将两者放在同一目录下。请使用原始文件，保留词表的行尾格式。无需复制仓库里的其他文件。使用模型前请阅读其许可条件。
3. 在即将启动软件的终端设置 `DIALOGUE_PATCH_ASR` 指向该目录。下面的示例假设你把两个文件放在用户目录下的 `models/paraformer-zh` 内。

   macOS / Linux

   ```sh
   export DIALOGUE_PATCH_ASR="$HOME/models/paraformer-zh"
   ```

   Windows PowerShell

   ```powershell
   $env:DIALOGUE_PATCH_ASR = "$HOME\models\paraformer-zh"
   ```

4. 在同一终端重新启动软件。也可先运行下面的检查命令。打印 `True` 表示找到了依赖和两个文件。首次识别时还会校验文件内容。程序不会自动下载模型或发送音频。

   ```sh
   python -c "from dialogue_patch.recognition import available; print(available())"
   ```

若提示校验失败，请核对下载来源、版本与文件完整性。此版本固定使用以下 SHA-256 摘要。

| 文件 | SHA-256 |
| --- | --- |
| `model.int8.onnx` | `f36a0433bcf096bd6d6f11b80a3ac8bed110bdca632fe0d731df8d1a84475945` |
| `tokens.txt` | `59aba8873a2ed1e122c25fee421e25f283b63290efbde85c1f01a853d83cb6e6` |

## 试一次定位

例如，片中目的地是“西宁”，有一次念成了“西京”。把“西宁”填为正确词，把“西京”列为疑似错读词。识别为“西京”或与其同音的词会标记为待复核。识别为“溪凝”时，程序仅建议用“西宁”书写，保留原声供试听。

每次可查一个正确词，附带最多 32 种疑似错读。每项限 1 至 16 个汉字。留空两个字段只做中文分句。匹配按单字拼音、忽略声调，多音字、重叠说话、跨段发音都可能造成漏判或误判。程序不会根据标记自行换声。先回听，再调整边界，特别是词首辅音和词尾余音。

## Python 接口

```python
from pathlib import Path
from dialogue_patch.recognition import scan

for row in scan(Path("input.wav"), target="西宁", aliases=["西京"]):
    if row["flag"]:
        print(row["name_start"], row["name_end"], row["text"], row["suggest"])
```

`start`、`end` 是句段时间，`words` 是逐字或逐词估计。匹配项还会给出 `name_text`、`name_start`、`name_end`。单位均为秒，以传入 WAV 的开头为 0。对原音轨延后开始的视频，换算到视频时间时要加上音轨相对画面的起始偏移。仅返回含汉字的句段。
