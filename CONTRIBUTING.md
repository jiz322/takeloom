# 参与改进

优先把设备差异放在本地配置。多人都能复用的改动才放进通用脚本。开新配置项时一起更新 `config.example.json`、`tools/settings.py` 的校验、[设备适配](stages/setup.md) 和测试。新增编码器先在 `tools/runtime.py` 做真实试编码，再让剪辑和精修共用同一个选择结果。新增转写器可直接生成 [带时间戳的词数组](examples/tokens.json)。

## 提交前运行

```sh
python -X utf8 tools/doctor.py
python -X utf8 -m unittest discover -s tests -v
python -X utf8 tools/demo.py --quick --cpu
git diff --check
git status --short
```

涉及 OBS 时还要运行 `node --check shoot/rename.js`。提交跨平台修复请附系统、Python 和 FFmpeg 版本、实际编码器、最小复现步骤与检查结果。可用 `.demo/` 内的测试图复现。请省略本机路径和用户名。

## 保护自己的资料

- 只添加明确要公开的文件。仓库内自定义素材与笔记目录务必先写入 `.git/info/exclude` 或改用仓库外的目录。用 `git check-ignore -v <文件>` 检查，再用 `git diff --cached --name-only` 和 `git diff --cached` 检查暂存内容。
- 诊断报告、剪辑单、封面、截图、字幕和账号统计都可能泄露信息。使用虚构样例，避免提交私人录音、本机配置、访问凭据、模型文件、第三方音乐和平台后台数据。
- 拿真实项目测试前，使用副本。不要在测试中删除原片、连接真实账号或向第三方上传。发布集成应独立于离线导出，默认关闭，明确目标和版本后才执行。
