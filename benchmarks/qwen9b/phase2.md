# TrailMate 第二轮本地对话与语音验证

RTX 4090 24 GB，Ollama Qwen3.5-9B Q4_K_M，32K，上下文保持本机设置。SenseVoice int8 中文识别，CosyVoice2 FP16、CUDA Graph、xiaoyi，三张本地 JPG 轮换作为前挡输入。未发起新的云端推理。

## 第一轮连续语音回放

[voice.jsonl](voice.jsonl) 记录了 300.5 秒、90 轮真实推理。使用精简人设的上一版，未加入本轮的闲聊上下文筛选。六条虚构语音先由 CosyVoice2 合成，转成单声道 16 kHz，循环回放。三个条件轮换，每个问题每个条件各 5 次。视觉先运行 250 ms，对话优先组在开始识别前中止周期视觉请求。实际调用 SenseVoice、FastBrain、Scout 和 CosyVoice2，固定本地端点，绕过车载硬件、真实记忆与事件调度。

从整句 PCM 就绪起累计计时。下表为中位数 / P95，单位毫秒。

| 每组 30 次 | 识别完成 | 首个可播分句 | 首帧 WAV | 最后一帧 WAV |
|---|---:|---:|---:|---:|
| 仅对话 | 63 / 110 | 249 / 314 | 704 / 860 | 2584 / 3515 |
| 视觉继续 | 67 / 91 | 265 / 382 | 985 / 1219 | 3180 / 4088 |
| 视觉让路 | 64 / 99 | 259 / 328 | 729 / 879 | 2789 / 4048 |

视觉并行时首帧慢 281 ms，让路后仅慢 25 ms。视觉继续组完成 30 次，取消组放弃 30 次。此处刻意制造冲突，不能外推实车丢帧比例。按每个 WAV 到达即播模拟，出现两次可能的间隙，分别为并行 42 ms、仅对话 89 ms，让路组未出现。未计前端缓存。最后一帧收到时仍可能有音频等待播放。

“同事夸我”被识别为“同时夸我”。输入由合成器生成，重复同一音频不能当成独立的口音与噪声测试。未验证数小时稳定性、真人 VAD、物理扬声器或车辆声场。

## 日常对话与计算

[题库](../../scripts/bench_qwen_dialogue.tsv) 从 42 题扩至 74 题，包含 12 道开发题、原有 30 道对照题、新增 32 道倾诉、多轮、边界及闲聊题。保持采样参数不变，默认巡航人设下根据最近用户输入决定是否附加位置及路线。仍保留记忆、攻略、用户称谓和自定义要求。路况、工具、看图及高负荷路径不使用无位置的闲聊提示。

模型输出通过期望词、禁词、长度和格式规则检查。新增题旧版 28/32，新版 29/32，明确的路线地名或海拔等词命中由 2 降为 0。原有 30 题新版裸模型 26/30，上一轮缓存的 DeepSeek 为 28/30。对照题已看过，云端提示也不同，不能把这个差距当作人类偏好或全局能力差距。比如“米做的”没有答出选项“米饭”，冷凝解释虽然通过词检仍不够准确。

[匿名比较表](blind.csv) 随机排列了 62 对回答。每行 A/B 顺序单独打乱，人工复核时先看事实、指令、是否编造，再比较自然度和同理心。可填写 A、B、平局或均不合格并注明原因。映射独立存放在 key.csv，尚无独立人类投票。

[行程计算](../../backend/app/brain/trip_math.py) 用整句匹配识别明确的时刻、车程、油量、费用、余额与均摊问题。用整数分钟和十进制定点舍入计算。不会更新账本或行程。遇到缺参数、复合指令、图片及不匹配的说法会沿用原路由，不能保证任意自然语言算式都能命中。

[FastBrain 实际路由回放](routed.jsonl) 固定本机端点，用空路书和无副作用工具替身，62 题通过 56 题，其中 test 17/18、fresh 9/12、daily 30/32。3 题走本地计算，均摊为 36 元，两个时刻为 9 点 40 分和 11 点 05 分。没有实际执行座舱操作。回放保留应用采样随机性，分数与固定种子的纯模型结果不可直接相减。

## 第二轮浏览器验证

[voice_browser.jsonl](voice_browser.jsonl) 使用新版，108.4 秒共 36 次。每轮将第一个 WAV 经专用回环 WebSocket 交给静音 Chromium，解码并播放至 AnalyserNode 检测到非静音采样即回执。全部 36 次收到有效回执。每组 12 次，P95 实际为组内最大值。

| 条件 | 服务端首帧中位数 | 从识别开始到浏览器回执中位数 / P95 |
|---|---:|---:|
| 仅对话 | 659 ms | 682 / 749 ms |
| 视觉继续 | 985 ms | 1005 / 1285 ms |
| 视觉让路 | 681 ms | 710 / 815 ms |

两轮语音里，回复带指定路线词的次数由 49/90 变为 0/36。两批重新合成了输入，采样随机，另有浏览器测量开销，不能将两批延迟差全部归给提示修改。浏览器探针只验证首帧，未运行完整 HUD 队列、WebRTC 环回或远端平板。定时器从预先合成的整句交给识别器开始，不能当成真人停止说话到扬声器出声的精确值。

## 本地复现

在仓库根目录运行。语音测试需已启动本机 Ollama 和 CosyVoice2 的 9880 端口。浏览器探针另需装有 Playwright、Chromium 的 Python。将 --seconds 改为 7200 可执行两小时回放，实际运行至轮数和时长均达标。本轮仅做短时压力和浏览器测试。

~~~powershell
$py = "backend/.venv/Scripts/python.exe"
& $py scripts/bench_qwen_dialogue.py quality --split daily --profiles natural daily
& $py scripts/bench_qwen_routed.py
& $py scripts/bench_qwen_voice.py --photos D:/AI/test_photos --seconds 300
& $py scripts/bench_qwen_voice.py --photos D:/AI/test_photos --rounds 36 --browser-python C:/Programs/Python/Python312/python.exe
python -X utf8 scripts/review_qwen_dialogue.py
python -X utf8 scripts/review_qwen_dialogue.py --voice voice
python -X utf8 scripts/review_qwen_dialogue.py --voice voice_browser
~~~

voice.jsonl 是第一轮历史记录，当前代码复跑会使用新版人设。统计脚本默认只读，已有盲评表不会被覆盖。
