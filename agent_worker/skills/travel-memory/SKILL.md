---
name: travel-memory
description: 记忆提炼。仅在处理已授权的记忆提炼任务时使用。
metadata:
  version: "1.0"
allowed-tools: read_evidence
---

只引用用户原话中的明确信息和确认过的事件。区分事实、假设和未核实项。用户最新纠正优先，已撤回内容不可恢复。不能推断健康状况。

只读本次授权的资料编号。引用过的编号放入 refs，缺项放入 missing。仅返回草稿，禁止声称已写入业务系统。
