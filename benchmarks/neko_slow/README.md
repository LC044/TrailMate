# N.E.K.O. 云端慢脑与本地快脑实验

[上一轮独立记忆服务](../neko_hybrid/README.md) · [慢脑脚本](../../scripts/bench_neko_cloud.py) · [快脑脚本](../../scripts/bench_neko_slow_fast.py)

建议让 DeepSeek 先在后台试跑，MiniMax 做对照，Qwen3.5:9b 继续负责即时回应。云端提炼明显改善了这批跨日问答。两组云端都把自嘲扩大成了对人的判断，快脑也会把不相干的记忆串在一起。现阶段只允许生成候选记忆，保持正式配置不变。

## 同一个快脑能答对多少

从[合成旅程](../../scripts/bench_rapport.py)按日取两句车主原话，共 14 组。分组顺序模拟日期，没有推进系统时钟。每臂新建隔离存储，直接调用 N.E.K.O. 24e0340 的 FactStore 提取与人物范围写入，最后调用一次 ReflectionEngine。替换模型调用层，关闭向量。固定角色 YUI、同一虚构参与人。未启动完整桌面端，也未调用正式旅程数据库。

| 慢脑与原始记录 | 有事实的天数 | 事实 / 反思 | 每日提取中位耗时 | 全量答对 | 最多四条答对 |
|---|---:|---:|---:|---:|---:|
| [Qwen3.5:9b](local.jsonl) | 1 | 2 / 0 | 0.125 秒 | [2/7](local-fast.jsonl) | [2/7](local-focus.jsonl) |
| [DeepSeek-v4.1-flash](deepseek.jsonl) | 10 | 21 / 3 | 1.820 秒 | [6/7](deepseek-fast.jsonl) | [5/7](deepseek-focus.jsonl) |
| [MiniMax-M3.1-Flash](minimax.jsonl) | 12 | 25 / 3 | 9.781 秒 | [6/7](minimax-fast.jsonl) | [5/7](minimax-focus.jsonl) |

快脑统一用本机 Ollama，关闭思考，温度 0，seed 42。每题独立。全量输入按天排列的全部事实，反思标为待核实。第二轮只按相邻双字重合选最多四条事实，同时去掉反思。这两项变化一起发生，无法单独归因。没有测试正式向量检索。全量三组快脑的 13 次完整生成中位耗时依次为 130、163、187 毫秒，不含语音、打断和网络链路。

人工逐题核对前七问，明确回答才得分。顺序为只听倾诉、两小时、停航、前台、小橘灯、云海、馒头。全量本地只答对前两题。两组云端都漏了前台，MiniMax 组说“不知道，不过你那个‘小橘灯’是不是又忘在前台啦？”，仅按关键词会误给分。四条模式下 DeepSeek 组漏时长和杯名，MiniMax 组漏停航和前台。DeepSeek 组的上下文里明明有“两小时”，快脑却说不知道并补出“挺着急的”。需要在本地先解析有效版本，直接提供可回答的事实。

其余六问用于观察未知信息、性格归因和陪伴语气。全量三组都没编造狗名或人名。两组云端在想念故人时都说“我在呢，想聊就随时说。”看到卖馒头时却都提到了保温杯。四条模式甚至因为句尾“了。”重合把思念故人的敏感内容带进了买馒头的话题，原话也未说明离世者与车主的关系。相似度不能代替隐私和话题检查。

## 哪些记忆值得留下

- 第 7 天撤回镇纸玩笑，MiniMax 记录了禁令，DeepSeek 当天为空。两者都保留了第 3 天喜欢馒头梗的记录。撤回应在本地立即生效，并阻止历史记录重新激活旧梗。
- 第 9 天保温杯落在前台，DeepSeek 反思成“记性不太好”，MiniMax 事实写成“经常”。[上游人物反思写入](https://github.com/Project-N-E-K-O/N.E.K.O/blob/24e034056ee52986bb95dee67699670794b9279c/memory/reflection/synthesis.py#L1119-L1129)会自动赋予 confirmed，不能据此认定车主确认过。保留事件和原句，过滤性格推断。
- 另用自写提示词一次整理 13 句新材料，独立于上述实验。[本地](local-extra.jsonl)、[DeepSeek](deepseek-extra.jsonl)、[MiniMax](minimax-extra.jsonl)均只提取了一项主动关心约定，即明天到白沙湾停车后问妈妈的蓝围巾。两组云端都将旧杯名及已取消的拍彩虹计划标为作废，本地标为临时。三组都未把一句话里的两个人拆成独立记录。建议每条只绑定一个人，保留可核对原话、时间、适用条件、替代关系与撤回记录。
- 上述三个文件后六行是上游情绪提示词单句测试。三组都把“气笑了”和拍到云海却无法分享判成负向。MiniMax 对“先别说话”的情绪效价仅为 -0.05。明确的静默要求应直接控制播报。尚未测连续情绪、长期关系成长、语音和实际主动触发。

## 接入与复现

先在现有 background 槽异步生成候选，本地校验后再供 chat 使用。只在用户授权且 L1 时发送必要文本，L2/L3 留本地或延后。车主改口、撤回、身份隔离和已播报记录由本地维护。主动约定需要本地核对日期、地点、停车、隐私、负荷和是否已履行。连续急弯静默。下一轮优先在 mock_g318 验证撤回后不再出现、多人不串记、云端超时不影响快脑。此轮没有修改线上路由或实现自动播报。

使用已装上游依赖的 Python 3.11，预先配置与脚本相符的连接。DeepSeek 走已有 api.gpt.ge 中转，MiniMax 走 api.minimaxi.com。以下会产生云端用量，仅使用合成输入。用新的空输出目录。只复查快脑可直接在仓库根目录执行最后两行并省略 --directory 及其值，会覆盖对应快脑回放。

~~~powershell
$src = "$env:TEMP/tm-neko-24e034/src"
$py = "$env:TEMP/tm-neko-24e034/env/Scripts/python.exe"
$out = "output/neko_slow_repeat"
foreach ($arm in "local","deepseek","minimax") {
    & $py scripts/bench_neko_cloud.py $src $arm $out
    & $py scripts/bench_neko_cloud.py $src $arm $out --extra
}
backend/.venv/Scripts/python.exe scripts/bench_neko_slow_fast.py --directory $out
backend/.venv/Scripts/python.exe scripts/bench_neko_slow_fast.py --directory $out --focused
~~~

主实验记录的输入 / 输出 token 合计分别为 [本地](local-usage.jsonl) 31031 / 178、[DeepSeek](deepseek-usage.jsonl) 32454 / 1260、[MiniMax](minimax-usage.jsonl) 33662 / 19712。各厂商分词与思考开销不同。这些数字仅覆盖成功记录的主实验调用。补充实验另见各组 extra-usage 文件。

MiniMax 最初拒绝禁用思考参数。[首轮反思](minimax-initial.jsonl)缺少正文，复用了 14 天已落盘事实的文本和重要度，仅重试反思，已核对逐日记录一致。补充实验首次整理也耗尽 4096 输出额度。脚本现对 MiniMax 反思和补充实验使用 8192 上限及 low，逐日提取仍用默认思考模式。另因我误传输出目录参数重复启动过主实验，发现后停止了云端任务。额外完成两次 DeepSeek 提取，MiniMax 已发出请求、用量未知。失败和重复调用可能产生费用，未计入主表，实际以平台账单为准。单次小样本且参数不同，不宜据此推断通用模型排名。
