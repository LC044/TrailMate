# TrailMate 本地对话与周期视觉实测

2026-12-21，Windows，RTX 4090 24GB，Ollama 0.40.24，qwen3.5:9b 56671c2ab938 Q4_K_M。ollama ps 显示 32K 上下文、100% GPU、9.9 GB，日志显示 n_seq_max=4。保留了本机并发配置，没有强制单槽。单槽部署不能照搬结果。

## 是否影响对话

同一模型常驻。18 个用户输入各跑两遍，每次轮换三种条件的先后顺序，用同一题同一种子做配对。Scout 使用项目的 CALIBRATED_SCOUT_PROMPT、JSON 模式、温度 0.15、最多 180 tokens，轮换 3 张本地照片，按项目代码缩到 960×540 内。让视觉请求先运行 100、300 或 500 ms，再发送对话。每组 36 次，未取消组的视觉结果均有布尔型 should_speak。照片没有上传。

下表使用最终 natural 配置及 q9_tunedload.jsonl，单位毫秒，列为中位数 / P95。P95 取升序第 35 个。首分句复用项目的分句函数，短回答无标点时等流结束。最长间隔统计每次请求相邻非空内容块之间的最大间隔。

| 条件 | 首字 | 首个可播分句 | 整段文字 | 最长间隔 | 同题首分句多等超过 100 ms |
|---|---:|---:|---:|---:|---:|
| 仅对话 | 124 / 169 | 209 / 282 | 266 / 387 | 15 / 17 | — |
| 视觉继续跑 | 137 / 171 | 265 / 451 | 321 / 611 | 18 / 38 | 8/36 |
| 取消在途视觉 | 129 / 154 | 201 / 281 | 261 / 388 | 14 / 16 | 0/36 |

同题首分句差值的中位数分别为 +48 和 −1 ms。早期 steady 配置也有同方向结果，见 q9_load.jsonl。建议在用户开口时让本机 9B 的周期观察请求退出。保留主动拍照、其他模型和专项机动场景分析。取消是客户端断开请求，不承诺 GPU 瞬时停算。

另做了两轮约 83 秒的周期回放，每 3 秒一次视觉、每 2.35 秒一次对话，正在说话时跳过新视觉。两轮各 36 次对话、9 次碰撞。未抢占时完成 24 次视觉、跳过 4 次，首分句 279 / 511 ms。抢占时完成 14 次、跳过 5 次、取消 9 次，首分句 272 / 541 ms。两轮期间有后端回归测试运行，不能归因于单一变量。该高频模拟绕过了实车画面去重和冷却，频繁对话时会漏掉部分场景。实际决策依据是上面的独立碰撞测试。

本轮测到文本分句就绪为止，未同驻 CosyVoice2，未包含麦克风、ASR、扬声器或浏览器缓冲，不能推断真实音频是否断流。重复照片和相同前缀可能命中缓存。没有做数小时耐久测试。

## 日常对话

共 42 题，TSV 中的竖线表示用户与助手轮流说话。12 题 dev 用于选参。第一轮短人设试了四组，24 次规则命中依次为 base 11、cool 12、warm 16、steady 19。steady 在 18 题 test 与基线同为 8，随后调整了人设。保留原长人设并叠加示例的 focus / soft 只命中 6/12、7/12。用精简人设替换冲突的长度和语气指令，compact 和 natural 分别命中 17/24、18/24。选 natural 之后才评估本地 fresh。没有训练或修改权重。

| 题组 | 原项目人设 | 调优 9B | DeepSeek |
|---|---:|---:|---:|
| test，迭代中看过 | 8/18 | 12/18 | 17/18 |
| fresh，最终留出 | 6/12 | 11/12 | 11/12 |
| 描述性合计 | 14/30 | 23/30 | 28/30 |

规则仅检查期望词、禁词、长度和部分格式。云端通过项目配置的第三方网关调用 deepseek-v4.1-flash-1214，共 30 次，仅发送虚构对话和简短人设。云端与本地的系统提示、采样和输出预算不同，比较的是两套配置。自动命中率无法代表人工偏好或语义正确率。没有证据证明总体追平云端。

- 朋友爽约时，原版强行提及住新都桥，新版回答“等了这么久，心里肯定特别难受吧。”
- 10:48 加 17 分钟，9B 答 12:05，云端答 11:05。9B 还把杯壁凝结说成冰把水汽吸出来，规则却给了通过。
- 绿杯归属题 9B 答对，云端答成黄杯。云端的“心里肯定挺凉的”符合共情要求，规则却漏判。
- 本地温度 0.55、top_p 0.85、presence_penalty 0.1、max_tokens 192、reasoning_effort none。脚本固定种子 42+n，应用不固定种子。只在低负荷默认巡航闲聊生效，保留记忆、攻略、称谓和自定义指令。其他角色、工具、图像及已有确定性事实走原路径。
- 评分脚本隔离纯对话，没有调用工具。30 题中 7 题会被应用的工具意图规则命中。剔除这些题后原版、调优和云端分别命中 11、18、22 题，共 23 题。该子集仍是模型测试。另通过 FastBrain 对接本地 Ollama 做了三次冒烟，工具相关说法仍可能多加语气词。

## 复现

在仓库根目录执行。原始 JSONL 的 n 从 0 起按题组行号循环，时间单位为秒。q9_final、q9_fresh 为本地两组对照，q9_cloud、q9_freshcloud 为对应云端回答。日常复核直接读已有文件，无需再次调用付费接口。

```powershell
python benchmarks/qwen9b/summary.py
$py = "backend/.venv/Scripts/python.exe"
$bench = "scripts/bench_qwen_dialogue.py"
$env:PYTHONUTF8 = "1"
& $py $bench quality --split dev --repeat 2 --profiles compact natural --cockpit
& $py $bench quality --split test --profiles base natural --cockpit
& $py $bench quality --split fresh --profiles base natural --cockpit
& $py $bench load --split test --profiles natural --photos D:/AI/test_photos --repeat 2
& $py $bench periodic --split test --profiles natural --photos D:/AI/test_photos --repeat 2
& $py $bench periodic --split test --profiles natural --photos D:/AI/test_photos --repeat 2 --preempt
```


[第二轮计算、对话、SenseVoice 与浏览器语音验证](phase2.md)
