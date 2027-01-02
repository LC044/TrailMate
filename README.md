# TrailMate V4（通用自驾 AI 具身数字人旅伴与全量足迹手账系统）

[![License: MIT](https://img.shields.io/badge/License-MIT-emerald.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-blue.svg)](backend/pyproject.toml)
[![Vue 3 + TypeScript](https://img.shields.io/badge/Frontend-Vue%203%20%2B%20Live2D%20%2B%20Offline%20Map-purple.svg)](frontend/package.json)
[![Offline First](https://img.shields.io/badge/Zero%20External%20CDN-100%25%20Offline%20Ready-amber.svg)](#核心特性)

**TrailMate** 是一套**不限路线、支持多旅程建档与途中口头实时改道**的车载具身 AI 数字人旅伴与全量足迹手账系统，面向「车载边缘主机 / 桌面主机 + 副驾平板 / 浏览器全屏 OLED Web HUD」双屏运行。内置川藏南线 G318、青甘大环线、新疆独库伊犁、海南环岛等模板，也支持导入自己的 `.md/.txt` 攻略并随时口头改行程；同时作为大容量行车黑匣子，连续记录高密 GPS 足迹与静默延时底片，自动聚合每日事件时间轴并提供全屏足迹数据看板。

## 旅伴委托与慢脑

使用 `.\start_trailmate.ps1 -SlowAgent` 启动后，在 **手账 → 旅伴委托** 中比较攻略、核对多日路线、整理记忆和下载旅行报告。也可以说“帮我分析明后天的行程”，稍后问“任务进度”。正式改道需要在面板核对后再次确认。云端分析、地图查询和隔离脚本分别授权。

明确的短指令由本地直接处理，例如“安静十分钟”“十五分钟后提醒我喝水”“记一笔加油三百元”“今天开了多少公里”。闲聊不附带工具清单，涉及工具时每轮最多提供六项相关工具。

启用慢脑后，可在行车途中使用以下委托。已自定义 `SLOW_AGENT_TASKS` 的用户需在列表中加入 `quick_lookup` 才能使用途中查询。

| 说法 | 处理方式 |
| --- | --- |
| 附近十公里有加油站吗 | 先应答，独立查询本地路书，距离按直线估算。查询从接单起两分钟内有效 |
| 帮我用地图查附近酒店 | 本次可向地图服务发送位置。普通查询默认只查本地，余房、价格和停车条件需另行核实 |
| 帮我规划三天行程，每天最多开五小时 | 后台分析现有路线。说“行程分析补充第二晚酒店别动”可更新要求，缺少可验证的住宿节点时在手账中补全 |
| 任务进度、暂停行程分析、继续行程分析、取消途中查询 | 多个任务匹配时先澄清。已取消、已过期或被改口替代的查询不再主动播报 |

慢脑默认关闭。使用云端分析还需设置 `SLOW_AGENT_ALLOW_CLOUD=true`，为 `background` 选择云端连接，并在面板勾选本次授权或说“请用云端帮我分析攻略”。只有 L1 使用授权云端，L2 和 L3 回到本地。语音补充条件后新版本默认本地处理。途中查询不调用大模型，天气和地图联网需要单独授权。结果会显示在 HUD，语音由现有播报调度选择时机，收到播放回执后才记为已播。

安装、模型配置、隐私与复测请见[慢脑运行指南](agent_worker/README.md)。另见[需求与验收](docs/slow_brain_agent_requirements.md)及[技术设计](docs/slow_brain_agent_design.md)。

## NAS 连接 Windows 显卡主机

在显卡主机安装好项目的 CosyVoice3 环境和 Ollama 模型后，可在 Windows 当前用户的启动文件夹放置快捷方式。目标程序为项目下的 `data\models\cosyvoice_engine\.venv\Scripts\pythonw.exe`，参数为 `"项目绝对路径\scripts\start_gpu_services.py" --nas NAS局域网IPv4地址`。需让 Ollama 随登录启动。助手默认每三分钟检查并预热 `qwen3.5:9b`，可用 `--model` 指定其他模型。显存会保持占用。删除快捷方式后下次登录不再启动。

助手启动的 CosyVoice 只接受本机与所指定 NAS 的访问。在 NAS 语音设置中填写 `http://显卡主机地址:9880/tts`，系统优先读取 `/tts_stream` 分片，对只支持旧接口的服务回退到 `/tts`。对话模型使用该主机的 Ollama 连接，后台与离线槽可独立设置。启动日志在 `data/gpu-service/`。

## 核心特性

- **通用多旅程与口头动态改道**：多旅程隔离 + 一键模板；途中直接说*“接下来不去理塘了，先拐去塔公草原”*，AI 自动重算里程与前方路书（`update_trip_itinerary`）并写入 `[🗺️ 动态改道]` 锚点；支持自定义人设、外部攻略按路段检索、正式发车“重置 Day 1”以及自然日自动跨天结算。
- **5 任务弹性 LLM 路由 + 后台视觉观察哨（Vision Scout）**：`chat / vision / background / offline / scout` 五槽独立绑定任意 OpenAI `/v1` 兼容接口或本机 Ollama，按 **L1 满血云端 / L2 百字节弱网 / L3 纯离线** 三级自适应。任务 5 默认用本机免费的 `qwen3.5:9b / 4b`，结合车速与航向实现：直道跟慢车吐槽（只提醒看清对向无车直道再超，绝不指挥盲超）、超车 `[BEFORE | AFTER]` 双帧夸赞、3 秒急刹看图关怀、急弯出弯夸赞与定时看景找话题。
- **双层时空记忆与大硬盘黑匣子**：自适应高密 GPS（弯道 1s / 巡航 2.5s / 停车 3min 休眠）+ 零 Token 静默 1080p GPS-EXIF 延时底片；每日去噪事件时间轴（3 分钟同话题聚合），支持原话 + 照片回溯（`recall_timeline_moment`）、语音随口记账与剩余续航预警、手机/运动相机照片按时间戳回填轨迹、FFmpeg 合成 HUD 水印延时 `.mp4`，以及一键导出 `.zip`（Markdown 手账 + 朋友圈文案 + 时间轴 + 花费账单 + 照片/原声 + `gps_track.gpx`）。
- **日常驾驶**首次启动和未选模板的新旅程默认自由巡航。已有旅程会继续使用上次的计划。巡航按当前位置显示地点、日落时间和附近补给，已知禁拍区独立于路线生效。行驶达到 5 km/h 后开始记录，确认停车后结束本次行驶，等红灯不会单独分段。看板可按自然日查看各次行驶。
- **常去地点和生活习惯**按旅程在本地统计近 90 天的确认停车记录。仿真和实车分开，约 100 米内归为一处，30 分钟内的重复记录合并。至少在 3 个不同日期到访才列为常去地点。某时段或明确说过的活动至少出现 3 天且占比达到 60% 才作为规律。不会根据地址猜测家、单位或到店消费。设置 `DAILY_MEMORY_ENABLED=false` 可关闭习惯分析和新增到访关联，既有停车事件和驾驶统计保留。
- **日常陪伴**自由巡航时，旅伴会在出发或停车后重新上路时提及熟悉的出发时段、回访或当天已走过的路。可以问“我常去哪”“这里来过几次”“我平时几点出门”“我常在这里做什么”或“近七天开了几趟”。巡航卡片显示今天的行驶段数、里程和时长，打开看板全程总览可查看近七天的里程图和常去地点。
- **临时目的地**在「座舱设置中心 → 旅程与路线」设置，或说“先去附近的加油站”。显示的是直线距离，不提供逐路口导航。进入约 100 米范围并以低于 2 km/h 的速度持续 15 秒，定位有效时自动恢复原行程，也可以说“取消临时目的地”。原多日路书保留。
- **在线位置查询**在 L1 网络下，系统会按移动距离和时间间隔将当前位置发送给已配置的天气服务和高德地图，用于当地天气、地点、周边补给、临时目的地及地点提醒。设置 `EVENT_PLACES_ONLINE=false` 可关闭上述在线查询及事件地点在线补全，离线仍可使用本地地点、路书和天光计算。
- **事件地点与找车**：停车、行驶、打卡和主动提醒等事件按发生时的定位记录地点。副驾日记可查看最近停车点，也可以问“车停在哪”。系统先查本旅程的地点缓存、离线路书、沿途补给点和本地行政区。配置 `AMAP_WEB_KEY` 后，默认在 L1 网络下将当前旅程待补全事件的坐标（含历史事件）发往高德逆地理编码接口，补全地址和 100 米内的附近地点。设置 `EVENT_PLACES_ONLINE=false` 可关闭这项在线查询。附近地点仅供定位参考，不代表实际到店。
- **离线数字人 HUD 与全屏看板**：零外部 CDN，默认 OLED 防眩光暗黑主题（`#090A0F`）。左侧 42 款 Live2D 角色与 MOSS 550W 形态，WebAudio 0ms 驱动口型；右侧四模式切换：`🧭 领航仪表 / 🗺️ 实时足迹 / ⏱️ 事件时间轴 / 📸 影像·账本`；内置离线中国地理底图，有网时缓存高德真实公路折线（GCJ-02 → WGS-84 纠偏）与 ETA；另设独立全屏《📊 全景旅途数据与足迹看板》。
- **车规级免提语音**：三层防回声（WebRTC AEC3 环回 + 瞬态压音 + 声纹/文本过滤）；主驾持续发声 >250ms 时在 <50ms 内本地打断，两分钟内可说“接着刚才的讲”续播。**语音识别位置**可选主机端（默认 SenseVoice）或浏览器端（本地 ONNX，首次约 239 MB；关闭声纹锁与唤醒词时只上传文字，不附原声）；**免提对话对象**分独驾（默认）/ 多人（先叫名字，听完提问后 12 秒内可简答）/ 安静驾驶（每次点名）三档；支持离线唤醒词与主驾声纹锁。
- **表情状态与语音换装**：在 **角色·声音 → 表情状态** 中切换开心、温柔、调皮、严肃、乖巧、冷酷、害羞、忧伤，形象、声音、性格联动切换；也可口头说“表情状态，调皮”或“表情状态选择”后 20 秒内回答；说“恢复自动表情”还原。

- **2D / 3D 切换** 在 **角色·声音 → 副驾形象** 选择 2D 或 3D，也可以直接点选 3D 形象库中的头像。手机竖屏先进入「对话」。浏览器会记住上次的选择，切换模式保留当前声线、性格和 2D 角色。3D 支持口型、表情、视线跟随和轻触打断。除旅行搭档外，还有四款[本地 VRoid 模型](frontend/public/models/vrm/README.md)和薇薇的星愿造型。WebGL 2 不可用时自动切回 2D。

- **对话动作** 3D 旅伴会在问好和告别时挥手，说话时随语气做小动作。说「转个圈」「走两步给我看看」可触发全身动作，结束后镜头自动回到半身。打断播报或进入高负荷驾驶状态时会取消动作。2D 角色使用各自已有的问候和招牌动作。

### 架构

```mermaid
flowchart LR
    subgraph Perception["端侧具身感知"]
        MIC["免提麦 / 领夹麦\nWebRTC AEC3 + VAD + 声纹锁"]
        GPS["北斗 GPS / 串口 / 仿真器"]
        CAM["UVC 车窗相机阵列 (5s 热重连)"]
    end

    subgraph Core["主控内核 (FastAPI + WebSocket)"]
        BRAIN["多旅程与口头改道 · 实体人设/攻略检索\n5 任务 LLM 路由 · 后台视觉观察哨\n黑匣子归档 · 每日事件时间轴 · 四层跨天记忆"]
    end

    subgraph HUD["副驾离线大屏 (OLED #090A0F)"]
        AVATAR["Live2D / Three.js 数字人 + Web Audio 口型"]
        MODES["领航仪表 | 实时足迹 | 事件时间轴 | 影像·账本\n全屏数据看板 + 离线矢量地图"]
    end

    MIC --> BRAIN
    GPS --> BRAIN
    CAM --> BRAIN
    BRAIN --> AVATAR
    BRAIN --> MODES
```

## 快速开始

**环境要求**：Python 3.11+（推荐 [uv](https://docs.astral.sh/uv/)）、Node.js 18+（仅构建前端需要）、Windows 10/11（内置 PowerShell 脚本，源码跨平台兼容）。

### 1. 一键构建并启动

无需物理 GPS、摄像头或云端 API Key：

```powershell
git clone https://github.com/LC044/TrailMate.git
cd TrailMate
.\start_trailmate.ps1
```

端口可用环境变量 `TRAILMATE_PORT` / `TRAILMATE_HTTPS_PORT` 指定，默认分别为 `8000` 和 `8443`。

启动后打开 `http://127.0.0.1:8000`（副驾平板局域网访问 `https://<主机局域网IP>:8443`）：

- 顶栏 **「Day 1 · 起点➔终点」** / **「⚙️ 设置 · 自检」**：新建/切换路线、导入攻略、设置归档目录、发车初始化，以及配置并测速 5 任务模型路由；
- 右侧顶栏切换 **领航仪表 / 实时足迹 / 事件时间轴 / 影像手账墙**，或进入 **📊 数据看板**；
- 底部 **「仿真」** 抽屉：无车一键体验跟慢车吐槽、超车双帧夸赞、急刹关怀、视觉巡检与 L1/L2/L3 断网接管。

**停机与恢复**：**设置 → 停机**，6 秒内再次点击确认；主控保存停车状态并停止语音、GPS、摄像头与后台任务。在停机页点击 **启动座舱** 即可恢复，其他在线屏幕自动跟随；保留启动窗口或 Docker 容器即可随时启动。未配置 `ACCESS_PASSWORD` 时仅允许主机通过 `127.0.0.1` / `localhost` 操作，平板与 Docker 部署请先配置访问密码。

#### 查看大模型用量

打开 **座舱设置中心 → 大模型与连接 → 大模型用量统计**，选择近 24 小时、近 7 天、近 30 天或全部时间。展开可查看各模型和任务的汇总、最近 20 次调用，点击「刷新」获取最新记录。

- 每次实际推理请求单独计数，包括连接测试、重试、工具调用后的再次生成和离线模型兜底。纯本地规则应答、网络探测和拉取模型列表不计入。
- Token 按服务返回的数据汇总。缺失字段显示为「—」，流式请求提前中断时可能收不到最终用量。缓存和推理明细不额外加到总量中。输入缓存命中率按可计算的命中 Token 总数除以对应的命中与未命中 Token 总数计算。
- 记录从升级后开始，跨旅程保存在本机 `data/roadtrip.db` 的 `llm_usage` 表。记录包含模型名、服务主机名、任务、路由、时间、耗时、状态和用量，不含对话、图片、密钥或原始错误信息。
- 可通过 `GET /api/llm/usage?days=7&limit=20` 读取汇总、分组和最近记录。`days` 为滚动天数（1–365，0 表示全部），`limit` 仅限制最近记录条数（0–200）。

### 2. 拉取本地免费模型（离线存活 + 0 账单视觉观察哨）

```powershell
Copy-Item .env.example .env

# 默认拉取 Ollama qwen3.5:9b 与 sherpa-onnx 全套离线 ASR/TTS/降噪/声纹模型
# 16GB 内存车载主机可先设: $env:OLLAMA_MODEL="qwen3.5:4b"
.\scripts\setup_local_models.ps1

# 8 大软硬件模块命令行体检
uv run --project .\backend python .\scripts\hardware_check.py
```

### 3. Docker / 飞牛 NAS 部署

推送 `main` 分支或 `v*` 标签会由 GitHub Actions 自动测试并发布镜像至 `ghcr.io/lc044/trailmate:latest`（内置离线前端、FFmpeg 水印合成与局域网 HTTPS 自动证书）。

```bash
# 使用 docker-compose.yml 启动（自动持久化 ./data 并打通宿主机 Ollama :11434）
HOST_LAN_IP=192.168.1.110 docker compose up -d

# （可选）按需在容器持久化卷内拉取 sherpa-onnx 离线语音模型
docker exec -it trailmate bash /app/scripts/setup_local_models.sh
```

- 桌面浏览器：`http://<NAS局域网IP>:8000`
- 副驾平板：`https://<NAS局域网IP>:8443/?autogps=1`
- 更新：保留 `./data:/app/data` 挂载，执行 `docker compose pull && docker compose up -d`。

### 定位模式

在 **座舱设置中心 → 发车自检 → 定位模式** 切换，实时同步到所有已连接屏幕：

- **真实模式（默认）**：只接收手机、平板或 USB 的有效定位，无信号时显示等待并暂停写入轨迹。
- **仿真模式**：仅回放仿真路线，适合桌面联调。
- **自动模式**：首次收到真实定位前播放仿真路线，接管后若断流则保留最后位置并标记过期。

首次启动可用 `GPS_MODE=real|simulation|auto` 指定默认值；面板设置保存于 `data/trips/gps_mode.json`，优先于环境变量（独立于摄像头和语音使用的 `RUN_MODE`）。

### 数据库与升级

本地与 Docker 均使用 `data/roadtrip.db`，首次启动创建空白旅程库并载入内置路书（旧版数据库不会自动导入）。升级启动前自动迁移并将快照写入 `data/backups/`，备份失败则停止升级，迁移失败整批回滚。恢复时先停止所有访问数据库的进程，移走当前库及同名的 `-wal` / `-shm` 文件，再将快照复制为 `roadtrip.db`。开发时在 [backend/app/migrations/](backend/app/migrations/) 追加连续编号的 SQL 文件（如 `0003_trip_labels.sql`），已发布文件名称与内容不可变更；也可运行 `python scripts/migrate_database.py` 单独升级。

## 自动化测试

```powershell
uv run --project .\backend pytest .\backend\tests -v
```

端到端测试覆盖多旅程隔离与动态改道、高密 GPS 与延时归档、事件时间轴与 ZIP/GPX 导出、Vision Scout 双帧超车核验、三层防回声打断与 5 任务路由等。语音前端回归：在 `frontend` 运行 `npm run dev`，打开 `/tests/voice.html` 点击 **Run voice regression**（生产构建不含测试页）。

## 文档与目录

- [AGENTS.md](AGENTS.md) — 行车安全、零外部 CDN、零阻塞弹窗与视觉观察哨开发红线
- [docs/system_architecture.md](docs/system_architecture.md) — V4 通用自驾具身旅伴系统架构书
- [docs/universal_roadtrip_requirements.md](docs/universal_roadtrip_requirements.md) — 六大功能模块需求与验收规格
- [docs/cabin_checklist.md](docs/cabin_checklist.md) — 车载边缘主机与副驾平板无损装车部署指南

```text
TrailMate/
├── backend/
│   ├── app/                # 音频/声纹、快慢脑与 5 任务路由、视觉观察哨、记忆与时间轴、旅程与黑匣子、传感器、TTS、MCP
│   └── tests/              # 端到端自动化测试
├── frontend/               # Vue 3 离线 HUD：Live2D 数字人、四模式面板、离线矢量足迹地图、全屏看板
├── docs/                   # 系统架构书、需求规格书与装车部署指南
├── scripts/                # 数据库迁移、本地离线模型拉取与硬件自检
├── .env.example            # 模型路由与车载外设环境变量模板
└── start_trailmate.ps1     # 一键初始化数据库、编译前端并启动 HTTP/HTTPS 服务
```

## 隐私与许可

- **本地隔离**：`.env`、`data/trips/`（模型路由密钥、主驾声纹向量、GPS 日志、实拍与延时照片）及 `data/certs/` 均已由 [`.gitignore`](.gitignore) 隔离，仅存储于本地磁盘。
- **第三方资源**：内置示例 Live2D 运行时与角色模型遵循各自官方 Free Material / SDK 许可条款（官方示例 Ren/Rice、AzurLane-Live2D、imuncle/live2d、Linaqruf/kurisu-04、hhjk21/Firefly-Companion-AI-、HoshiKurea/live2d_modules 等），仅供个人学习与非商业演示；可运行 `scripts/fetch_live2d_models.ps1` 一键补齐或重新拉取。
- **License**：核心源码基于 [MIT License](LICENSE) 开源。
