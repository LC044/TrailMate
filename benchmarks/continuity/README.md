# 第六阶段 · 主驾跨天接话实验

[上一阶段](../relationship/README.md) · [N.E.K.O. 提炼桥接](../neko_shadow/README.md) · [本地接话](../../backend/app/brain/continuity.py) · [实验脚本](../../scripts/bench_continuity.py)

**单主驾，同一旅程。** 主驾问起之前的打算、说出新的结果或明确撤回时，副驾才接续话题。没有身份识别、多人记忆、跨旅程迁移或新增主动播报。实验开关默认关闭。

## 回放里发生了什么

| 主驾 | 副驾实际回复 |
|---|---|
| 第 1 天没拍到日出。第 2 天说“我今天终于拍到日出了！” | 昨天没拍到的日出，今天终于拍到了！ |
| 我今天还是没看到海豚，有点失落。 | 昨天就没看到海豚，这回又落空了，真可惜。 |
| 别再提星空了。 | 好，不提了。 |
| 第 3 天问“还记得我之前想做什么吗？” | 第1天你说想看灯塔。 |
| 说完已经看到灯塔，再问之前的打算 | 我没把握是哪件事，给我个提示？ |

另一个旅程里，主驾昨天说想早点出发，今天又说出发晚了。[旅伴人格](departure.jsonl)说“昨天还说想早点出发呢，晚了点也没关系。”[吐槽人格](witty.jsonl)说“昨天还说想早点出发，今天只有计划起得早。”明确禁止玩笑时收起调侃。仅报告当前时间不会触发早晚判断。

## 证据与局限

- 合成主驾发言经过已安装的 N.E.K.O. FactStore 提示词和 TrailMate 的 background 请求路径。[DeepSeek V4.1 Flash](deepseek.json) 与[本地 Qwen3.5:9b](qwen.json)分别处理同样的 6 条，均留下 3 条 event、2 条 emotion。明确说“别记”的第 6 句在请求前过滤，脚本检查了外发提示。仅用临时数据库，未发送真实行程或主驾对话。
- [第二批 DeepSeek 结果](departure.json)把“如果明天能拍到雪山就好了”归入 event。本地比对原文后跳过这句，回忆了主驾明确说出的早出发打算。单一类别不足以判断事实是否发生。
- 在新的临时库重建同一组原话和已保存引用，按天重新绑定旅伴。模拟 L3，直接运行 TripCompanion.listen。[云端引用回放](deepseek.jsonl)和[本地引用回放](qwen.jsonl)各 8 轮，文本一致。两组本地 listen 平均耗时分别为 2.45 和 2.54 毫秒。[关闭开关](baseline.jsonl)的 8 轮均返回空，表示交回常规流程，不能推断整个系统不会回应。这里只计本机函数耗时，未测语音、全链路延迟、真实断网或实车体验。
- 本地回复使用受限句式。模型参与提炼，离线接话无须再次请求模型。没有对自然度做真人盲评。两批小样本无法比较云端和本地模型优劣。

## 实现边界

慢脑仅在 L1、低负荷和空闲时提炼。启动时从新的发言开始，不补扫全部历史。模型须返回逐字匹配的单条来源，沿用既有最多 64 个引用的存储。启用接话后可用同旅程中已有的有效引用。复盘被禁用、清空、旅程版本改变或来源消失后不再使用旧引用。

只有受支持的追问和结果句会查库。通过非等待式 SQLite 连接检查最近 128 条主驾发言，只考虑之前 7 个旅程日。日期以旅程日为准。后续提到同一主题就保守地搁置旧证据，包括慢脑还没有整理的新更正。这也会漏掉单纯重复提及的愿望。明确说“早点出发”的计划只接到次日。支持有限的拍、看、挑、买、找、吃、喝等表达，同义改写、复杂句和代词仍可能漏接。

高负荷、静默、疲惫、游戏、电台、MOSS 和自定义人格不使用这条新接话路径。再次落空时沿用安抚状态。原有快脑、旅程愿望、记忆和退出话题逻辑继续独立工作。撤回话题不等于删除原始行车日记。

## 在本机启用和复现

仓库根目录执行以下 PowerShell 设置，再在同一环境启动后端。需要已有的 N.E.K.O. 隔离安装。若 active 慢脑代理已管理 memory_review，现有互斥逻辑会跳过 N.E.K.O. 旁路。以下配置保持本地提炼。

```powershell
$env:NEKO_SHADOW_ENABLED = "true"
$env:NEKO_CONTINUITY_ENABLED = "true"
$env:NEKO_SOURCE = (Resolve-Path data/models/neko-shadow/src).Path
$env:NEKO_PYTHON = (Resolve-Path data/models/neko-shadow/env/Scripts/python.exe).Path
$env:NEKO_ALLOW_CLOUD = "false"
```

允许云端提炼需单独开启 NEKO_ALLOW_CLOUD 并为 background 槽配置云端连接。云端会收到通过过滤的发言。实验脚本的 --deepseek 使用已有的 api.gpt.ge 测试连接，可能计费。以下命令只使用已保存的合成引用，复现时不调用模型。

```powershell
backend/.venv/Scripts/python.exe scripts/bench_continuity.py --replay benchmarks/continuity/deepseek.json
backend/.venv/Scripts/python.exe scripts/bench_continuity.py --replay benchmarks/continuity/qwen.json
backend/.venv/Scripts/python.exe scripts/bench_continuity.py --replay benchmarks/continuity/deepseek.json --baseline
backend/.venv/Scripts/python.exe scripts/bench_continuity.py --departure --replay benchmarks/continuity/departure.json --persona witty_roast
```

## 回归验证

mock_g318 后端全量运行通过 514 项、跳过 20 项。全量启动后补充了早出发和人格等用例，最终针对 8 个相关文件重跑，通过 106 项、跳过 1 项，其中本阶段新增的 35 项全部通过。两个计数有交集。
