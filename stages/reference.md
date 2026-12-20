# 路径与检索

默认路径如下。请用 `python tools/doctor.py --json` 查询本机的 `archive` 和 `projects`。下文 `<id>` 表示同一个完整项目名。

| 位置 | 保存内容 |
| --- | --- |
| `projects/<id>/` | `transcripts.md`、`edits/main.json`、`edits/finish.json`、`release.md` 和 `stats/` |
| `media/<id>/` | 主录像、同名转写和 `b/` 补充画面 |
| `media/<id>/_work/` | `sheets/` 预览、`cuts/` 成片及切点记录、`finish/` 中间文件、`release/` 交付包 |
| `media/_library/` | 精选素材、`catalog.csv`、`sources.csv`、`source_notes.csv`、`speech.csv`、可选视觉缓存 |

新建项目运行 `python tools/new_project.py` 或 `python tools/new_project.py --at 20250102_0930`。项目目录在任一位置已存在就加序号。已有录像的文件夹直接以原名执行 `ingest.py`。`edits/` 下的剪辑单默认按上一级目录名找到媒体。显式 `root` 相对素材总库，`out` 相对本项目媒体目录。片段、叠图、音乐的相对路径均从本项目媒体目录算起。使用绝对路径会降低可迁移性。

## 先搜再看

```sh
python -X utf8 tools/library.py scan
python -X utf8 tools/library.py find street 街道 --limit 15
python -X utf8 tools/library.py find 特写 closeup --all-moments --unused
python -X utf8 tools/speech_index.py build
python -X utf8 tools/speech_index.py search 开场 --cut-only
```

- `find` 命中任一词即可，优先返回精选、人工标注、画面建议、语音字幕和路径。`--all-moments` 展开时间段，`--unused` 依据手工登记。`--cut-only` 按同项目剪辑单中匹配到的原句估算，跨项目复用和部分删句需要复核。
- 普通扫描索引文件路径、音频元数据、`.words.txt` 与 SRT。启用 `--visual` 后增量抽帧；同路径、大小及修改时间的文件会复用缓存。轻量扫描会重建不含视觉标签的索引，保留特征缓存及手工标注。`visual?` 只是候选。到标出的采样时刻及其前后看原画，短动作可能被漏掉。
- 用 `python tools/library.py add <文件> --kind broll --id skyline --ref --start 2 --end 5 --tags city` 精选时间段。`--ref` 保留对源文件的绝对路径引用，移动素材库后需更新。省略时复制素材。可用分类为 `brand`、`stickers`、`broll`、`screens`、`music`、`aroll`、`cards`。
- 用 `python tools/library.py tag <src_id> --tags "street,街道" --desc "傍晚"` 纠正标签。用 `python tools/library.py used <id> <项目名>` 记录素材复用。`src_` 编号随库内相对路径改变。执行 `library.py index` 和 `library.py sheet` 刷新精选目录。
