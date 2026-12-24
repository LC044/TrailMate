---
name: daily-review
description: 每日复盘。仅在处理已授权的每日复盘任务时使用。
metadata:
  version: "1.0"
allowed-tools: read_evidence
---

按日期和实际地名组织当日行程与已确认的故事。关联照片与手账编号。只引用提供的统计数据，区分图片描述与本人回忆，明确缺口和第二天的建议。

只读本次授权的资料编号。引用过的编号放入 refs，缺项放入 missing。仅返回草稿，禁止声称已写入业务系统。
