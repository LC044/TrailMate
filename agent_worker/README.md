# TrailMate 旅伴委托

## 启动和回退

在仓库根目录执行下列命令。已有主服务环境和前端时，Windows 可直接执行最后一行。首次安装需要联网，完成后保留独立的虚拟环境、Ollama 模型和本地语音资源。

```powershell
uv sync --directory agent_worker --frozen --python 3.12
agent_worker/.venv/Scripts/python.exe -I -X utf8 agent_worker/runner.py --shadow
Push-Location frontend
npm ci
npm run build
Pop-Location
.\start_trailmate.ps1 -SlowAgent
```

常驻部署在根目录的 `.env` 设置 `SLOW_AGENT_MODE=active`。默认 `off`，无需 Worker 即可使用基础功能。设置 `shadow` 并重启主机可用模拟模型和模拟工具在临时目录做一次真实图运行、引用检查和恢复自检。这个模式不调用云端，不回放真实旅程。使用启动参数 `-SlowAgent` 会在该次启动覆盖模式为 active。停用时移除该参数并将模式改回 off，重启后可查询已有结果，保留已生效路线。

打开 **手账 → 旅伴委托**。主机浏览器使用 `http://127.0.0.1:8000`，端口以实际部署为准。副驾平板需要配置 `ACCESS_PASSWORD` 并登录才能提交、清理或确认。未启用访问密码时，同网段设备可以读取旅程，请在可信网络使用。反向代理部署要保留浏览器 Host、协议与真实客户端地址，只信任受控代理。不要把无密码服务暴露到公网。

## 试用

1. 说“帮我对比攻略里明后天的车程”。继续问“任务进度”，或者说“暂停委托”“继续委托”“取消刚才的委托”。可以指定“攻略分析进度”“暂停行程分析”“取消旅行报告”。同类委托有多项时，在停车后到面板选择。语音委托和语音追加要求使用本地模型。补充要求会保留旧条件。原委托已允许云端分析时，面板会再次询问是否连同补充要求一起发送。
2. 在攻略分析中选择至多四份 UTF-8 的 Markdown 或 TXT 文件，每份最多 240 KB。临时副本随委托保留。展开引用核对原文、版本和段落。长文按关键词抽取，未覆盖的段落不能据此排除风险。
3. 在行程规划中填写天数、出发和抵达时间，展开限制选择必去点、停留、驾驶上限和从首晚开始的连续固定住宿。已有节点全部保留，已走路段锁定。需要新的地点时先用现有行程编辑功能添加。需要天黑前抵达时请明确填写当地截止时间。
4. 仅在同意向高德发送节点后勾选道路查询。L1、有效地图密钥和完整道路耗时是核验重排的条件。缺少任一项只展示草稿。核对原路线、建议路线与分日路段后，点击“核对改道方案”，90 秒内再点击“确认应用新路线”。方案最长保留 30 分钟，行程或授权变化会使旧确认失效。正式确认的分日安排独立保留在旅程中，委托清理后仍可查阅，重新发车或改道时清除。
5. 说“晚上帮我选照片”，当天 19 点后有定位且停车时处理。当天没有合规可用底片会标注缺口。也可主动生成今日复盘或旅行报告，分别授权照片副本、对话摘录及模型建议。报告为独立 ZIP，包含 report.txt、facts.json、manifest.json 以及选中的照片副本。原始轨迹和完整照片仍通过原有手账导出。
6. 在“旅伴记忆与约定”中查看来源、确认心愿、暂缓、纠正、静音和忘记。忘记一轮会撤回由该轮派生的记录及相关报告，独立登记的晚间选片可以单独取消。隐私面板可关闭本旅程自动整理或清理本旅程的委托数据。清理保留原对话、照片、手账以及已经生效的路线。

## 收到结果后

打开任务可以查看资料依据、未核实项、执行情况和播放回执。用户直接委托的攻略、行程、复盘和报告在结果产生后的 20 分钟内有机会获得一次简短语音提示。旅伴使用本地固定短句，只说明结果类型和是否需要核对。屏幕未解锁、正在收音、处在静默或高负荷状态时，完整结果仍可在手账查看。提示使用普通 P2 优先级，收到有效的整句播放回执后才登记已播报。播放回执不具有改道授权效力。

## 部署与资源

| 配置 | 默认与作用 |
| --- | --- |
| SLOW_AGENT_TASKS | 允许的任务类型，见根目录 .env.example。按逗号分隔 |
| SLOW_AGENT_ALLOW_CLOUD | 默认 false。打开后仍须每次在面板勾选。仅 L1 使用既有 background 路由，允许选择 DeepSeek 等兼容服务。L2 和 L3 使用本地 offline 模型 |
| SLOW_AGENT_ALLOW_EXEC | 默认 false。只允许固定 Python 程序复核 GPX。Compose 强制关闭，不挂载宿主 Docker socket |
| SLOW_AGENT_LEASE_SEC | 默认 30 秒。中断后旧进程的租约失效，旧结果不能提交 |
| SLOW_AGENT_WORKSPACE_QUOTA_MB | 默认 1024。工作区达到上限后暂停领取新任务，清理后恢复 |
| SLOW_AGENT_RETENTION_DAYS | 默认 7 天。针对终态任务和报告。长期记忆、待跟进事项由旅程隐私设置管理 |

启用隔离 GPX 复核前在主机安装并启动 Docker，预先执行以下命令。运行时禁止主动拉取镜像。镜像缺失、Docker 停用、复核超时或结果不一致时保留本地事实报告并说明缺口。没有开放模型自选命令、宿主 shell 或 FFmpeg。

```powershell
docker pull python@sha256:3ed2b2d6f92e4b4fce1ae0ea0e6759f05799626387ec288962e947565ab7d3dc
```

每趟旅程最多同时保留 64 项未结束委托。已有 16 项待处理时暂停新增自动整理，给用户直接委托预留位置。每个修订独立限制模型和工具调用次数，抢占后恢复沿用原预算。模型返回 Token 数时按实际用量扣减，没有返回时显示未知。新建修订会重新分配预算。

工作区位于 `data/agent`。主库保存委托与版本、授权、审批、结果索引和清理队列。修改 `track.py` 后需重新审查脚本、校验换行归一后的摘要并更新 `sandbox.py`。容器没有网络和宿主挂载，仅从标准输入读取 GPX。工作进程使用 Deep Agents 0.7.56 与 LangGraph 1.3.6，依赖锁定在本目录 uv.lock。主进程通过仅回环可达的临时 MCP 服务提供任务快照，密钥通过进程私有管道传递，不进入图状态。

## 复测

测试覆盖、实测结果和上车前检查项见[验收记录](VALIDATION.md)。

在仓库根目录使用下列命令。先在本机准备好 Ollama 的 qwen3.5:9b、qwen3.5:4b 和 GPX 镜像。LIVE 与 MATRIX 使用合成数据并会产生实际模型费用，读取已有 LLM_BG 配置。性能测试建议单独运行，避免其他推理任务影响基线。

```powershell
$env:RUN_AGENT_LOCAL='1'
$env:RUN_AGENT_LIVE='1'
$env:RUN_AGENT_MATRIX='1'
$env:RUN_AGENT_DOCKER='1'
$env:TRAILMATE_TEST_QWEN='qwen3.5:9b'
$env:TRAILMATE_EVAL_MODEL='qwen3.5:9b'
backend/.venv/Scripts/python.exe -X utf8 -m pytest backend/tests -q -rs
$env:RUN_AGENT_BENCH='1'
backend/.venv/Scripts/python.exe -X utf8 -m pytest backend/tests/test_agent_benchmark.py -q -s
```

桌面界面回放可运行 `backend/.venv/Scripts/python.exe -X utf8 scripts/agent_hud_fixture.py`，打开 `http://127.0.0.1:18974/`。该进程使用临时数据库、离线模型、模拟旅程和构建好的前端，不采集车内音视频。使用 Ctrl+C 退出。附加参数 `--demo-road-times` 可切换为甲、乙、丙、丁四个虚构地点，每段仿真车程固定为 77 分钟。设置两天、首晚固定丙，要求交换乙丙，确认后应看到两天分别驾驶 77 和 154 分钟。

使用 `backend/.venv/Scripts/python.exe -X utf8 scripts/verify_worker_linux.py` 可以在一次性 Linux 容器中按锁文件安装并运行 shadow 自检。仅挂载 Worker 程序与技能的临时副本。此检查需要 Docker 和访问 Python 软件包仓库的网络。
