# N.E.K.O. 记忆旁路与五种人格的连续对话

[上一轮快慢脑对照](../neko_slow/README.md) · [旁路实现](../../backend/app/brain/neko_shadow.py) · [配置示例](../../.env.example)

## 这次接通了什么

TrailMate 在原有慢脑空闲循环中调用 [N.E.K.O. 24e0340](https://github.com/Project-N-E-K-O/N.E.K.O/tree/24e034056ee52986bb95dee67699670794b9279c) 的 FactStore 生成提取提示词。独立 Python 进程只处理占位符，使用临时存储，模型调用由 TrailMate 的 background 槽负责。正式服务没有加载上游桌面端、反思引擎或人格数据库。

五句合成发言走过真实模型和临时 SQLite。[DeepSeek](deepseek.jsonl) 和 [本机 Qwen3.5:9b](local.jsonl) 各留下四条候选。前者走已有 api.gpt.ge 连接，后者走 Ollama。本轮没有重新验证 MiniMax。首次 DeepSeek 调用未得到可用结果，针对后台任务关闭思考后通过，又在独立安装目录复验了一次。云端测试可能计费。测试脚本固定了端点，复用正式请求逻辑，不改现有模型配置。

| 用户发言要点 | 处理结果 |
|---|---|
| 喜欢燕麦拿铁 | 偏好 |
| 吐槽时只想被听见 | 倾听方式 |
| 明天到白沙湾停车后问妈妈的蓝围巾 | 关心约定候选，不会创建定时器 |
| 保温杯落在前台 | 一次经历 |
| 明确说不要记花生偏好 | 发送前排除，脚本检查提示词 |

模型必须给出唯一有效来源编号和完整原句。旁路只在当前旅程 companion_notes 的 neko_shadow_v1 保存至多 64 条发言 ID 与分类及处理游标，不保存生成的描述。分类本身仍可能出错。未将候选喂给快脑，也不从中自动播报、改人格或生成驾驶建议。既有本地记忆规则继续运行。

每次绑定只处理此后新增的用户发言，每批最多六句。会话内弱网、离线、高负荷时延后，重启或切旅程不会补发之前的积压。启用时替代旧版大模型梗提取，已有 active 模式的 memory_review 优先。检查旅程、授权版本、屏蔽词和原始发言，推理时对话可抢占。撤回后读取过滤，隐私关闭或清空删除旁路记录。每批模型失败两次后跳过。隐私过滤依赖规则，不能保证识别所有敏感内容。使用真实对话前需单独开启云端权限并核对服务商。

## 人格与情绪回放

[回放脚本](../../scripts/bench_neko_persona.py) 使用 FastBrain、本地 Qwen3.5:9b 和模拟黑板。每个人格独立一段六轮连续对话，含自己的历史回复。没有注入旁路候选。因此以下变化来自对话策略与工具路由，不能归功于云端记忆。

| 观察项 | [原始](before.jsonl) | [只改情绪状态和人格提示](state-only.jsonl) | [修正工具路由](tool-routing.jsonl) | [最终回放](replay.jsonl) |
|---|---:|---:|---:|---:|
| 提到故人后转为关切 | 5/5 | 5/5 | 5/5 | 5/5 |
| 第三轮复杂感受回应字数中位数，含标点 | 65 | 84 | 27 | 26 |
| 明确好转并要求换题后恢复平静 | 0/5 | 5/5 | 5/5 | 5/5 |
| 随后主动要求接梗时转为轻松 | 0/5 | 5/5 | 5/5 | 5/5 |
| 要求安静后进入 15 分钟陪伴静默 | 0/5 | 5/5 | 5/5 | 5/5 |

“刚才只是笑了一下，其实还挺难受的”会因“刚才”挂载时间轴工具，绕开短句陪伴。现在单纯倾诉走短句模式，明确的回溯查询保留工具。五种人格分别配置了关切时的表达方式，用户要求安静时沿用本地“好。”短确认。中间还测试了[换题后隔离旧对话](topic.jsonl)和[避免猜测笑的动机](motive-check.jsonl)。

最终一轮，活泼和温柔人格倾向湖边，沉稳人格选择老桥。温柔型回应“笑一下也没关系的，难受就让它待一会儿，不用急着解释。”沉稳型只说“嗯，我在听。”仍有失败，朋友型换题时编出了共同发现的老面馆，吐槽型提到未观察到的路边树。状态命中不能代表共情质量，单次采样也不能代表长期人格稳定性。下一步应分别测虚构共同经历、人物归属、低落状态的误判率和不同语气的真人偏好，再决定哪些候选可进入快脑。未测实车、声纹分人、真实语音情绪和主动约定兑现。

## 本机启动与复现

本机已安装到 data/models/neko-shadow，目录受 Git 忽略。默认不启用。仓库根目录的 PowerShell 会话可设置下列变量后按原方式启动。

~~~powershell
$env:RUN_MODE = 'mock_g318'
$env:NEKO_SOURCE = (Resolve-Path data/models/neko-shadow/src).Path
$env:NEKO_PYTHON = (Resolve-Path data/models/neko-shadow/env/Scripts/python.exe).Path
$env:NEKO_SHADOW_ENABLED = 'true'
$env:NEKO_ALLOW_CLOUD = 'false'
~~~

默认旁路只允许回环离线端点。需要云端时将 NEKO_ALLOW_CLOUD 设为 true，检查 background 槽已选择预期连接。两种方式都只在 L1 低负荷空闲时启动。GET /api/proactive/cognition 中的 neko_shadow 和 neko_last_batch_count 提供当前状态与最近一批写入数，不展示原话。设 NEKO_SHADOW_ENABLED 为 false 后重启即可停用。新机器需要将上述提交的上游源码检出到 src，并用 uv venv --python 3.11 data/models/neko-shadow/env 创建独立环境，再用 uv pip install --python data/models/neko-shadow/env/Scripts/python.exe -r benchmarks/neko_shadow/requirements-windows.txt 安装本次 Windows 依赖。适配器使用上游私有接口，升级前需复测。

以下命令只用合成数据。第二条使用已配置的 DeepSeek 连接并产生云端用量。

~~~powershell
backend/.venv/Scripts/python.exe scripts/bench_neko_shadow.py $env:NEKO_SOURCE $env:NEKO_PYTHON
backend/.venv/Scripts/python.exe scripts/bench_neko_shadow.py $env:NEKO_SOURCE $env:NEKO_PYTHON --deepseek
backend/.venv/Scripts/python.exe scripts/bench_neko_persona.py
~~~

## 回归记录

在 backend 目录使用 RUN_MODE=mock_g318 运行 .venv/Scripts/python.exe -m pytest tests -q --tb=short，最终 456 项通过，20 项跳过，0 项失败。另启用 TRAILMATE_EVAL_MODEL=qwen3.5:9b 做定向验证，含本地人格模型用例，64 项通过，2 项跳过。两次用例有重合。新增旁路覆盖隐私关闭、旅程切换、撤回、信号变化、请求抢占、超时重试上限和伪造原话等情形。
