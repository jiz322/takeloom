# TakeLoom · 织镜

**用改稿的方式剪口播视频。** 你选台词和节奏，AI 把原话写进剪辑单，Python 和 FFmpeg 负责找回对应画面、处理停顿、生成字幕和成片。适合教程、产品演示、开发日志，也能处理上半屏录桌面、下半屏录相机的 OBS 素材。

[English](README.en.md) · [让 AI 适配电脑](stages/setup.md) · [视频流程](WORKFLOW.md) · [剪辑示例](examples/main.json) · [参与改进](CONTRIBUTING.md)

例如，一条录音里有两句话，第二句中间多了一个“嗯”。

| 原始台词 | 写入剪辑单 | 成片 |
| --- | --- | --- |
| 先看结果 | `A: 先看结果 /` | 先看结果 |
| 再看嗯过程 | `A: 再看\|过程 /` | 再看过程 |

`A` 是源片别名，竖线拼接两段原声，斜线在句尾留停顿。你会先看到编号文稿和预计时长，确认后再配画面。第二次只审成片、封面和发布文案。仓库没有自动发帖功能。

## 第一次用，直接把这段话交给 AI

在 Codex、Claude Code 或其他能读写文件和运行终端的助手中打开仓库根目录。没有自动读项目规则的工具也能从这里开始。

> 先读 AGENTS.md、WORKFLOW.md 和 stages/setup.md。按我的系统、CPU、显卡、字体和存储位置适配 TakeLoom。先检查现有环境，再创建独立虚拟环境并运行 doctor。把本机差异写入 config.local.json，先用合成示例跑通剪辑、横竖屏合成和导出。告诉我实际用的编码器、输出目录、可选模型还缺什么。不要读我的其他视频、下载大模型、上传文件或改全局设置。完成后等我说“新建项目”。

## 手动跑通示例

需要 **Python 3.11+**，以及带 `subtitles` 滤镜和 H.264 编码器的 FFmpeg 与 ffprobe。建议使用 3.11。中文用户请安装含中文字形的字体。示例只用测试图、提示音和[预设时间戳](examples/tokens.json)，不需要 API 密钥、独显、语音模型或真实录像。

在仓库根目录创建虚拟环境，Windows PowerShell 用下面两行。

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

macOS、Linux 用下面两行。

```sh
python3 -m venv .venv
source .venv/bin/activate
```

激活后运行以下命令。Windows 无法激活时，用 `.venv\Scripts\python.exe` 替代 `python` 即可。

```sh
python -m pip install -r requirements.txt
python -X utf8 tools/doctor.py --init
python -X utf8 tools/demo.py --quick
```

最后一行 `Demo passed` 指向本次输出的 `.demo/run-…/media/demo/_work/release/main/`。打开 `main_v_final.mp4` 或 `main_h_final.mp4` 看效果。运行 `python -X utf8 tools/demo.py --cpu --quick` 可单独验证软件编码。示例测试时间轴与渲染，提示音与字幕并非真实语音识别结果。

## 开始第一条真实视频

1. 对助手说 **新建项目**。它运行 `python tools/new_project.py`，返回项目名和目录。把主录音视频复制到 `media/<项目名>/`，补充画面放到里面的 `b/`。路径可以改到外置盘。
2. 说 **剪辑 <项目名>**。有逐字时间戳或 SRT 的人可以直接[导入](stages/shoot-ingest.md)。中文自动转写需另装 [ASR 依赖](requirements-asr.txt)，首次运行可能下载模型。AI 整理出一篇仅引用原话的带编号文稿。
3. 说 **删掉第 2 段**、**把第 4 段提到开头**，或 **文稿通过**。通过后 AI 锁定台词，搭配已授权的补充镜头、标注和音乐，完成字幕与解码检查。
4. 审阅 `projects/<项目名>/release.md` 和本地交付包。需要复盘时，可用 [本地统计工具](stages/stats.md) 导入自己保存的指标。

## 在自己的电脑上改

| 想调整的部分 | 入口 |
| --- | --- |
| 盘符、字体、帧率、分辨率、并发、显卡、模型 | [配置样例](config.example.json) 与 [适配指南](stages/setup.md) |
| 项目命名、录制设备、可选 OBS 助手 | [采集与转写](stages/shoot-ingest.md) |
| 叙事风格、保留哪些话、审核方式 | [文稿剪辑](stages/edit.md) 与 [本地偏好模板](examples/LOCAL.md) |
| 旧录音、字幕、画面标签、音乐素材库 | [路径和检索](stages/reference.md) |
| 分屏、回放、补充镜头、混音、封面 | [精修与导出](stages/finish.md) |
| 发布文案、手动发布、复盘 | [发布审核](stages/release.md) |

仓库自带的脚本在本机处理媒体。你选择的 AI 助手可能将它读取的文字、图像或声音发给服务商，请按素材的保密要求配置助手。默认 `media/`、`projects/`、`.demo/`、`config.local.json`、`LOCAL.md` 不进入 Git。切换自定义目录后请核对 [隐私检查](CONTRIBUTING.md)。

代码和随库示例采用 [MIT 许可证](LICENSE)。请自行准备可使用的模型、字体、音乐和拍摄素材。
