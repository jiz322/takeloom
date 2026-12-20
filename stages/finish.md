# 文稿通过后的精修与交付

保留确认版本的台词、顺序和片段编号。先将 `main.json` 备份到项目笔记的 `approved/`，在 `edits/` 工作副本上处理构图、画面与切点。修改台词须回到文稿审核。

1. **看画面**。检查 `_work/sheets/` 与 `*.moments.txt`。从 [素材库](reference.md) 找能说明台词的细节。旧素材和模拟画面按语境明确标注。可运行 `python tools/contact_sheets.py <源文件> --at 2.5` 提取单帧。核对画面中的姓名、通知、屏幕、地址等是否适合公开。
2. **做底片**。在剪辑单用 `aspect` 选择 `h`、`v` 或 `hv`。普通视频用 `full`。叠录可加 `! h=screen v=split cam.cx=0.45`。用 `--burn` 同时生成无字幕底片、SRT 和字幕预览。检查 `*_frags.json` 里的真实编号及 `*_pauses.md` 中的长停顿。
3. **叠加与混音**。编写 `finish.json`。最简写法为 `{"overlays":[]}`，会在底片上烧入现有字幕。[示例](../examples/finish.json) 使用文字卡。图片、视频、文字和旁白用 `f0` 到 `f1`（含首尾）跟随片段。`x`、`y` 是中心点，`w` 为相对宽度。每种输出方向分别指定。视频可设 `speed: 0.5` 慢放，`hard_cuts: true` 直接切换。字幕放最上层。只使用来源明确、获准使用的音乐，默认比人声低 16 dB。没有合适配乐就省略 `music`。
4. **检查与导出**。检查人声完整性、音量、转场、主体裁切、字幕和封面。用 `cutsheet.py` 查看底片镜头，用 `contact_sheets.py <最终文件> --at <秒>` 抽查叠加效果。无法试听时说明。`export.py` 检查音视频流、时长、尺寸、帧率和完整解码，打包 MP4、存在的字幕与无字封面。`--frame` 传入成片上的封面秒数，默认取 40% 位置。重新打包自动加序号，保留上次交付。逐一核对封面裁切。

```sh
python -X utf8 tools/typeset.py projects/<id>/edits/main.json --burn
python -X utf8 tools/finish.py projects/<id>/edits/main.json --spec projects/<id>/edits/finish.json
python -X utf8 tools/export.py projects/<id>/edits/main.json
```

下面是竖屏项目从第 2 段到第 3 段展示操作细节的例子。替换素材和编号后使用。画面仅覆盖视频，人声继续播放。音乐文件较短时交叉淡化循环。

```json
{
  "hard_cuts": true,
  "music": {"file": "b/music.wav", "offset_db": -16},
  "overlays": [{
    "kind": "video", "asset": "b/demo.mp4", "mode": "full",
    "f0": 2, "f1": 3, "trim": [2.5, 7.5],
    "v": {"x": 0.5, "y": 0.5, "w": 1.0}
  }]
}
```

可选中文检查包括 `verify.py <底片.mp4>` 复听切点、`autofix.py <工作副本.json>` 试调边界、`compare_final.py <人工成片> <底片>` 对照人工剪辑。需要 [ASR 环境](setup.md)。自动修正会改写工作副本，修后重听并重跑渲染与导出。

用 `library.py used` 记录复用的素材，再运行 `speech_index.py build`。直接进入 [发布审核](release.md)。
