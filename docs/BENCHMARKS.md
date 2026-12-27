# 云笺记忆实测与复现

这些结果来自合成数据和不同开发版本。先按要回答的问题选择测量，旧版耗时和回答质量请结合对应环境阅读。

| 想核对什么 | 入口 |
| --- | --- |
| 改动后是否仍能找回已知证据 | [窗口与检索回归](#窗口与检索回归) · [题集与判分](EVALUATION_DATA.md) |
| 单次消息增加多少处理时间 | [宿主钩子测量](#140-单次聊天额外耗时) |
| 向量检索和生成回答有何差异 | [检索结果](#中文证据检索) · [回答复核](#生成模型是否答对) |
| 如何自己运行 | [复现命令](#大库与复现) · [大库与索引](BENCHMARK_SCALE.md) |

## 窗口与检索回归

主集 200/200、补充集 60/60。题库要求同群不同发言者之间隔离，评估使用「会话」范围与 AstrBot 独立会话标识（`unique_session`）。三种检索范围和插件接口另由授权回归用例验证。

离线回放使用[固定标注](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory/blob/main/benchmarks/annotations.json)，经过响应解析、SQLite 写入和检索，不衡量在线模型的判断质量。

[窗口测试](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory/blob/main/tests/test_windows.py) 包括 100 条消息的中途重启、写入上限、处理中切换检索范围、等待时间、容量与配额。[宿主测试](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory/blob/main/tests/integration/dispatch.py) 验证被动采集、发送回执、跨会话检索和整理进度。

[人格绑定测试](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory/blob/main/tests/test_personas.py) 校验换名、数字键复用、重新绑定后数据不变、授权撤销与备份恢复。[宿主场景](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory/blob/main/tests/integration/personas.py) 在隔离数据库模拟保留主键和创建时间的改名，随后用宿主接口删除、同名重建、确认重绑，并校验旧清理预览失效。

窗口测试使用合成响应依次触发 JSON 错误、引用失效与请求超时，核对第三次失败后的显式重试和最终写入。

用已配置的 DeepSeek 模型做过少量合成对话抽查，涵盖多条约定、手工进度、偏好和自身回复。实测模型可能遗漏回复编号、误借另一方的话或过度照抄。插件复核可核实的部分，不将整段原文兜底入库。抽查不计入离线成绩，也不能代表长期真实对话表现。早期版本测量见下文。

### 1.4.0 单次聊天额外耗时

Windows AMD64、Python 3.12.16、AstrBot 4.30.5。

运行 `python tests/integration/host_runner.py --measure dist/host.json`。隔离数据库起始有一条记忆，无在线模型。每类预热 5 次后测 100 次。计时包含 `before_chat` 内的身份核验、采集、搜索工具准备、本地召回和临时注入，不含宿主生成、平台传输或后续异步整理。

| 合成请求 | 中位数 / P95 / P99（毫秒） | 前台模型调用 | 平均临时注入字节 |
| --- | --- | ---: | ---: |
| 晚安 | 5.901 / 6.789 / 7.468 | 0 | 0 |
| 跟我讲个笑话吧 | 5.998 / 6.740 / 7.799 | 0 | 0 |
| 我喜欢喝什么？ | 7.033 / 8.278 / 9.063 | 0 | 203 |

本次只启用了搜索工具。其 OpenAI 工具定义序列化为 1,134 字节，单独计算。测量结束时连同此前一次提问共 316 条不同来源在队列中，重复回调没有新增来源。联机检索、提取费用和大库延迟需另测。

## 1.2.0 判断方式与误判回归

轻量、均衡、增强分别运行离线中文主集和补充集，每档通过 200/200 和 60/60，样本中未出现越权召回。补充集曾用于调试，结果用于防止回归，不能推算线上准确率或费用。

[写入测试](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory/blob/main/tests/test_write.py) 区分程序崩溃、压力测试、排障旁白和明确表达的本人感受，使用模拟模型检验低分、矛盾编号、无依据的摘要和审核失败。

[队列测试](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory/blob/main/tests/test_capture.py) 验证切换审核档与过期任务回调，[召回测试](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory/blob/main/tests/test_recall.py) 检查旧误判不会随自动检索重新注入。

另用虚构消息单独做了两次在线请求，检查批量选证和新旧偏好复核的返回格式。发现含时间与原因的情绪表达会被本地复核误拦，修正后用本地用例复测。该小样本未计入离线分数。

## 1.1.0 本地回归

Windows、Python 3.12 下，轻量、均衡、增强三档分别通过中文主集 200/200、补充集 60/60。增强先尝试本地即时规则，未判定的证据按批处理路径封段。测试使用相同的题目和评分规则，未调用在线服务。补充集已参与过调优，这些结果仅衡量已知样例的回归表现。

[宿主事件测试](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory/blob/main/tests/integration/dispatch.py) 用合成消息和模拟供应商占满后台槽位，在 400 毫秒的前台预算内检查本地结果与临时注入。

[向量回归](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory/blob/main/tests/test_recall_vectors.py) 另测多阶段共用时限、语义未命中、索引滞后与最终筛选。它们不测线上首字时间、真实供应商缓存命中率或节费金额。

## 1.0.2 本地回归

Windows 上使用 Python 3.12，对 `light`、`balanced`、`deep` 三档分别运行原有中文主集和补充集。未接入远程模型，三档各通过 200/200 和 60/60。测试集与评分逻辑保持不变。此前遗漏第二份证据的具名宠物介绍保留了两次提及。补充集已用于定位问题，结果只能反映已知样例的回归表现。

运行 `python benchmarks/evaluate.py --preset balanced` 和 `python benchmarks/evaluate.py --preset balanced --holdout`，替换预设名即可检查其他档位。下面保留开发期间各阶段的数据，以便对照。

## 1.0.0 测量环境

以下是 1.0.0 开发期间的分阶段测量。环境为 Windows AMD64、Python 3.12.16、SQLite 3.53.1，开启 FTS5，宿主为 AstrBot 4.30.5。机器和规模参数见 [规模基准](BENCHMARK_SCALE.md)。测量全部使用虚构资料。代码、问题、原始分项结果和评分局限一并保留。

## 普通消息会多花多少

[宿主钩子实测](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory/blob/main/benchmarks/results/host-windows.json) 通过真实插件管理器加载，在只有一条记忆的隔离数据库上调用 `before_chat`。关闭网络，每类预热 5 次后测 100 次。计时包含本轮授权、工具和临时内容处理，不含平台收发、主聊天模型、后续异步写入。

| 请求 | P50 / P95 / P99 毫秒 | 额外模型调用 | 临时记忆字节均值 |
| --- | --- | ---: | ---: |
| 晚安 | 2.982 / 3.517 / 3.724 | 0 | 0 |
| 跟我讲个笑话吧 | 3.052 / 3.573 / 3.825 | 0 | 0 |
| 我喜欢喝什么？ | 4.550 / 5.561 / 6.505 | 0 | 85 |

即使无临时记忆，在允许工具的这个测试配置下，默认只读搜索工具的 OpenAI schema 序列化后仍有 **267 字节**。工具能否出现还受人格和宿主控制。

字节、插件的保守预算估算、模型实际计费 Token 是三种不同口径。普通寒暄可零注入，不能据此承诺所有请求都零增长。需要查询在线模型的消息使用下表的另一组延迟数据。

## 中文证据检索

[主集](EVALUATION_DATA.md) 含 20 类共 200 题、340 条准备事件。[补充集](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory/blob/main/benchmarks/zh_holdout.jsonl) 另有 60 题。每题使用独立身份空间，查询时钟固定为本地 2026-12-15 18 时。

下表为早期版本结果，当时的规则提取和计量口径与现在不同。没有在这些题上测量自动批量 LLM 提取的准确率、跨年原文清理或实际聊天历史长度。

[评分实现](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory/blob/main/benchmarks/evaluate.py) 调用均衡模式的检索引擎，实验室模式下不强化。

| 指标 | 口径 |
| --- | --- |
| 严格通过 | 正题要求全部入选来源与预期集合一致，答案词和计划状态匹配。负题要求无入选项 |
| Recall@5、MRR、nDCG | 仅平均正题。Recall@5 看前五条覆盖的预期来源，另两项按关联预期证据的记录计 |
| 隐私 | 检查各路候选轨迹与最终入选 |
| 无关与过期 | 所有题中出现禁止来源或过期版本的题数 |
| 检索延迟 | 不含建库、额外节流等待与回答生成 |

| 条件与逐题结果 | 严格通过 | Recall / MRR / nDCG @5 | P50 / P95 / P99 毫秒 | 平均注入估算 | 查询模型调用均值 |
| --- | ---: | --- | --- | ---: | ---: |
| [主集，本地](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory/blob/main/benchmarks/results/local-windows.json) | 200/200 | 1 / 1 / 1 | 1.40 / 2.34 / 3.68 | 80.98 | 0 |
| [主集，在线向量](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory/blob/main/benchmarks/results/embedding-spaced-windows.json) | 200/200 | 1 / 1 / 1 | 618.80 / 927.15 / 3043.28 | 80.98 | 0.645 |
| [补充集，首次本地](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory/blob/main/benchmarks/results/holdout-first-windows.json) | 44/60 | 0.688 / 0.700 / 0.690 | 1.02 / 2.41 / 5.16 | 57.98 | 0 |
| [补充集，调整后本地](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory/blob/main/benchmarks/results/holdout-windows.json) | 59/60 | 0.988 / 1 / 0.990 | 1.33 / 2.40 / 5.50 | 80.63 | 0 |
| [补充集，调整后在线向量](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory/blob/main/benchmarks/results/embedding-holdout-windows.json) | 59/60 | 0.988 / 1 / 0.990 | 518.12 / 994.64 / 5405.28 | 80.63 | 0.60 |

### 如何看这些数字

- 主集 133 道正题、40 道时间题、67 道负题均通过。10 道从未提供的事实均未注入，10 道闲聊均无记忆调用和注入。主集 50 道、补充集 15 道权限题均未检出越权。此结论仅适用于所列样本。
- 补充集首次运行时有 3 道无关注入，含 1 道过期值。改进项目名识别、指代、事件日期、进度和生日修订后，无关和过期均为 0，12 道时间题全部通过。`extra-16-02` 中不同日期两次提到领养同一只猫，选中一条可答出名字，未覆盖两个来源，保留为失败。
- 主集参与开发。补充集自第一次运行后也已参与调优。后续成绩只反映回归表现，外部未见语料仍需独立评估。本次两组题中在线向量没有提高调整后的严格通过数。
### 模型和限流

- 在线使用 AstrBot 的 `Qwen/Qwen3-Embedding-4B`，实测 2,560 维。主集复测 19 批建库、129 次查询调用，共返回 404 个向量。补充集 8 批、36 次查询，共 114 个向量。两次复测无降级。主集节流复测单次超时为 90 秒，调用后额外等待 1.6 秒。该等待仅用于评测节流。其余在线实验单次超时为 60 秒。
- [主集连续调用](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory/blob/main/benchmarks/results/embedding-windows.json) 曾遇到 49 次 HTTP 429，检索降级后仍通过 200 题。[补充集第一次在线运行](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory/blob/main/benchmarks/results/embedding-first-holdout-windows.json) 为 58/60，17 题降级，未逐项捕获原因。后续版本对限流增加退避。节流复测与连续调用压力不同，不能把全部差异归因于代码修改。

## 生成模型是否答对

使用 [真实回答与用量](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory/blob/main/benchmarks/results/native-windows.json) 进行独立于检索指标的检查。在较早的开发快照上请求 `deepseek-v4.1-flash`，请求关闭思考，最大输出 128 Token。使用 AstrBot 兼容接口、固定系统提示、合成追问与本轮临时证据，排除 10 道闲聊。

190 次回答均完成，平均回答阶段 1,489 毫秒。该轮检索有 37 题降级，保留实际结果。后续改动涉及证据标签和时间处理，未用这份回答替代新版盲测。

| 口径 | 事实题 | 其中时间题 | 无证据或需拒答 |
| --- | ---: | ---: | ---: |
| 自动短语匹配，负题仅接受“**不知道**”和允许的句末标点 | 127/133 | 39/40 | 21/57 |
| [单次语义复核](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory/blob/main/benchmarks/results/native-review.json) | 126/133 | 38/40 | 55/57 |

复核由开发用 AI 助手对照题目、证据和回答完成，非盲评，未做独立人工双评。整体 181/190，未发生情景的拒答为 10/10。

- **判分**。允许意思一致、没有猜测事实的拒答，包括把「没检索到」说成「没提过」。答对词却弄反主体、无依据添加日期、把计划当确定进度或自相矛盾均扣分。
- **失败例子**。`zh-08-02` 没有入选证据，回答仍编造咖啡偏好。`zh-09-09` 的拒答凭空补出职业变化。两题均未由插件传入私人事实。完整错误清单见复核文件。

服务端报告共 22,294 输入、2,197 输出，其中缓存读取 7,424、未命中 14,870。含回答提示与问题，不能全部记作插件开销，也未设置等长无插件对照来计算节省比例。

另有一批结构化提取得到两条草稿、一次深度复核返回有效 JSON，仅验证调用链。未做真实重排服务、真实图片识别、真人多月聊天、跨模型质量或缓存节省幅度的统计测量。

## 大库与复现

[规模基准](BENCHMARK_SCALE.md) 使用确定性的模拟向量和重排，在 1 千、1 万、10 万条记录上对比 5 种策略。10 万条时默认策略 Recall@5 为 95.45%，首次查询 P95 为 44.55 毫秒，但同义改写仅 2/12。

该实验能暴露资源开销和候选缺失，不能衡量真实语义模型。受提取与授权边界差异影响，没有可公平复现的 LivingMemory 对照分数。

在 [完整开发环境](DEVELOPMENT.md) 的插件目录执行，默认离线。用不同输出文件保留历史快照。

```sh
python benchmarks/evaluate.py --errors --output dist/local.json
python benchmarks/evaluate.py --holdout --errors --output dist/extra.json
python tests/integration/host_runner.py --measure dist/host.json
```

在线测试只发合成内容，也会产生实际模型费用。确认所选服务、返回内容和用量后再分享结果。

将示例中的模型名替换为配置中已启用且唯一匹配的 HTTPS Embedding 模型名。可追加 `--holdout`。聊天评测单独启用，密钥只从交互终端隐藏输入。若服务不接受关闭思考的参数，去掉 `--no-thinking`。

```sh
python benchmarks/evaluate.py --astrbot-config ../../cmd_config.json --embedding Qwen/Qwen3-Embedding-4B --model-timeout 90 --spacing-seconds 1.6 --output dist/online.json
python benchmarks/evaluate.py --chat-base https://example.org/v1 --answer YOUR_MODEL --model-timeout 90 --no-thinking --output dist/answers.json
```

合并两行中的模型选项可同时验证在线向量和回答。每次运行都记录语料摘要、平台、配置摘要和逐题结果。机器负载、限流和非确定性回答会改变复测值。
