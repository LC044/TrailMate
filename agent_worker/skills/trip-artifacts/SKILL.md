---
name: trip-artifacts
description: 旅行报告。仅在处理已授权的旅行报告任务时使用。
metadata:
  version: "1.0"
allowed-tools: read_evidence
---

根据提供的轨迹统计、照片清单和时间轴组织可读报告，逐日说明统计口径、异常与缺口。不编造数据和文件，不修改原件。

只读本次授权的资料编号。引用过的编号放入 refs，缺项放入 missing。仅返回草稿，禁止声称已写入业务系统。
