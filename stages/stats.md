# 本地复盘

只在用户要求时运行。使用创作者自行导出的指标或经过确认的数字。缺失值留空。不要复制评论者的身份资料或登录信息。记录实际发布时间后，`python tools/stats.py due` 列出各平台待观察日期。默认第 1、7、30 天，可在 `milestones` 自定义。较晚的快照会覆盖较早的提醒，不能据此推断早期具体数字。

每个视频和平台各准备一份 JSON，字段与 [实际发布表](publish.md) 对应。`age_days` 按发布日期与观察日期的日历差填写。示例数据如下。

```json
{"video":"main","platform":"example","age_days":7,"plays":1200,"likes":39,"completion_rate":0.48}
```

```sh
python tools/stats.py merge <id> 2025-01-09 projects/<id>/snapshot.json
python tools/stats.py due --date 2025-01-09
```

在 `projects/<id>/stats/` 查看按日合并的快照，同一天相同视频和平台会替换旧条目。将结论写入同目录的 Markdown。对比同一平台、同一发布时长的表现，提出下次能验证的一条改动。用户希望积累经验时再更新本机 `LOCAL.md`。
