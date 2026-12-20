# 拍摄、转写与入库

复制原片至 [本项目媒体目录](reference.md)。主录音支持 MP4、MOV、MKV、WebM 和 M4V，第一音轨应有讲话声。同一目录下各视频须有不同的文件主名。无声镜头、图片、配乐放在 `b/`。用户明确拒绝的废片不用于成片。素材卡保持原样。

OBS 上屏桌面、下屏相机叠录，可用 1920×2160 这类 8:9 输入。`camera` 开头的叠录文件仅取下半屏。常规单画面自动用全帧。可选 [OBS 复制助手](../shoot/README.md) 仅在用户需要时运行。

## 选一个输入方式

**用已有台词文件**。按 `<id>` 和真实文件名替换命令参数。每条录像选择对应的导入命令。存在同名 `.words.json` 时不会覆盖，确需替换才加 `--force`。

```sh
python -X utf8 tools/words.py media/<id> --import-tokens take.mp4 media/<id>/take.tokens.json
python -X utf8 tools/words.py media/<id> --import-srt take.mp4 media/<id>/take.srt
python -X utf8 tools/ingest.py <id>
```

[JSON 示例](../examples/tokens.json) 仅示范结构，实际时间戳须与录音对应。数组内每个对象的 `c` 是字或词，`s`、`e` 是从零开始的起止秒，`p` 可选，表示后置标点。导入 SRT 按整条字幕切，不能对句内文字做精确裁切。

**本机中文转写**。按 [设备适配](setup.md) 配置后运行 `python -X utf8 tools/ingest.py <id> --asr`。只处理还没有转写的主录像。更换了同名片源时，请先备份已有手工修改，按需用 `words.py <目录> --only <文件名> --force` 更新。

## 入库结果

`ingest.py` 会生成静帧概览、显著动作和声音候选、语音索引、素材索引以及 `projects/<id>/transcripts.md`。已经转写的项目也运行一次。只新增补充素材时用 `python tools/library.py scan`。资源不足可先加 `--skip-previews --no-visual`，精修前再补预览。

用 `transcripts.md` 写 [文稿](edit.md)，用 `*.words.json` 对齐切点。`*.moments.txt`、`_work/sheets/` 和 `feeds.md` 用于看动作和排查黑屏。`transcripts.md` 会重新生成，人工修改单独保存在剪辑单或本地笔记。
