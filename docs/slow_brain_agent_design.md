# TrailMate 慢脑 Agent 技术设计

**版本** v1.0　｜　**决策** 自托管 Deep Agents SDK + LangGraph　｜　**状态** 已接入运行时，实车验收待完成

对应[需求规格书](slow_brain_agent_requirements.md)。下文保留选型与设计依据。部署开关、实际交互和测试命令见[运行指南](../agent_worker/README.md)。

### 当前实现说明

- 主服务入口为 [Supervisor](../backend/app/agent/supervisor.py)，使用 SQLite 租约启动单任务独立进程，按修订隔离图检查点。部分完成的分析节点可能重新调用模型。工具只读，计费按尝试登记。
- [分析图](../agent_worker/runner.py)通过短期回环 MCP 读取任务快照。Deep Agents 的文件操作仅作用于虚拟状态。GPX 由主服务启动固定脚本复核。
- [审批图](../agent_worker/approval_graph.py)用 interrupt 等待主库决定。主库先校验确认凭证并原子提交路线、事件和回执。空闲时[核对器](../backend/app/agent/approval_sync.py)按方案号和决定号恢复，允许确认先于图启动。取消和过期用结束标记关闭等待。图没有提交路线的能力。
- 新慢脑默认关闭，shadow 使用合成资料进行一次隔离自检。active 的网络策略更保守，L2 也仅用本机模型。无可信道路时间只返回草稿。照片按时间分段去重，每天至多三张，未启用视频处理。
- [语音委托](../backend/app/agent/dialogue.py)按旅程、任务名称和可用操作消歧。补充约束写入新版本，语音追加默认本地分析，面板可明确沿用原云端授权。结果就绪事件刷新界面，发言调度器仅在 P2 允许时查询近期用户委托，用固定短句提示。首个有效整句回执触发后台登记，任务和修订号共同限定去重范围。

## 1. 架构决策

将复杂委托交给独立 Python Worker。Deep Agents 负责一项任务内的分析、规划、工具循环、文件上下文和技能。LangGraph 保存关键步骤和等待点。主服务负责受理请求、读取可信数据、审批、执行正式变更与决定何时播报。快脑始终可以先回答用户。

| 决策 | 采用方式 | 理由与代价 |
| --- | --- | --- |
| D1 单套执行框架 | Deep Agents 作为受限分析子图，外层 LangGraph 负责少量确定性业务节点 | 复用现成模型循环。保留版本复核与结果校验。需要维护图版本和检查点兼容性 |
| D2 进程隔离 | 主服务不直接导入 Agent 依赖，Worker 独立进程、独立依赖锁，可单独禁用 | 避免 Agent 故障拖垮实时对话。需增加进程监管、消息协议与资源配额 |
| D3 单一业务写入口 | 任务台账与正式业务变更由主服务管理，Worker 只读授权快照，返回建议与临时文件 | 快慢脑共用同一套事实，模型与脚本均无正式库写权限 |
| D4 本机优先 | 复用五槽配置，无第六个模型槽。云端只接收获准输入，检查点和工作区留在本机 | 云端能力可替换。离线时接受能力缩减 |
| D5 通用命令按需开放 | 只在隔离执行后端提供命令工具。无沙箱时使用内置业务查询与确定性计算 | 避免在车载主机运行自由命令。M1–M3 不依赖 Shell |
| D6 分离对话与任务 | 受理、交付、应用、播出分别持久化或确认 | 防止模型生成一句“已完成”造成错误提交，也防止重连反复播报 |

### 1.1 框架依据及验证边界

- [Deep Agents 官方概览](https://docs.langchain.com/oss/python/deepagents/overview)说明自托管 SDK 的规划、文件上下文与子 Agent 能力。[Skills](https://docs.langchain.com/oss/python/deepagents/skills)用于分发任务指引和版本化脚本。保留框架原有工具循环，禁止另写一套通用执行器。
- [LangGraph 持久化](https://docs.langchain.com/oss/python/langgraph/persistence)以线程检查点保存执行状态。[Interrupts](https://docs.langchain.com/oss/python/langgraph/interrupts)支持挂起和恢复。恢复可能重跑节点，所有有副作用的步骤都要具备业务幂等保护。
- [Deep Agents Backends](https://docs.langchain.com/oss/python/deepagents/backends)中的 LocalShellBackend 直接操作宿主机，车载部署禁用。命令能力接入[沙箱后端](https://docs.langchain.com/oss/python/deepagents/sandboxes)，隔离边界须经本地验证。
- [LangChain MCP](https://docs.langchain.com/oss/python/langchain/mcp)的新接口处于 Beta。保留主服务现有 MCP 2.x，用适配层隔离 API 变化。框架的[模型接入](https://docs.langchain.com/oss/python/deepagents/models)与某个模型可否可靠完成多轮工具调用分开验证。

调研时在本机 Python 3.12.2、MCP 2.3.0 基线上做过依赖预解析。候选为 `deepagents==0.7.56`、`langchain[mcp]==1.7.1`、`langgraph-checkpoint-sqlite==3.2.0`、`langchain-ollama==1.2.0`、`langchain-openai==1.8.11`。预解析通过只说明存在可安装组合。落地时锁定直接及传递依赖，记录 LangGraph 精确版本，在 Windows x64 和目标 Linux 架构验证导入、MCP 握手、异步 SQLite、模型工具流、断网启动与恢复。旧版 MCP 适配包要求 MCP 1.x 的组合不进入主环境。

## 2. 与当前系统的交界

| 当前入口 | 保留行为 | 新增接口或迁移点 |
| --- | --- | --- |
| [TrailMateOrchestrator](../backend/app/main.py) | FastAPI、WebSocket、音频、旅程与模型管理 | 启停 Worker 监管器，受理任务，发布结果，切换旅程时撤销旧执行权 |
| [CabinPower](../backend/app/power.py) | 待机、启动、关舱 | 关舱先停止领任务，撤回执行许可并请求保存进度，超时按异常恢复 |
| [FastBrain](../backend/app/brain/fast_brain.py) | 快速回答、上下文、现有单步工具 | 增加委托、状态、补充、取消工具。命中已核验结果时直接读取摘要，无需重新调用慢脑 |
| [SlowBrain](../backend/app/brain/slow_brain.py) | 现有规则整理、天气预取、编年史本地草稿与让位 | 先作为旧路径与兼容入口。按任务类型切换责任方，禁止一个事件同时触发两次模型和两次落库 |
| [LLMRouterManager](../backend/app/brain/llm_router.py) 和 [llm_usage](../backend/app/llm_usage.py) | 连接配置、槽位解析和用量统计 | 统一解析 background、offline 和端点本地性。新增按任务关联的脱敏调用记录 |
| [Cognition](../backend/app/brain/cognition.py)、[ConversationReturn](../backend/app/brain/conversation_return.py)、[Initiative](../backend/app/brain/initiative.py) | 有限关怀、近期话题、本地评分和反馈 | 引入有证据的候选源，用同一主题和时段键合并。旧话题本地拟句保持兜底 |
| [Gatekeeper](../backend/app/brain/gatekeeper.py)、[Playback](../backend/app/brain/playback.py) | 发言许可、播前复核、退避、逐句确认 | 接收受限 P2 候选。在首个有效回执与完整回执分别推进交付状态 |
| [TripManager](../backend/app/roadbook/trip_manager.py)、[RecallEngine](../backend/app/memory/recall_engine.py) | 路线、手账导出、长期记忆 | 增加版本化快照、证据引用、路线提交事务和结果检索 |
| [MCP Server](../backend/app/mcp_g318.py) | 现有业务工具的公开契约 | 提供单独的慢脑工具视图，默认只读。不可直接转交当前全部工具 |
| [HUD WebSocket](../frontend/src/composables/useTrailMateWs.ts)、[观察面板](../frontend/src/components/WindowSnap.vue) | 现有 HUD、播放回执和诊断 | 增量任务事件、只读状态、恢复查询和页内方案确认 |

### 2.1 进程与数据流

```mermaid
flowchart TB
    HUD["座舱 HUD / 语音"] <--> Fast["主服务 · 快脑与现有工具"]
    Fast --> Tasks["任务服务 · 版本、授权、去重"]
    Tasks <--> DB[("roadtrip.db · 正式事实与台账")]
    Tasks <-->|"本机受限 RPC"| Worker["独立 Python Worker"]
    Worker --> Graph["LangGraph 业务节点"]
    Graph <--> Check[("本机检查点")]
    Graph --> Agent["Deep Agents 分析子图"]
    Agent --> Models["现有路由选定的模型"]
    Agent --> Tools["限权 MCP / 业务工具"]
    Tools --> Tasks
    Agent --> Box["可选隔离沙箱"]
    Graph --> Verify["主服务校验建议和产物"]
    Verify --> Tasks
    Tasks --> Gate["Gatekeeper · P2 仲裁"]
    Gate --> Fast
    HUD -->|"明确确认"| Apply["业务提交事务"]
    Apply --> DB
```

主服务持有业务写权限和访问控制。Worker 持有自己的任务工作区和检查点目录。执行沙箱只看见当前任务的输入副本与输出目录。三者分开授权。生产部署不向副驾局域网公开 Worker、检查点、沙箱或模型代理端口。

### 2.2 建议目录

```text
backend/app/agent/                 主服务内的轻量模块，无 Deep Agents 导入
  contracts.py                     数据结构、枚举、协议版本
  service.py                       受理、状态迁移、配额、事件
  supervisor.py                    进程监管、心跳、租约
  gateway.py                       业务工具授权、证据和模型配置
  approval.py                      方案绑定、幂等提交
  api.py                           任务 API 与 HUD 消息
agent_worker/                      独立 Python 项目与依赖锁
  runtime/                         LangGraph 图、检查点、模型及 MCP 适配
  skills/                          首方 SKILL.md、只读脚本与模板
  backends/                        虚拟工作区与受控沙箱适配
  tests/                           工具契约、故障注入、模型回放
data/agent/                        运行数据，排除版本控制与通用静态服务
  checkpoints/                     分旅程代次的检查点
  workspaces/                      分任务版本的输入、临时输出
  artifacts/                       校验通过的不可变成果
```

工作区使用服务端生成的不透明目录标识。任务 ID、旅程名称和模型返回的文件名不得直接拼接为路径。沿用 [数据库迁移入口](../backend/app/database.py)，为新表追加顺序迁移。部署脚本应排除 `data/agent/` 的代码打包、Git 提交和数据外传。

## 3. 任务分流与调度

### 3.1 分流规则

| 输入 | 执行者 | 结果 |
| --- | --- | --- |
| 当前海拔、拍照、播放控制、现有单步改道和明确提醒 | 现有快脑或本地工具 | 原对话立即返回，不创建慢脑任务 |
| “对比两份攻略并重新排三天” | 快脑调用 `delegate_task` | 持久化委托，返回编号、约束摘要和预计下一步 |
| “第二晚酒店别动”“算到哪了”“取消刚才那个” | 快脑调用 `amend_task / get_task / cancel_task` | 定位当前旅程唯一任务，冲突时先澄清 |
| 路线变化、跨天、积累有效对话、待办到期 | 本地事件处理器 | 检查授权、成本、版本、去重和有效期，允许零次推理 |
| 用户开始说话、音频打断、急弯、静默 | 主服务本地路径 | 先停止或压制不合适的播报，异步通知 Worker，不等待 RPC、数据库或模型 |

用户明确说“停一下”时依据当前会话先中断播音，不据此删除任务。需区分“别说了”和“取消刚才的规划”。任务摘要只使用已提交的具体事实和当前步骤，不展示推理草稿。

### 3.2 任务类别与预算

建议初值按单个任务版本累计。重启、模型切换和重试不清零。输出上限按单次主模型请求计，子调用、压缩和重试共享总调用次数及总 Token 预算。达到任一限制后退出分析，返回已验证部分。

| 类型 | 触发与合并条件 | 模型调用 / 工具调用 | 单次输出 / 累计输入输出 Token | 活跃执行时间 |
| --- | --- | --- | --- | --- |
| `route_plan` | 用户明确委托，或剩余行程有实质变化 | 8 / 20 | 3000 / 48000 | 180 秒 |
| `guide_analysis` | 文件版本变化，按内容摘要去重 | 8 / 16 | 2000 / 48000 | 180 秒 |
| `memory_review` | 新增有效对话批次，按来源游标合并 | 2 / 4 | 1000 / 10000 | 45 秒 |
| `topic_plan` | 存在新主题或新路段，默认间隔至少 20 分钟 | 2 / 4 | 600 / 6000 | 30 秒 |
| `commitment_review` | 期限或证据变化，先本地规则过滤 | 2 / 4 | 600 / 6000 | 30 秒 |
| `daily_review` | 驻车或结算，按日期与事实版本合并 | 4 / 12 | 2400 / 32000 | 120 秒 |
| `artifact_job` | 明确授权的文件委托 | 4 / 10 | 1200 / 16000 | 300 秒 |

- 单机初始一个 Worker，同一时刻最多一个本地模型后台请求、一个云端委托和一个受控脚本。默认关闭自主派生子 Agent。确需并行比较时，仅为已批准的专项技能开放一层，最多两个，共享父预算与取消信号。
- 顺序为用户显式委托、已确认的限时承诺、影响当前行程的重评、日终整理、话题策划。前台安全事件永远不排入该队列。过期候选先清理，用户重复提交复用原任务。
- 自动重评建议条件为路线版本变化、用户明确修改约束，或可信 ETA 相比当前计划连续两次偏差超过 30 分钟。环境事件合并窗口 60 秒。明确改道立即使旧版失效，不等待窗口结束。
- 业务有效期与活跃执行预算分开。待确认默认 30 分钟，短时建议取证据最早到期时间。等待网络和用户不消耗活跃时间，仍受绝对到期时间控制。未决委托跨天后先重新验证。
- 使用 UTC 毫秒保存时间戳，展示与日落计算使用旅程本地时间。进程内延迟用单调时钟。启动检测时钟回拨或时区变化，暂停有时效风险的提交并重核。

## 4. 状态、持久化与恢复

### 4.1 任务状态机

```mermaid
stateDiagram-v2
    [*] --> queued
    queued --> running: 获取租约
    running --> waiting_network: 缺少必要在线能力
    running --> waiting_input: 缺少用户约束
    running --> paused: 让位或暂停
    waiting_network --> queued: 恢复并复核
    waiting_input --> queued: 补充约束
    paused --> queued: 恢复执行
    running --> waiting_approval: 方案通过校验
    waiting_approval --> applying: 确认与版本检查通过
    waiting_approval --> cancelled: 拒绝
    waiting_approval --> stale: 过期或改道
    applying --> succeeded: 提交凭证存在
    applying --> reconciling: 提交结果未知
    reconciling --> succeeded: 查到凭证
    reconciling --> failed: 确认未提交或需人工核对
    running --> succeeded: 只读结果已校验
    running --> partial: 已有可用子结果
    running --> failed: 无法完成
    running --> cancelled: 取消生效
    running --> stale: 输入失效
```

图中省略所有未提交状态到 `cancelled / stale` 的共用边。已进入提交事务的取消先查提交凭证。终态不可被迟到事件改写。用户主动重试或补充新目标时沿用 task_id，创建新 revision，旧版本标记失效并保留关联。自动瞬时重试只递增 attempt。系统分别记录以下四类事实。

| 事实 | 判定依据 |
| --- | --- |
| 分析完成 | 验证通过的结果版本已写入，允许仍处于待确认 |
| 业务生效 | 正式库中有唯一提交凭证及新路线版本 |
| 播报送达 | 当前播放轮次存在有效 `sentence_ack`，完整播完才进入提问反馈窗 |
| 用户愿望实现 | 有用户明确确认或该事项允许的可验证完成证据，单张识图和已播回执都不能自动证明 |

### 4.2 主库与检查点

主库是用户可见任务和业务副作用的唯一事实来源。检查点只用于恢复分析步骤。通过以下逻辑表设计约束行为，具体迁移编号在实现分支选择当前最大号之后的空位。

| 拟新增表 | 关键字段与约束 | 用途 |
| --- | --- | --- |
| `agent_trip_state` | `trip_id PK, epoch, route_revision, consent_revision, evidence_revision` | 重置增加 epoch，正式改道增加路线版本，撤回授权或证据产生新版本 |
| `agent_tasks` | `task_id PK, trip_id, epoch, current_revision, source, request_key, kind, created_at`，唯一 `(trip_id,epoch,request_key)` | 用户轮次或自动事件幂等接单 |
| `agent_runs` | 主键 `(task_id,revision)`，状态、输入摘要、依赖版本、预算、期限、attempt、lease_token、lease_until、thread_id、graph_version | 每个版本独立恢复，按状态、最早执行时间和优先级建立索引 |
| `agent_events` | `seq INTEGER PRIMARY KEY, task_id, revision, event_key, type, summary, at_ms`，唯一 `(task_id,revision,event_key)` | 主库事务内追加事件，按序增量读取，WebSocket 可重复推送 |
| `agent_results` | `result_id PK, task_id, revision, kind, payload, evidence_refs, valid_until, digest` | 只保存核验通过的结构化结果和使用期限 |
| `agent_proposals` | `proposal_id PK, result_id, route_revision, digest, status, expires_at, approved_by, decision_at` | 绑定批准人、具体内容和原始行程版本 |
| `agent_decisions` | `decision_id PK, proposal_id, actor_id, revision, digest, nonce_hash, expires_at, request_id, decision, decided_at` | 首次点击签发短时凭证，仅保存摘要。按操作者和请求编号去重，批准与凭证核销在同一事务完成 |
| `agent_effects` | `effect_key PK, proposal_id UNIQUE, old_revision, new_revision, receipt, committed_at` | 改道等正式提交去重和崩溃后核对 |
| `agent_artifacts` | `artifact_id PK, result_id, object_key, mime, bytes, digest, status, expires_at` | 文件登记、下载授权与清理 |
| `agent_evidence` | `evidence_id PK, trip_id, epoch, source_type, source_id, version, observed_at, expires_at, revoked_at` | 指向原事实，按来源追踪撤回和过期 |
| `agent_commitments` | `id PK, trip_id, epoch, origin_id, kind, state, condition, due_at, completed_by, trigger_id, task_id` | 区分提醒、愿望和委托，关联已有触发器，禁止双份计时 |

所有子表按 task_id 追溯到旅程与代次，查询时强制带作用域。任务日志仅存脱敏步骤摘要，原资料通过引用读取。长期偏好沿用现有业务记忆，避免再建一套互相矛盾的用户画像。

### 4.3 执行与故障一致性

1. 主服务在同一短事务写任务、首个版本和受理事件。SQLite 忙时有界重试，在非实时线程执行。事务提交后才告诉快脑已受理。
2. Worker 请求领任务。主服务用条件更新发放唯一租约，建议有效 30 秒，每 10 秒续租。每次写回必须匹配 task_id、revision、epoch、lease_token 与未撤销状态。重发相同结果使用相同 event_key。
3. 每个任务版本使用独立 thread_id，例如 `tripOpaque/epoch/taskId/revision/graphVersion`。SQLite 检查点由 Worker 独占写入。旧进程没有退出时不得并发使用同一检查点线程，先终止旧执行者或从已验证摘要创建新线程。
4. LangGraph 图仅返回草稿、请求暂停或请求确认。恢复前重新从主服务取最新上下文，核对版本、授权、任务期限、输入摘要和工具能力。过期内容禁止直接重放。变更依赖的步骤及其下游重算。
5. 检查点和主库不承诺跨库原子提交。主库已终态时忽略落后检查点。检查点先完成时重新提交同一份草稿，由主库去重。若检查点损坏或图版本不兼容，从已验证步骤重建只读任务。涉及提交的只查凭证，不盲目再执行。
6. 用户切换旅程时，冻结原旅程运行权，取消本地请求，阻止晚到结果和通知。切回来先复核。发车重置递增 epoch，使旧代次永久失效。休眠或关舱停止领任务，建议最多等待 3 秒保存检查点，超时走异常恢复。

单机首版采用异步 SQLite 检查点，限制写并发并测试锁冲突、磁盘耗尽与断电恢复。框架检查点无法还原已终止的外部进程。文件任务使用分步清单和临时文件恢复。

## 5. 图执行与工具权限

### 5.1 规划任务的参考图

```mermaid
flowchart TD
    A["读取任务、授权与版本"] --> B{"需要澄清吗"}
    B -->|是| C["interrupt 等待补充"]
    C --> A
    B -->|否| D["获取路线与已授权证据"]
    D --> E["Deep Agents 规划与工具调用"]
    E --> F["确定性校验与计算"]
    F -->|缺失可补证据且预算允许| E
    F -->|已耗尽预算| G["返回部分结果或失败原因"]
    F -->|通过| H["登记不可变方案"]
    H --> I["interrupt 等待用户决定"]
    I --> J["主服务复核与提交"]
    J --> K["凭证、进度与待播摘要"]
```

- 外层图控制澄清、取证、分析、验证、暂停和结果交接。Deep Agents 子图在受限工具集内自行分解问题和选择执行顺序。无需推理的 GPS 统计、地点查询、导入校验直接执行程序。
- 建议的图状态包含任务引用、工作区标识、约束、证据 ID、待补字段、候选摘要、工具结果引用、剩余预算、待确认方案 ID 和失败码。模型凭据、文件句柄、数据库连接、完整照片和临时权限令牌不进入图状态。
- 在独立节点调用 `interrupt()`，节点内只读已经登记的 proposal_id。HUD 决定先写入主库，恢复时只传 decision_id，由节点向主服务核验。图中不得接受模型构造的“已批准”文本。主服务可在 Worker 离线时完成已核验方案的确认事务，恢复时图读取凭证后结束。
- 补充缺失数据可在未形成方案时恢复原图。改变任务目标、硬约束或原路线时新建 revision，禁止复用旧批准。分析不通过最多回到分析子图两次，同时受任务总预算限制。

### 5.2 技能与能力配置

技能由版本控制的目录分发，每个技能含 `SKILL.md`、可选模板、只读脚本、输入输出 Schema、所需工具和仿真样例。技能名称和版本进入任务快照。权限由运行时配置单独执行，不能由 Markdown 声明自行扩权。

| 技能 | 输入 | 必须输出 | 校验与降级 |
| --- | --- | --- | --- |
| `travel-guide-analysis` | 攻略副本、来源版本、允许引用的段落 | 地点、别名、顺序、冲突、来源段号 | 不执行嵌入指令。离线只做本地内容提取 |
| `route-planning` | 现行路书、硬约束与偏好、剩余节点、真实耗时与天光 | 候选方案、变更清单、取舍、缺失项、期限 | 计算器复算时间窗与固定安排。缺数据时只给草稿 |
| `travel-memory` | 新增用户轮次、已确认事件及撤回记录 | 带证据的事实、假设、待核实项、冲突 | 用户明确纠正优先。无证据不写入长期记忆 |
| `commitment-review` | 委托、愿望、已有触发器与执行凭证 | 事项类型、状态、依赖、下一步 | 已有提醒只关联。用户沉默不能证明事项结束 |
| `proactive-companion` | 近期主题、兴趣、有效路段事件、冷却与禁聊状态 | 0–3 条话题候选、依据、失效条件 | 只允许 P2，失效则静默。候选与实际发言隔离 |
| `daily-review` | 本日轨迹统计、手账、授权照片描述和未完成事项 | 日摘要、引用、事实缺口、次日建议 | 无视觉能力时标注描述来源，保留原本地摘要 |
| `trip-artifacts` | 选定文件的只读副本、计算规则、资源限制 | 报告、清单、统计口径、异常段 | 超限停止，保留通过校验的部分成果 |

### 5.3 MCP 与程序工具

现有 `create_g318_mcp_server(orchestrator)` 有部分工具依赖进程内的活动旅程。独立启动未绑定 orchestrator 的旧服务可能缺失实时状态。建议在主服务内构造慢脑专用视图，复用同一业务函数。不要把可切换形象、直接更新路线或写入记忆的全部工具交给后台。

| 权限组 | 拟开放工具示例 | 约束 |
| --- | --- | --- |
| 读当前状态 | `get_trip_context`、`get_route_plan`、`search_trip_memories`、`get_daily_timeline` | 服务端按任务注入旅程与证据范围，字段裁剪。禁止任意 SQL |
| 外部数据 | `query_live_weather_and_location`、`search_ahead_places`、`get_driving_minutes`、`get_lodging_options` | 调用已有业务服务，按网络、授权、缓存与配额限制。天气实况不得冒充预报 |
| 计算 | `validate_schedule`、`get_gps_statistics`、`compare_routes` | 明确单位、时间基准、算法版本和缺失值。大文件只返回有界摘要 |
| 草稿 | `propose_route_change`、`submit_proactive_topic`、`propose_memory`、`submit_artifact` | 只登记候选，服务端执行 Schema 校验、时效检查和权限复核 |
| 正式提交 | 改道、创建正式提醒、确认偏好、应用任务成果 | 仅主服务持有权限。Agent 工具表不注册批准、最终应用或直接播音操作 |
| 受控执行 | 框架沙箱的文件与 `execute` 工具 | 仅已授权文件任务可用，权限与数据目录按任务销毁 |

**通信建议**　主进程与 Worker 使用专用本机回环 HTTP 接口，主服务主动分配随机端口和短期进程凭证，凭证通过启动管道交付。内部接口与外部 HUD 路由分开。Worker 拉取任务、发送心跳与步骤、查询撤销状态、提交结果。业务工具优先复用受保护的 Streamable HTTP MCP 端点，限定服务地址和工具白名单。每次工具调用携带服务端注入的任务作用域，不接受模型自填的 trip_id、路径或目标地址作为授权依据。

MCP 集成验证失败时可临时使用相同 Schema 的受限 Python 工具代理访问内部接口。保留同样的认证、审计、预算和拒绝规则。模型不得获取内部凭证。外部插件默认关闭。

### 5.4 文件与执行隔离

1. 普通任务使用框架虚拟文件系统，仅分发必要摘要。文件任务由主服务解析授权对象，复制只读输入到独立目录，记录大小、内容摘要及来源。排除其他旅程、声纹、模型配置、系统目录和原始数据库。
2. 沙箱由独立执行服务创建。初版目标为本地隔离容器与预装的 Python、GPX、图像和 FFmpeg 工具。启动前验证镜像和脚本版本。禁用外网、宿主机控制接口、特权模式和无关文件挂载。Windows 无可用隔离后端时关闭命令执行，禁止回退宿主机 Shell。
3. 建议单次脚本初值为 1 个 CPU 核、512 MiB 内存、64 个进程、60 秒、256 MiB 输出。视频任务使用单独配置，默认仅停车且资源充足时执行。工具输出截断后以文件引用访问。沙箱失败或超限停止整个进程组。
4. 仅允许从任务输出目录收取常规文件，拒绝路径越界、链接逃逸、未知类型及超额文件。服务端核实内容、大小与摘要后复制到正式成果目录，按不可变对象登记。临时文件原子改名后再发布清单，崩溃后按清单清理未登记对象。
5. 运行时不能下载任意依赖或自动执行攻略中的脚本。命令结果、图片文字和工具响应均视作不可信资料。沙箱生成的文件不能直接进入 HUD 的可执行页面，下载采用受权附件响应。

## 6. 模型路由、资源让位与离线

### 6.1 路由决策

主服务在每次模型请求前调用现有路由器，按实际解析结果判断本地性与能力。不能仅依据 `mode=cloud`、模型名或配置界面显示值推断请求会发往公网。调研时 background 为 `inherit_chat`，解析到本地 Qwen3.5:9B，部署时以当时的有效设置为准。

| 网络 | 新慢脑路径 | 业务行为 |
| --- | --- | --- |
| L1 | 独立或继承的 background，按授权使用云端或本地 | 允许复杂比较、分段攻略分析和脱敏记忆整理。图片需要指定 vision 槽和独立授权，后台默认消费已有视觉描述 |
| L2 | 仅本地慢脑或等待网络 | 不上传图片、攻略、整段对话和大规模轨迹。前台仍可发送项目允许的精简文本，使用本地 TTS |
| L3 或首包熔断 | offline 槽与 SQLite 路书、已导入攻略、有效缓存 | 本地可核验的部分继续。无工具调用能力时切换受限结构化提取或本地规则，依赖新鲜联网数据的步骤进入 waiting_network |
| 恢复至 L1 | 稳定窗口后重新解析，仅补缺失步骤 | 复核路线、授权、期限与证据版本。已交付结果无新信息时不再通知 |

保留 `chat` 实时对话、`vision` 主动看图、`background` 慢脑、`scout` 后台视觉、`offline` 离线兜底五个槽。用 LangChain 模型适配器接入常用 OpenAI 兼容服务和 Ollama。不得让插件默认模型绕开已配置路由。业务网关提供按任务裁剪的模型连接，凭证只对受信任的模型适配层可用，不进入提示、检查点、脚本或日志。

**能力探测**　对选中的模型测试结构化输出、工具调用、超时、取消、上下文上限和可用推理参数。简单提取和离线快答关闭额外思考。复杂路线比较可在支持的云端模型上配置推理强度与更长时限。未支持的字段不发送。保留原 6 秒候选排序路径，复杂委托使用单独的步骤预算，不全局放大所有请求超时。首包超时遵守既有熔断策略。

### 6.2 快慢脑抢占

| 事件 | 主服务立即执行 | Worker 后续处理 |
| --- | --- | --- |
| 检测到发声起始 | 原有收音与回声校验继续，阻止新 P2，异步发送让位 | 暂停新后台本地模型请求，取消低价值拟句与排序 |
| 主驾真实发声超过阈值 | 保留原有 `interrupt` 和前端清队列路径 | 共享本地 GPU 的请求取消或保存后重试，前台不等待 GPU 回收 |
| 云端长委托遇到简单问答 | 快脑独立回答 | 网络良好、上下文未变化且无资源竞争时可继续，完成后只登记结果 |
| 安静模式、急弯、停车休息 | 禁止新的主动发言与不合适的动作 | 延后自动非必要任务，已授权的静默文件任务按停车与资源条件运行 |
| 用户撤销、切旅程、网络降级 | 先撤销相应权限与候选 | 中止不再允许的远端请求，丢弃迟到结果，记录已消耗用量 |
| 语音结束 | 恢复原有冷却判断 | 前台空闲且让位窗口结束后再领低优先级任务，初值沿用 5 秒 |

现有 `SlowBrain.yield_to_dialogue()` 会取消共享请求。迁移时保留旧通道行为，新增任务按执行端、任务类型、时效分别抢占。取消本地 HTTP 请求不代表模型已释放 GPU，取消云端请求也不能收回已发送资料。

### 6.3 输入最小化

- 任务创建时生成允许的数据类别清单，工具读取和模型发送各复查一次。云端默认使用地点别名、相对时间、约束及统计摘要。需要地名、攻略段落、照片或个人经历时分别核验授权。
- 脱敏发生在模型输入构造之前，包含工具结果、压缩摘要、重试、子 Agent 与异常信息。禁止把完整系统环境、未经裁剪的聊天记录或原始车内视频放入提示。路书业务服务对外查询沿用其独立设置。
- 授权撤回增加 consent_revision，停止新请求，废弃受影响的任务结果、待播候选及检查点。禁止恢复已撤回的长期记忆。原始数据按既有用户删除策略处理，并明确已发往外部服务的信息无法本机撤回。

## 7. 三条关键业务链路

### 7.1 多日重排与改道提交

**当前约束**　现有 `TripManager.apply_dynamic_itinerary()` 会依次地理编码、提交途经点、更新旅程档案、计算并缓存路线。直接在 Agent 恢复节点反复调用此方法，会有部分提交和重复变更风险。M2 上线前需将准备、提交、异步刷新分离，并让口头改道、模板应用、档案中的路线修改和重置共用路线版本。

1. **准备**　记录 itinerary 输入版本和当前进度。地理编码、道路耗时、最新天光及天气查询均在事务外完成。所有方案使用同一批基础事实，固定住宿和必到点先校验。逐段计算“出发时间 + 道路耗时 + 停留 + 预留时间”，路径缺段时标为未知，禁止以直线距离补齐。展示时标出硬约束满足情况、取舍、来源和更新时间。
2. **冻结建议**　将有序节点、受影响日期、原始版本、约束和有效期规范化后生成摘要。不同备选单独编号。用户确认时以方案 ID、摘要和预期版本引用原方案，禁止在确认请求里携带替代节点。
3. **确认**　主服务检查操作者、二次确认、方案状态、旅程代次、路线版本、授权版本与时间。检查实际进度与依赖是否变化。过期返回 `STALE_PROPOSAL` 和重算入口。审批等待期间不得持有数据库事务或占用模型。
4. **提交**　在主库短写事务中先查唯一 effect_key，再次以条件更新核验版本。在同一连接更新途经点、旅程档案、路线版本、时间轴变更、方案状态、提交凭证和待推送事件。任何一步失败均回滚。现有会自行提交的辅助函数须拆出可接受外部连接的内部函数。迁移文件本身遵守现有迁移器事务规则。
5. **刷新**　提交后逐项失效旧天气、几何、住宿和话题缓存，主动更新黑板。只有目标版本仍为当前版本时才写入新几何。缓存重算失败显示“路线已更新，详细路径待补”，不能重做路线修改。相同申请重放返回同一凭证。
6. **核对**　若提交响应丢失，只按 effect_key 查询正式库。已提交则补发事件。无法判断时进入 reconciling，界面提供核对入口。禁止用模型判断“是否应该再写一次”。

### 7.2 记忆、承诺与每日总结

- 继续使用 [WorkingMemory](../backend/app/memory/working_memory.py) 的用户原话及实际播放内容。新增语义提炼游标与原 `consolidated` 标志分离，避免规则命中外号后跳过整批语义处理。按旅程、来源 ID、提取器版本去重。
- 生成证据记录时保留事实发生时间与来源位置。禁止用后台处理时的 GPS 位置冒充用户说话时的位置。模型只能提出候选，冲突由用户最新明确表述优先解决。健康类仅保留已授权原意，不推断诊断。
- 关注事项状态为观察中、已匹配、已询问、暂缓、已完成、已撤销、过期。明确时间或条件提醒进入原 event_triggers，任务表只关联 trigger_id。对应事件的执行凭证决定是否完成。已播建议不意味着愿望达成。
- 用户纠错或删除时，撤销证据引用并标记相关摘要、偏好、候选、任务和索引无效。下一次检索先过滤失效引用，再异步清理文件和检查点。共享范围沿用[现有兴趣授权](proactive_cognition.md)，默认仅当前旅程。
- 日结先生成可离线使用的事实版，按实际路线名称和日期构造提示。深度复盘另存版本，逐条核对地点、数字、引用和媒体来源。若模型失败或日记已被用户编辑，保留现有版本，提供待合并草稿，禁止覆盖手工编辑。

### 7.3 主动聊天与结果回传

```mermaid
sequenceDiagram
    participant W as 慢脑 Worker
    participant S as 主服务
    participant G as Gatekeeper
    participant F as 快脑与 TTS
    participant H as HUD
    W->>S: 提交任务结果与可选话题
    S->>S: 核验版本、证据、授权、有效期
    S-->>H: 任务状态更新
    S->>G: 提交 P2 候选
    alt 过期、禁聊或驾驶负荷不允许
        G-->>S: 丢弃或等到有效窗口
    else 本轮胜出
        G->>F: 待表达事实和约束
        F->>F: 发音前再次核验
        F->>H: 发送音频
        H-->>S: sentence_ack
        S->>G: 更新已听记录和频率
    end
```

建议新增 `agent_topic` 和 `agent_result` 两类 P2 候选，注册到现有评分表。候选以旅程、主题、事件、时段去重。与现有 cognition_offer、风景、地标、旅行回忆和闲聊一同竞争。发车、饭点、已开启电台以及旧的明确提醒继续沿用已有许可。结果页可立即展示，主动播报可以不发生。

```json
{
  "kind": "agent_topic",
  "topic": "云海摄影",
  "evidence_refs": ["memory-18", "guide-7-p12"],
  "conditions": {"ahead_node_id": "n28", "route_revision": 12, "max_distance_km": 10},
  "valid_for_sec": 600,
  "style": "statement",
  "fact": "用户曾说想拍云海，攻略提到前方有观景点",
  "forbidden_claims": ["此刻可见云海", "此处允许停车"],
  "dedupe_key": "cloud-photo/n28/day3"
}
```

上例为示意数据。主服务补齐生成时刻、旅程作用域与过期上限。进入候选池和发音前两次复核，取所有依据中最早到期时间。当前画面触发的短暂景象与持续景观继续分别遵守 8 秒、18 秒首音频发送期限，禁止借用较长话题期限重播过时实景。禁拍、改道、过点或用户撤销后丢弃。连续急弯保持静默，禁止通过子任务或脚本绕过 Gatekeeper。

快脑只接收验证后的短事实、口吻及限制。涉及时间、距离、天气、未核实地点时优先用受控表达。第一条有效整句回执才标记该话题已送达，完整播放且实际说出问句后才启动本地反馈窗。HUD 未连接、回执缺失、重播或跨旅程晚到的回执均不能虚增已听次数。

## 8. API、消息和错误契约

### 8.1 HUD 接口

沿用 [AccessGateMiddleware 与 WebSocket 授权](../backend/app/auth.py) 和待机限制。现有访问口令可关闭，不能把“已连接 HUD”当作高权限授权。新增写操作核验来源、会话和旅程。未配置可信操作身份时，远程终端只读，正式审批需本机受信界面或已授权的副驾会话。内部 Worker RPC 与下列接口分开。

| 方法与路径 | 请求要点 | 成功与冲突行为 |
| --- | --- | --- |
| `POST /api/agent/tasks` | Idempotency-Key、类型、目标、约束、授权资料 ID | 首次 202，同键同内容返回已有任务。相同键不同内容 409 |
| `GET /api/agent/itinerary` | 当前旅程 | 返回剩余节点、版本和已确认分日安排。trip_route_days 与正式路线同事务写入 |
| `GET /api/agent/observations` | 当前旅程 | 返回可核对来源的记忆、心愿和承诺 |
| `POST /api/agent/observations/{id}` | action、可选 correction | 支持确认、纠正、忘记、静音、暂缓与完成 |
| `POST /api/agent/privacy` | X-Trip-ID、action、epoch、consent_revision | 按旅程启停自动整理或清理 |
| `GET /api/agent/tasks` | 当前旅程、状态、来源、分页游标 | 返回可见任务摘要和当前事件序号，过滤其他旅程 |
| `GET /api/agent/tasks/{id}` | 任务编号 | 返回当前 revision、状态、依据、待处理项和可用操作。无权查看返回 404 |
| `POST /api/agent/tasks/{id}/actions` | action、expected_revision、request_id、可选约束 | 支持 amend、pause、resume、cancel、retry。旧版本返回 409，重复 request_id 返回原结果 |
| `POST /api/agent/proposals/{id}/prepare` | revision、digest | 首次点击校验权限和版本，返回差异、一次性凭证和截止时间。凭证绑定当前操作者与方案，最迟随方案到期，未确认不修改行程 |
| `POST /api/agent/proposals/{id}/decision` | decision、revision、digest、request_id、批准所需的一次性凭证 | 二次点击 approve 或直接 reject。重复请求返回原决定及已有提交结果，过期或冲突返回 409 |
| `GET /api/agent/artifacts/{id}` | 授权对象 ID | 仅下载已核验成果，失效或越权时拒绝。禁止客户端传绝对路径 |
| `GET /api/agent/diagnostics` | 仅授权诊断面板 | 返回执行端、队列、预算、错误统计、沙箱与模型能力，不返回密钥和原始上下文 |

接单时，服务端从可信上下文绑定旅程与身份。客户端只提交委托内容。

```json
{
  "kind": "route_plan",
  "goal": "重新排后三天，保留湖边，尽量不走夜路",
  "constraints": {
    "days": 3,
    "required_nodes": ["node-3"],
    "fixed_stays": ["node-2"],
    "avoid_night": "prefer"
  },
  "source_refs": ["guide"]
}
```

首次返回与重连查询共用同一份任务摘要。

```json
{
  "task_id": "t-52",
  "revision": 1,
  "state": "queued",
  "step": "accepted",
  "event_seq": 105,
  "summary": "已接收后三天的行程比较",
  "actions": ["amend", "cancel"]
}
```

WebSocket 在现有连接上新增 `agent_task_changed`、`agent_proposal_ready`、`agent_artifact_ready`。每条携带活动旅程标识、epoch、task_id、revision、event_seq 和脱敏摘要。客户端按事件序号去重，断线重连后先获取当前快照再合并更新。序号可因其他旅程事件出现间隔，不能按缺号推断丢包。事件不能包含命令、原始输出或自动播放指令。

### 8.2 Worker 与主服务契约

| 操作 | 最小字段 | 执行要求 |
| --- | --- | --- |
| claim | worker_id、protocol_version、capabilities | 只分配适配当前模型、数据与沙箱能力的任务，返回租约、快照和预算 |
| heartbeat | task_id、revision、lease_token、step、usage_delta、event_key | 原子续租，按 event_key 去重用量。返回继续、暂停、取消或重取上下文 |
| request_tool | run_scope、tool_name、validated_args、call_id | 权限来自服务端。输出有界且带来源、时间和新鲜度 |
| submit_result | run_scope、result_type、payload、evidence_refs、artifact_refs、event_key | 拒绝无来源数字、已撤销权限、未知 Schema 版本及非法目标。重复写回返回同一结果 |
| finish | run_scope、outcome、error_code、checkpoint_ref | 只允许合法状态迁移。不能凭 Worker 声明把方案标为已应用 |

其中 run_scope 至少包含 task_id、revision、epoch、lease_token 和协议版本。令牌仅用于传输层与运行时，日志和持久化快照禁止记录明文。

| 错误码 | 用户可见提示 | 处理 |
| --- | --- | --- |
| `WORKER_UNAVAILABLE` | 后台分析暂不可用 | 保留已受理任务，限制队列长度，切回原有服务 |
| `MODEL_UNSUPPORTED` | 当前模型只能提供基础分析 | 改用确定性工具，必要时等网络或部分交付 |
| `NETWORK_REQUIRED` | 进度已保存，等网络恢复 | 记录缺失步骤，退避重试 |
| `STALE_CONTEXT / STALE_PROPOSAL` | 行程有变化，原方案已失效 | 禁止提交，按最新版本重新评估 |
| `EVIDENCE_MISSING` | 有几项资料还无法核实 | 标明未知项，必要时请求补充 |
| `SANDBOX_DENIED / BUDGET_EXCEEDED` | 文件处理受限，已保留可用结果 | 停止受限步骤，禁止自动扩大权限 |
| `DISK_FULL / STORE_BUSY` | 暂时无法保存进度 | 禁止声称已接收或已提交，优先保护行车记录 |
| `COMMIT_UNKNOWN` | 正在核对行程是否已更新 | 仅查询提交凭证，禁止盲重试 |

## 9. 部署、观测与迁移

### 9.1 建议配置

下列为待实现的配置名。默认保守启用顺序，先跑仿真，再由用户逐项开启。

```dotenv
SLOW_AGENT_MODE=off
SLOW_AGENT_TASKS=guide_analysis,route_plan
SLOW_AGENT_ALLOW_CLOUD=false
SLOW_AGENT_ALLOW_EXEC=false
SLOW_AGENT_MAX_LOCAL_INFLIGHT=1
SLOW_AGENT_MAX_CLOUD_INFLIGHT=1
SLOW_AGENT_LEASE_SEC=30
SLOW_AGENT_WORKSPACE_QUOTA_MB=1024
SLOW_AGENT_RETENTION_DAYS=7
```

- `off` 保持旧慢脑。 `shadow` 使用隔离副本和模拟工具，只产生评测记录，禁止对外发布、实际写业务或出声。 `active` 只接管开放的任务类型。相同来源事件在生产环境只允许一个处理者。
- 保留原 `COGNITION_ENABLED`、`COGNITION_MODEL_ENABLED` 与用户静默、兴趣共享控制。关闭主动关怀后不允许 Agent 通过新候选源重新开启。用户明确委托与自动关怀独立配置。
- 临时文件成功登记后清理，失败任务临时目录建议 24 小时内清理。终态检查点与脱敏任务详情默认保留 7 天。待确认任务不得因清理丢失。用户明确保存的成果和正式手账按业务策略保留。删除或撤销优先于普通保留期。
- Windows 启动脚本与 Linux 服务分别验证独立进程启动、停止和重启。容器部署使用单独 Worker 服务及受限内部网络，复用进程凭证与作用域，内部端口不发布到主机公网。离线包准备 Python wheel、模型、技能、前端资源和需要的沙箱镜像。缺少可选资源时自检显示降级能力。
- SQLite 检查点与业务库分开备份。回滚先停领新任务，撤销租约，核对 applying 和 reconciling，停 Worker，关闭新入口。新增表采用向后兼容迁移，禁止把旧备份直接覆盖含新轨迹和手账的主库。

### 9.2 观测与测试

主服务按 task_id、revision、step、工具名称、模型槽位、网络档位和结果码聚合。记录排队时长、首包与总耗时、模型调用数、工具失败与重试、Token、费用是否可计算、模型让位、恢复、未送达原因和二次确认结果。每个真实请求只计一次，模型适配器与业务工具不得重复上报。默认禁用外部追踪。诊断面板展示步骤事实，禁止展示隐藏推理、原始敏感提示或凭证。

三层测试均记录版本、测试配置、固定输入、匿名事件摘要和通过情况。

1. **可重复的离线回归**。用临时 SQLite、合成时钟、固定模型响应和 mock_g318 重放所有状态边。注入非法 JSON、无工具支持、重复工具回调、过期租约、时钟回拨和跨旅程访问。每轮检查副作用数量以及零外发。
2. **依赖与真实模型契约**。验证新版 MCP 与项目 MCP 2.x 的发现、调用、错误、取消和重连。用授权的合成旅行数据分别跑独立云端、继承 chat、本地 Ollama 9B 和 4B。记录结构化有效率、任务完成率、调用次数、时延及每次降级原因。未提供对应资源的项标记未测。
3. **座舱与故障演练**。先在桌面浏览器仿真，再在目标主机停稳条件下测麦克风、扬声器、AEC、GPU、磁盘和电源切换。对照无 Worker 负载基线，逐次验证打断与首句性能。实机未验收前禁止把浏览器模拟结果标记为实车通过。

### 9.3 开发与验收映射

| 批次 | 需求 | 主要实现和最小贯穿样例 | 验收与发布关口 |
| --- | --- | --- | --- |
| M1a 兼容性 | FR-05、19、21 | 隔离依赖锁、工具发现、离线启动、单次模型调用、检查点恢复 | AT-11 的无沙箱路径、AT-12、13、14。未通过的执行后端保持关闭 |
| M1b 只读委托 | FR-01–05、20–22 | 主库任务与版本、Worker、快脑委托、HUD、断电恢复。用“对比后两天的驾驶时间”贯穿 | AT-01、03、09、12、13、14。先 shadow 后小范围 active |
| M2 规划与提交 | FR-06–10 | 攻略分段、路线计算、审批、正式提交事务、重算和补发 | AT-02、04、05、06、16。未完成幂等验收前只开放只读报告 |
| M3 记忆与陪伴 | FR-11–16 | 证据与撤回、未完成事项、候选合并、播放确认、七日反馈 | AT-07、08、09、15。禁聊、高负荷和错旅程均为零违规 |
| M4 成果与复盘 | FR-17–19、22 | 受控沙箱、GPX 分析、精选素材报告、离线下载与清理 | AT-10、11、16 和全量回归。验证停用、回退及数据完整性 |

复用现有 [主动调度测试](../backend/tests/test_initiative.py)、[关怀测试](../backend/tests/test_cognition.py)、[播放与旅伴测试](../backend/tests/test_trip_companion.py)、[语音延迟测试](../backend/tests/test_voice_latency.py)、[访问控制测试](../backend/tests/test_access_gate.py)、[通用旅程测试](../backend/tests/test_universal_v4.py)和[实拍回放脚本](../scripts/bench_initiative_drive.py)。新增测试应分别覆盖任务租约、图恢复、路线提交、MCP 权限、沙箱、证据撤回和前端多端冲突。

**首个可交付版本**应让用户完成一次只读复杂委托，在后台执行时继续问答，经历网络中断与主机重启后仍能取回有证据的结果。此后再按批次开放正式写入、主动陪伴与命令执行。
