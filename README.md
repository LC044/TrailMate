# TrailMate V4（通用自驾 AI 具身数字人旅伴与全量足迹手账系统）

[![License: MIT](https://img.shields.io/badge/License-MIT-emerald.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-blue.svg)](backend/pyproject.toml)
[![Vue 3 + TypeScript](https://img.shields.io/badge/Frontend-Vue%203%20%2B%20Live2D%20%2B%20Offline%20Map-purple.svg)](frontend/package.json)
[![Offline First](https://img.shields.io/badge/Zero%20External%20CDN-100%25%20Offline%20Ready-amber.svg)](#架构与核心特性)

**TrailMate** 是一套**不限路线、支持多旅程独立建档与行车途中口头实时改道**的**车载云边协同具身 AI 数字人旅伴与全量足迹手账系统**。

项目起源于川藏南线 G318 高原长途自驾需求，现已全面升级为**通用自驾陪伴底座**：无论是川藏线、青甘大环线、新疆独库/伊犁、海南环岛还是周末短途自驾，均可**一键套用模板、导入你自己的 Markdown 避坑攻略、或直接在开车途中对 AI 口头说“接下来改去哪”动态重排行程**；底层同时作为大容量硬盘行车黑匣子，连续记录高密 GPS 足迹与静默延时底片，自动聚合每日事件时间轴并提供独立全屏足迹数据看板。

---

## 架构与核心特性

```mermaid
flowchart LR
    subgraph Perception["端侧具身感知与三层防回声"]
        MIC["浏览器免提麦 / 领夹麦\nWebRTC AEC3 + 压音判别\nSilero/TEN-VAD + GTCRN降噪 + 3D-Speaker声纹锁"]
        GPS["平板/手机直推北斗GPS / USB串口\n或桌面多场景仿真器"]
        CAM["多视角 UVC 车窗微摄阵列 (5s热重连)\nt=0ms 开口瞬间预锁帧 (OnsetLatch)"]
    end

    subgraph Core["TrailMate V4 主控内核 (FastAPI + WebSocket)"]
        TRIP["多旅程档案 + 口头动态改路线\n自定义人设 & 外部 .md 攻略段落检索"]
        ARCH[("大硬盘黑匣子归档\n1s弯道/2.5s巡航高密GPS + 0 Token静默延时底片")]
        MEM[("每日事件时间轴 + 四层跨天记忆\n3分钟同话题聚合 / 原话+底片精准回溯 / 自然日自动跨天")]
        SCOUT["后台视觉观察哨 (Vision Scout)\n跟慢车吐槽 / 超车前后双帧核验 / 急刹关怀 / 定时看景"]
        ROUTER["通用 5 任务省钱 LLM 路由器\nL1 满血云端 / L2 百字节弱网 / L3 纯离线 Ollama qwen3.5"]
    end

    subgraph HUD["副驾零外部 CDN 防眩光大屏 (OLED #090A0F)"]
        AVATAR["左屏 44%: 42款Live2D数字人 / MOSS 550W\nWebAudio 0ms 五元音口型驱动"]
        MODES["右屏 56% 四模式自由切换:\n🧭 领航仪表 | 🗺️ 实时足迹 | ⏱️ 事件时间轴 | 📸 影像手账墙"]
        DASH["📊 独立全屏《全景旅途数据与足迹看板》\n离线矢量地图 + 海拔车速联动剖面 + 原话检查器 + ZIP/GPX导出"]
    end

    MIC --> ROUTER
    MIC --> CAM
    GPS --> ARCH
    CAM --> ARCH
    CAM --> SCOUT
    TRIP <--> ROUTER
    SCOUT <--> ROUTER
    SCOUT --> MEM
    ROUTER <--> MEM
    ROUTER --> AVATAR
    MEM --> MODES
    ARCH --> DASH
    MEM --> DASH
```

### 1. 通用多旅程管理、口头动态改道与外部攻略导入
- **多旅程隔离与一键模板**：支持创建、切换多个独立自驾旅程（内置 **川藏南线 G318、青甘大环线、新疆独库伊犁、海南环岛** 4 套模板，亦支持任意自定义起终点与座驾车型），右侧仪表动态展示 **`距[当前终点] km`**。
- **途中口头实时改路线（`update_trip_itinerary`）**：无需靠边手点设置，直接对副驾说*“接下来不去理塘了，先拐去塔公草原和丹巴再去四姑娘山”*，AI 自动融合离线地标字典与高德地理编码重算里程与前方路书卡片，并在时间轴打下 `[🗺️ 动态改道]` 锚点。
- **自定义人设与 `.md / .txt` 攻略库导入**：支持在设置面板粘贴或直接上传本地攻略文档，对话时自动按当前所在路段与提问检索相关攻略段落注入上下文。
- **正式发车初始化与自然日自动跨天**：提供无弹窗二次确认 **「🧹 清空当前旅程测试脏数据（重置 Day 1）」**（100% 保留已录声纹与 API Key）；开启自动跨天后，每天首次通电自动结算昨日《Day N 共同经历编年史》并切入新一天。

### 2. 通用 5 任务省钱大模型路由 + 后台视觉观察哨（`Vision Scout`）
- **无厂商绑定的 5 槽位弹性混搭**：兼容任意 OpenAI `/v1` 接口（阿里百炼千问、火山豆包、硅基流动、智谱 GLM、DeepSeek、Gemini、OpenRouter 及本机 `Ollama`），按 **`chat`（高频对话/工具） / `vision`（主动拍照看图） / `background`（后台提炼与编年史） / `offline`（L3 断网保底） / `scout`（后台视觉观察哨）** 独立分配模型并支持单槽一键测速。
- **车速动力学 + 本地免费视觉观察哨联动**：任务 5 默认绑定本机免费 `Ollama qwen3.5:9b / 4b`（0 云端账单），结合车速与航向曲线实现：
  - **🐢 直道跟慢车压速吐槽**：识别正前方慢速大车共情吐槽（严守行车安全红线：提醒看清对向无车直道再超，绝不指挥盲超）；
  - **🚀 超车完成 `[BEFORE | AFTER]` 双帧夸赞**：提速突破后自动拼接超车前后对比图核验车道开阔度，主动热血夸赞并记入事件时间轴；
  - **🛑 3 秒急刹看图关怀 / 🔄 连续急弯出弯 5 秒夸赞 / 👀 低频直方图变化初筛看景找话题**（趣味度 `≥ 8/10` 才开口），并提供主动度三档调节与口头设定条件提醒（按延时/时刻/距某地公里数/海拔触发）。

### 3. 双层时空记忆：大硬盘黑匣子 + 每日去噪事件时间轴
- **大容量硬盘黑匣子归档（`BlackboxArchiver`）**：支持自定义移动 SSD 归档路径并实时监控剩余 GB；提供 **自适应高密 GPS 落盘**（航向偏转 `≥10°` 自动 `1s` 弯道加密、巡航默认 `2.5s`、连续停车满 `3min` 自动休眠）与 **零 Token 静默 1080p GPS-EXIF 延时拍照流**。
- **每日事件时间轴与 AI 时刻回溯（`TimelineService`）**：自动过滤“嗯/好的/静音”等短碎词，将 `3 分钟` 内同话题对话聚合为单个时间轴节点并自动绑定当刻车窗照片；问 AI *“上午十点那会儿咱聊了啥、拍到了啥”* 时，自动通过 `recall_timeline_moment` 捞出逐字原始对话并将存档照片重新喂给多模态模型查看。
- **在线编辑、语音随口记账、外部大片对齐与一键 `.zip / .mp4` 导出**：
  - **💰 语音/触屏随口记账与动态剩余续航防抛锚**：开车直接口头说*“记一下刚加了 320 块钱 92 号油，表显还能跑 560 公里”*自动入账并随实测行驶里程实时扣减剩余续航；当续航偏低或不足以支撑到前方最近补给站时自动触发 `P1` 语音防抛锚预警；
  - **📷 手机 / 大疆运动相机 / 微单大片批量导入**：无 EXIF GPS 的相机照片自动按拍摄时间戳匹配黑匣子 `telemetry_logs` 卫星轨迹反填经纬度与海拔，并自动插入当日事件时间轴；
  - **🎬 FFmpeg 一键合成 HUD 水印延时大片（`.mp4`）**：将静默延时底片一键压制为带海拔/车速/地标 OLED 水印的 720p H.264 MP4 视频（在线即播即下）；
  - **📦 一键 `.zip` 完整归档包下载**：包含 `旅途手账.md`、`朋友圈文案速览.txt`、`每日事件时间轴.md`、`旅途花费账单.md / .csv`、`photos/`、`voices/` 与标准 `gps_track.gpx`。

### 4. 数字人右侧四模式面板 + 独立全屏《📊 全景旅途数据与足迹看板》
- **右侧四模式同屏切换**：在保持左侧数字人（42 款男女 Live2D 角色 + 《流浪地球》MOSS 550W 形态）实时免提语音陪伴的同时，右侧可一键切换 **`🧭 领航仪表` / `🗺️ 实时足迹` / `⏱️ 事件时间轴` / `📸 影像·账本`**。
- **100% 离线中国地理底图 + 高德真实公路导航线本地缓存**：内置纯本地离线中国自驾省界轮廓、高原湖泊江河与八大自驾国高速走廊（零外部 CDN），并在有网时自动抓取并经 `GCJ-02 -> WGS-84` 纠偏缓存高德真实公路弯道折线、精确公路里程与预计车程（ETA），断网进无人区依然完整渲染真实公路曲线。

### 表情状态与语音换装

在 **角色·声音 → 表情状态** 选择开心、温柔、调皮、严肃、乖巧、冷酷、害羞或忧伤。每个选项会一起切换形象、声音和性格。也可以直接说“表情状态，调皮”，或说“表情状态选择”，在 20 秒内回答“温柔”。高驾驶负荷时不朗读选项。

说“恢复自动表情”可还原进入联动前的搭配。单独调节会退出联动并保存新搭配，例如“形象换成小春，声音用晓晓，性格搞笑”。开启唤醒词时须先唤醒，多人和安静模式仍按各自的点名规则收音。

### 5. 车规级三层防回声免提语音与主驾声纹锁
在 **角色·声音 → 设备与唤醒 → 语音识别位置** 选择识别方式。每台浏览器独立保存偏好。

- **主机端（默认）** 由主机运行 SenseVoice，适合局域网或低功耗平板。
- **浏览器端** 在 Web Worker 中使用本地 ONNX Runtime Web 运行 SenseVoice。首次加载量化模型约 239 MB。关闭声纹锁和唤醒词时，识别成功后只提交文字、情绪和轮次信息，手账无法附上本句原声。启用其中任一保护时仍上传录音供主机核验。模型未就绪、识别为空、超时或语句超过 30 秒时自动使用主机转写并上传录音。对话、工具和语音合成仍由主机协调。
- **模型部署** 在项目的 data/models/sherpa-onnx-sense-voice-zh-en-ja-ko-yue 目录准备 model.int8.onnx 和 tokens.txt 后，运行前端开发或构建命令会自动打包。Docker 等使用外挂模型的部署也可通过同源接口加载主机模型。没有可用模型时可继续使用主机模式。

在 **角色·声音 → 设备与唤醒 → 免提对话对象** 中切换，浏览器会记住选择。开启离线唤醒词后仍须先唤醒。点说可以跳过唤醒，结束后恢复原来的免提状态。

| 模式 | 免提响应条件 |
| --- | --- |
| 独驾（默认） | 直接交流。说话时可看到本地临时字幕。 |
| 多人 | 先叫角色名字。听完提问后 12 秒内也可以简答，例如“第二个”。 |
| 安静驾驶 | 每次点名。开启免提时抑制主动闲聊，保留紧急提醒和停车闹钟。 |

- **插话和续讲**。WebRTC 环回、瞬态压音和后端声纹及文本过滤共同抑制自回声。稳定人声通过 8 帧判别约需 256 ms。声纹锁开启时先暂停，核验通过再终止旧回复，误触可续播。普通对话的工作记忆按整句播放回执提交。打断后两分钟内可说“接着刚才的讲”，从第一句尚未确认播放的内容重新开始。只续播已生成的句子，不重复调用工具。
- **断句和语速**。本地 SenseVoice 滚动识别最近约 6 秒的音频，用于字幕和判断停顿。只有整句识别通过后才提交指令。浏览器保存平均停顿和语速，按设备学习。预览超时会回到整句识别。
- **延迟检查**。设备页显示最近一轮停顿、识别与传输、回复到 Web Audio 起播的耗时。打断目标为持续人声超过 250 ms 后 50 ms 内发出本地指令。帧估算不含扬声器缓冲和实际声场延迟。
- **桌面回归**。在 frontend 目录运行 npm run dev，打开本地开发站点的 /tests/voice.html，点击 Run voice regression。页面在本地模拟麦克风输入、声纹结果和接口响应，使用实际的 VAD 帧处理器与 Web Audio 播放队列。生产构建不包含测试页。

---

## 快速开始（桌面仿真 / 实车双模开箱即用）

### 环境要求
- **Python**: `3.11+`（推荐使用 [`uv`](https://docs.astral.sh/uv/)）
- **Node.js**: `18+`（仅构建前端离线静态包需要）
- **操作系统**: Windows 10/11（内置 PowerShell 一键脚本；前后端源码跨平台兼容 Linux/macOS）

### 1. 一键构建并启动

无需连接物理 GPS 或摄像头，也无需预先配置云端 API Key，直接运行：

```powershell
git clone https://github.com/LC044/TrailMate.git
cd TrailMate
.\start_trailmate.ps1
```

可通过环境变量 `TRAILMATE_PORT` 和 `TRAILMATE_HTTPS_PORT` 指定 HTTP 和 HTTPS 端口，默认分别为 8000 和 8443。

启动后浏览器打开服务提示地址（如 `http://127.0.0.1:8000`；副驾平板局域网无线访问 `https://<主机局域网IP>:8443`）：
- 点击顶栏 **「Day 1 · 起点➔终点」** 或 **「⚙️ 设置 · 自检」**：新建/切换自驾路线、导入 `.md/.txt` 路书攻略、设置大容量硬盘归档目录、执行第一天正式发车初始化，或配置 5 任务大模型路由并测速；
- 点击右侧顶栏切换 **「🧭 领航仪表 / 🗺️ 实时足迹 / ⏱️ 事件时间轴 / 📸 影像手账墙」**，或点击 **「📊 数据看板」** 进入全屏足迹与事件分析中心；
- 展开底部 **「仿真」** 抽屉：无需上车即可一键体验 **跟慢车吐槽、超车前后双帧夸赞、急刹看图关怀、视觉巡检找话题** 及 `L1/L2/L3` 断网无缝接管。

停车后，打开 **设置 → 停机**，6 秒内再次点击确认。主控保存停车状态，停止语音、GPS、摄像头和后台任务，并关闭由座舱拉起的 Ollama 和 CosyVoice。原本独立运行的模型服务不受影响。请保留启动窗口或 Docker 容器运行，以便随时启动座舱。

在停机页点击 **启动座舱** 即可恢复，其他在线屏幕会自动跟随。关闭浏览器后重新打开原地址也能启动。未配置 `ACCESS_PASSWORD` 时，仅允许主机通过 `127.0.0.1` 或 `localhost` 操作。平板和 Docker 部署请配置访问密码后登录。

### 2. 拉取本地免费多模态与语音模型包（离线存活 + 0 账单视觉观察哨）

```powershell
Copy-Item .env.example .env

# 默认拉取 Ollama qwen3.5:9b 与 sherpa-onnx 全套离线 ASR/TTS/降噪/声纹模型
# (16GB 内存车载迷你主机可先设: $env:OLLAMA_MODEL="qwen3.5:4b")
.\scripts\setup_local_models.ps1

# 运行 8 大软硬件模块命令行体检
uv run --project .\backend python .\scripts\hardware_check.py
```

### 3. Docker / 飞牛 NAS 容器化部署（GHCR 预构建镜像）

每次推送 `main` 分支或 `v*` 标签将由 GitHub Actions 自动运行测试并发布镜像至 `ghcr.io/lc044/trailmate:latest`（内置零外部 CDN 前端、FFmpeg 中文水印延时合成与自动生成局域网 HTTPS 证书）：

```bash
# 方式 A：直接使用 docker-compose.yml 拉取镜像启动（自动持久化 ./data 并打通宿主机 Ollama :11434）
HOST_LAN_IP=192.168.1.110 docker compose up -d

# 方式 B：单条 docker run 启动
docker run -d --name trailmate \
  --restart unless-stopped \
  -p 8000:8000 -p 8443:8443 \
  --add-host=host.docker.internal:host-gateway \
  -e HOST_LAN_IP=192.168.1.110 \
  -e OLLAMA_BASE_URL=http://host.docker.internal:11434/v1 \
  -v $(pwd)/data:/app/data \
  ghcr.io/lc044/trailmate:latest

# （可选）按需在容器持久化卷内一键拉取 sherpa-onnx 全套离线语音识别/合成/唤醒/声纹模型
docker exec -it trailmate bash /app/scripts/setup_local_models.sh
```

- 桌面浏览器访问：`http://<NAS局域网IP>:8000`
- 副驾平板无线全功能访问（支持浏览器免提麦克风与内置北斗 GPS）：`https://<NAS局域网IP>:8443/?autogps=1`

### 定位模式

打开 **座舱设置中心 → 发车自检 → 定位模式**。切换立即同步到所有已连接的屏幕，主机重启后保留选择。

- **真实模式（默认）** 只接收手机、平板或 USB 的有效定位。无信号时显示等待定位，暂停写入轨迹。
- **仿真模式** 仅回放仿真路线，忽略手机、平板和 USB 定位，适合桌面联调。
- **自动模式** 在本次启动首次收到真实定位前播放仿真路线。接管后若断流，保留最后位置并标记过期。

首次启动可通过 `GPS_MODE=real`、`simulation` 或 `auto` 指定默认值。面板设置保存在 `data/trips/gps_mode.json`，优先于环境变量。定位模式独立于摄像头和语音使用的 `RUN_MODE`。桌面仿真可同时设置 `RUN_MODE=mock_g318` 和 `GPS_MODE=simulation`。

### SQLite 数据库与升级

本地和 Docker 都使用 `data/roadtrip.db`。首次启动创建空白旅程库并载入内置路书。旧版数据库仍保留在原处，新版不会导入旧库，直接将旧库改名也无法升级。

后续更新镜像时保留 `./data:/app/data` 挂载，运行 `docker compose pull` 和 `docker compose up -d`。后端在开始服务前自动迁移。也可从项目根目录运行 `python scripts/migrate_database.py` 单独升级，或用 `--db 路径` 指定测试库。

升级已有版本前，程序将 SQLite 快照写入 `data/backups/`，需预留备份空间。备份失败时停止升级。迁移失败时整批回滚并停止启动。备份只含数据库，照片和旅程文件请另行备份。恢复时先停止所有访问数据库的进程，移走当前库及同名的 `-wal`、`-shm` 文件，再将快照复制为 `roadtrip.db`，使用匹配版本的程序启动。

开发时在 [迁移目录](backend/app/migrations/) 追加连续编号的 UTF-8 SQL 文件，例如 `0003_trip_labels.sql`。已发布文件的名称和内容必须保持不变。迁移器用 `PRAGMA user_version` 和 `schema_migrations` 校验版本、文件名和 SHA-256，拒绝降级、缺号和历史变更。脚本只写结构和数据变更，事务由迁移器统一管理。

---

## 运行自动化测试

```powershell
uv run --project .\backend pytest .\backend\tests -v
```

全套 **18 项端到端自动化测试**（`test_universal_v4.py` + `test_agent_v2.py`）完整覆盖：
- 多旅程建档隔离、正式发车初始化清空脏数据（保留声纹与 API Key）与自然日自动跨天编年史结算；
- 口头动态行程改道（`update_trip_itinerary`）、去硬编码人设与外部 Markdown 攻略检索；
- 自适应高密 GPS（`1s` 弯道 / `2.5s` 巡航 / `3min` 停车休眠）与后台静默延时拍照流归档；
- 每日事件时间轴 3 分钟同话题合并、`recall_timeline_moment` 原话与照片回溯、胶囊删改、全屏看板聚合接口与 `.zip`（含 `.md` + `.gpx` + `photos/`）导出；
- 任务 5 `Vision Scout`（`qwen3.5:9b`）跟慢车吐槽 ➔ `[BEFORE | AFTER]` 双帧超车完成核验与自定义条件提醒；
- 三层扬声器自回声免疫、`L0 sentence_ack` 打断进度对齐、连续发卡弯负荷仲裁与 5 任务 LLM 路由器。

---

## 目录与文档索引

- **核心工程文档**：
  - [AGENTS.md](AGENTS.md) — 行车安全、零外部 CDN、零阻塞弹窗与视觉观察哨开发红线
  - [docs/system_architecture.md](docs/system_architecture.md) — V4 通用自驾具身旅伴系统架构书
  - [docs/universal_roadtrip_requirements.md](docs/universal_roadtrip_requirements.md) — 六大功能模块详细需求与验收规格基线
  - [docs/cabin_checklist.md](docs/cabin_checklist.md) — 通用车载边缘主机与副驾平板无损装车部署指南

```text
TrailMate/
├── backend/
│   ├── app/
│   │   ├── audio/          # 本地 Silero/TEN-VAD、GTCRN 降噪、3D-Speaker 声纹锁、回声护盾与 SenseVoice ASR
│   │   ├── blackboard/     # WorldStateBlackboard 实时遥测快照与发卡弯驾驶负荷估算器
│   │   ├── brain/          # 快脑、慢脑、5任务 LLM 路由、视觉观察哨 (vision_scout)、负荷仲裁与 12 项工具
│   │   ├── memory/         # L0~L3 四层跨天记忆库、随手记胶囊服务与每日事件时间轴 (timeline_service)
│   │   ├── roadbook/       # 多旅程与动态行程管理器 (trip_manager)、黑匣子归档器、空间检索与高德增强
│   │   ├── sensors/        # 平板/手机直推与串口 GPS、多场景仿真器、多视角 UVC 热重连相机阵列
│   │   ├── tts/            # 流式神经语音合成 + 本地 sherpa-onnx (Kokoro v1.0) 离线兜底路由
│   │   ├── diagnostics.py  # 8 大模块发车自检与局域网 GPS 直推地址生成
│   │   ├── mcp_g318.py     # 标准 MCP (Model Context Protocol) 旅途与座舱控制工具服务
│   │   └── main.py         # FastAPI + /ws/hud 全双工音画/遥测/时间轴/看板网关
│   └── tests/              # V4 通用自驾五大支柱 + 看板 + V2 双脑语音全套自动化测试
├── frontend/
│   ├── public/             # 全离线打包 Live2D Cubism Core、Silero-VAD v5 WASM 与 42 套角色模型
│   └── src/
│       ├── components/     # 数字人舞台、右侧四模式视图、离线矢量足迹地图、全屏全景看板、三标签设置抽屉
│       └── composables/    # WebRTC AEC3 口型同步总线、两段式压音防回声 VAD、平板 GPS 与常亮锁
├── docs/                   # V4 系统架构书、需求规格书与通用无损装车部署指南
├── scripts/                # 数据库迁移、本地离线模型一键拉取与硬件自检脚本
├── .env.example            # 通用多任务模型路由与车载外设环境变量模板
└── start_trailmate.ps1       # 一键初始化数据库、按需编译前端并启动 HTTP/HTTPS 双协议服务
```

---

## 隐私隔离与开源许可

- **密钥与个人足迹本地隔离**：`.env`、`data/trips/`（含热保存的模型路由密钥、主驾声纹向量、高密 GPS 日志、实拍与延时 EXIF 照片）及 `data/certs/` 局域网证书均已通过 [`.gitignore`](.gitignore) 严格隔离，全部仅存储于本地磁盘。
- **第三方资源说明**：内置示例 Live2D 运行时与角色模型遵循各自官方 Free Material / SDK 许可条款（官方示例 Ren/Rice、碧蓝航线公开合集 donjuanplatinum/AzurLane-Live2D 与 imuncle/live2d、同人免费模型 Linaqruf/kurisu-04、hhjk21/Firefly-Companion-AI-、HoshiKurea/live2d_modules 等），仅供个人学习与非商业演示；可通过 scripts/fetch_live2d_models.ps1 一键补齐或重新拉取角色模型。
- **License**：核心源码基于 [MIT License](LICENSE) 开源。
