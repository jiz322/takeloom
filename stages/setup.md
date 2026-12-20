# 给新电脑做适配

目标是完成一条小型真实渲染测试，并记录本机差异。先看已有配置和可用程序。不要扫描用户磁盘找素材、修改全局 PATH、重装驱动或把诊断报告提交到仓库。

## 1. 找到能用的环境

在仓库根目录运行 `python -X utf8 tools/doctor.py --json`。即使还没装 NumPy 或 Pillow，也可以先看缺失项。找不到 `python` 时尝试 Windows 的 `py -3.11` 或 macOS、Linux 的 `python3`。核对系统、Python 路径和版本、CPU 线程、可用内存与目标盘空间。结合用户要处理的素材时长和分辨率判断负载。

按 [README](../README.md) 建立独立环境，安装 `requirements.txt`，运行 `python -X utf8 tools/doctor.py --init`。这个命令只在本地配置缺失时创建它。`config.local.json` 可以仅填写与 [默认值](../config.example.json) 不同的键。`TAKELOOM_CONFIG` 可指定另一份完整或局部配置。配置、字体和工具路径均以仓库为基准，JSON 路径可用正斜线。不要执行来历不明的配置中指向的程序。

## 2. 依检测结果调整

| 条件 | 设置和验收 |
| --- | --- |
| FFmpeg 缺失、没有字幕或不能编码 | 准备带 libass、AAC、libx264 的 FFmpeg 及 ffprobe。Windows 可在 PowerShell 用 `Get-Command ffmpeg,ffprobe -All` 查找，macOS 或 Linux 可用 `which -a ffmpeg ffprobe`。有多个版本时填写 `ffmpeg` 和 `ffprobe` 的绝对路径，再跑 doctor。 |
| NVIDIA 或 Apple 硬件 | `encoder: auto` 会在本机做两帧试编码。非 macOS 尝试 `h264_nvenc`，macOS 尝试 `h264_videotoolbox`，不可用时尝试 `libx264`。固定指定某个编码器时会明确报告失败。检测通过仍要跑实际分辨率的示例。 |
| 普通电脑、集显、显存紧张 | 先用 `libx264`、`workers: 1`、`short_edge: 540` 或 `720`、`fps: 24` 或 `30`、`asr_device: cpu`，关闭视觉索引。长录音剪辑会把音轨读入内存。按自然停顿分批，保留原件。 |
| 需要高帧率或更清晰输出 | 按源片选择 `fps`（24、25、30、50、60），`short_edge`（360、540、720、1080、1440、2160）。原工作流的高清设置是 1080、60。先试一个工作线程，有余量再加到 2 或 4。修改后从剪辑单重新渲染。 |
| 中文变方框 | 安装系统可识别的中文字体，如 Noto Sans CJK。`font_file` 用于度量和获取字幕字体名，`bold_font_file` 用于文字卡，`emoji_font_file` 可选。FFmpeg 需能按字体名找到已安装字体。抽帧确认字幕与字卡。 |
| 素材放外置盘 | 设 `archive` 到已存在的专用素材目录。`projects` 放剪辑单和笔记。两者必须分开。默认 `media/` 和 `projects/` 会自动创建。不要把用户主目录或磁盘根目录当素材库，索引会遍历整个素材目录。 |
| 普通 8:9 录屏被误判为上下双画面 | 将 `stacked_obs` 设为 `false` 后重新生成预览和剪辑。 |

下面的最小覆盖只使用 CPU，保留其余默认值。

```json
{
  "encoder": "libx264",
  "workers": 1,
  "short_edge": 720,
  "fps": 30,
  "asr_device": "cpu",
  "visual_index": false
}
```

## 3. 按需扩展

- **中文语音**。在选定环境安装匹配 CPU 或 CUDA 的 torch、torchaudio，再运行 `python -m pip install -r requirements-asr.txt`。有依赖冲突时用单独的 `.venv-asr`，在 `asr_python` 写入该环境的解释器路径，例如 Windows 的 `.venv-asr/Scripts/python.exe` 或 Unix 的 `.venv-asr/bin/python`。`ingest.py --asr` 和 `autofix.py` 会使用它。单独运行 `words.py`、`verify.py` 或 `compare_final.py` 时，用该解释器启动。`asr_device` 的 `auto` 按 PyTorch 能否使用 CUDA 选择，和视频编码器独立。可填 `cpu` 或 `cuda:0`。把领域专有词用空格隔开放进 `hotwords`。
- **模型下载与离线使用**。首次启用 FunASR 前说明可能的模型下载。已有本地权重可把 `asr_model`、`vad_model` 和 `punctuation_model` 分别改成对应的 Paraformer、FSMN-VAD、CT-punc 绝对目录。换用其他识别引擎可直接[导入时间戳](shoot-ingest.md)。无需安装 FunASR。
- **视觉检索**。安装 Git、匹配的 torch 和 torchvision，再用 `python -m pip install -r requirements-visual.txt`。使用 OpenAI CLIP 和可信来源的本地 ViT-L/14 权重文件，设 `clip_weights`。HEIC 素材可另配 `heif-convert`。先对独立测试素材库运行 `python tools/library.py --root <测试目录>/_library scan --visual`，再考虑将 `visual_index` 设为 `true`。画面标签词表在 [source_visual.py](../tools/source_visual.py) 的 `LABELS`，按创作方向调整。视觉模型与转写共用设备偏好，实际可用 CUDA 取决于各自环境。

## 4. 验收

运行 `python -X utf8 tools/demo.py --quick` 做低分辨率测试，再运行 `python -X utf8 tools/demo.py` 验证当前设置。每次生成独立的忽略目录，示例不会读取实际素材库或加载模型。确认终端显示 `Demo passed`，抽查两种朝向的字幕、字卡和封面。`doctor` 的可选模块列表只表示能发现安装包。验证模型需要另用已授权的小样本实跑。

把结果告诉用户，包括实际可用编码器、配置变化、缺失的可选能力、媒体路径与验收范围。个人偏好可从 [LOCAL.md 模板](../examples/LOCAL.md) 复制到仓库根目录。
