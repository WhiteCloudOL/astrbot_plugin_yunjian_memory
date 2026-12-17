# 检索、证据与上下文的研究依据

核对日期为 2026-12-17。这里记录原研究的实验边界和设计选择。原论文的问答分数、显存、延迟都不能用来预测本插件在某个模型上的表现。插件的工程实测口径见 [规模基准](BENCHMARK_SCALE.md)。

## 先比较证据，再决定注入多少

[Huang 等的 Vernier](https://arxiv.org/html/2611.40954v1) 在合成对话上训练选择器，用 LongMemEval-S/M、LoCoMo、UtilMem 和多个回答模型检验迁移。它比较的是同一候选池中证据如何组合，召回前端漏掉的证据无法靠装包恢复。部分 LoCoMo 表格只统计可回答问题，不能用这些表格评估拒答。

代码按 [b348a19d](https://github.com/Beichen-Hg/Vernier/tree/b348a19d020383273a68727549bcda4f9e748c7c) 核对。

* [frontend.py](https://github.com/Beichen-Hg/Vernier/blob/b348a19d020383273a68727549bcda4f9e748c7c/vernier/frontend.py) 在原始轮次上融合 BGE-M3 与 TF-IDF，取 80 条再重排至 32 条。默认加载多个模型。
* [modeling.py](https://github.com/Beichen-Hg/Vernier/blob/b348a19d020383273a68727549bcda4f9e748c7c/vernier/modeling.py) 联合输入候选，在读出标记处结合重排分、篇幅和相对会话位置，由训练过的双向集合头估计保留价值。
* [packing.py](https://github.com/Beichen-Hg/Vernier/blob/b348a19d020383273a68727549bcda4f9e748c7c/vernier/packing.py) 对过阈值的候选用 0/1 背包最大化扣除门槛后的概率和。[默认配置](https://github.com/Beichen-Hg/Vernier/blob/b348a19d020383273a68727549bcda4f9e748c7c/configs/default.yaml) 的最低条数为 2。保底路径允许先选最优项，即使单条已超过预算。这个取舍不适合允许零注入和小额硬预算的聊天插件。

云笺把联合选择改写为本地的边际收益计算。新覆盖的查询词、相互补足的来源、版本关系和重复程度随已选集合变化，选入一条后重新评估剩余候选。标签和日期也占预算。整个过程不需要训练权重或专用模型。它是启发式选择，不保证找到全局最优背包解，分数也没有经过概率校准。Vernier 代码标注 [Apache-2.0](https://github.com/Beichen-Hg/Vernier/blob/b348a19d020383273a68727549bcda4f9e748c7c/LICENSE)，云笺未复制其实现或分发其模型。

## 何时值得多查一次

[Shang 等的 DGMA](https://arxiv.org/html/2612.21999v1) 在固定存储上让事实、对话窗口和会话三个视图各自回答。从 LoCoMo 构建策略，再转到 LongMemEval-S。LoCoMo 使用固定的 GPT-4o mini 和二元裁判，排除了对抗类别。视图分歧有助于定位高风险答案，但独立生成、仲裁和重试有显著开销。多个视图若都源于同一条错误原文，表面一致也不能证明事实正确。

云笺在生成前检查结构化记录的时间与冲突，必要时补查原文和摘要。可选校验只能筛选已有证据，不能发明新事实。默认没有多次生成、投票或回复后的改写，因此这里的“深度回忆”只度量证据选择，不能声称复现 DGMA 的答案修复率。

[Liu 等的 SwiftMem](https://arxiv.org/html/2612.15525v1) 用标签探测、查询增强、逐步查看和整数规划控制搜索与展开的预计成本。实验选用 LongMemEval 115K 和 BEAM 100K 子集，主干为 DeepSeek-V4-Flash-Preview，并统一使用 BM25。该对照不能说明可选向量模型的价值。云笺在本地先识别问候、指代、时态和意图，限制查询与回忆工具的开销，不把所有标签或全文逐次交给回答模型。

## 原始对话为何仍要保留

[Zhou 等的原始历史对照研究](https://arxiv.org/html/2610.24671v1) 在 LongMemEval-S 和 BEAM-100K 上比较六类显式记忆系统与按轮、用户轮和问答对组织的原文。控制检索器、上下文预算和回答提示后，原文仍是需要认真对待的基线。结果对检索模型敏感。BEAM 的评分脚本也做过明确修正。不能仅凭引入图或摘要就推断问答会提高。

[Edogun 等的双层记忆研究](https://arxiv.org/html/2611.09807v1) 在 LoCoMo 上用同一生成器和裁判做配对比较。压缩对简短事实有利，但容易丢失原始措辞，在包含对抗题时结论发生变化。其按检索次数强化的实验会修改存储。云笺按需回溯带来源的原文，自动命中和实验室查询不强化。时间信息主要用于有效性与可见性判断。

[Choi 等的 D-ACR](https://arxiv.org/html/2612.01976v1) 在查询时根据轮次得分从连续对话中选择片段，问答实验对 LongMemEval 和 LoCoMo 做了抽样。云笺只在同一访问边界内补足有限近期指代和关联原文，不为每个请求枚举所有历史轮次，也没有实现其全序列 KadaneDial 算法。

## 版本、归属与提示前缀

[Park 等对冲突记录的实验](https://arxiv.org/html/2612.25252v1) 用 Wikipedia 编辑历史构造值更新与冲突，在七个开放模型上检验文字优先级提示。仅加标签不能保证覆盖过时内容。因而当前问题应在数据层排除失效版本，明确历史或比较问题才按时间呈现旧值。合成冲突无法覆盖真实对话中的所有否定与反讽。

[Wang 等的 MixUA](https://arxiv.org/html/2611.10439v1) 在 CrossLearnBench 中用植入的偏好与私有事实测试跨用户、跨智能体复用。其四类作用域是研究对象，不等同于平台授权。云笺由宿主身份和显式规则确定权限，使用统一的 SQL 边界和最终复核。摘要、原文、模型重排输入、图谱和缓存同样受约束。

[Malvankar 和 Castro 的前缀缓存研究](https://arxiv.org/html/2612.11419v2) 在 llm-d、vLLM 和智能体请求轨迹上区分早期文本变化与缓存逐出。早改历史或每轮改变工具定义会缩短可复用的精确前缀。云笺把临时文本放到当轮请求末端，不接管宿主缓存。下一轮去掉这段临时内容时，前缀仍可能在该处中断。供应商的计费粒度和命中策略不同，本地检索缓存命中率不能替代供应商指标。

## 工程取舍

* 使用 [SQLite FTS5 的 BM25](https://www.sqlite.org/fts5.html#the_bm25_function) 时按较小值优先，使用 [RRF](https://cormack.uwaterloo.ca/cormacksigir09-rrf.pdf) 的名次变换和分路归一化，避免直接相加 BM25 原值与余弦。
* 用 [MMR](https://www.cs.cmu.edu/~jgc/publication/The_Use_MMR_Diversity_Based_LTMIR_1998.pdf) 思路抑制重复，时间比较问题保留互补的历史与当前记录。
* [AstrBot 模型文档](https://docs.astrbot.app/dev/star/guides/ai/models.html) 和 [Provider 定义](https://github.com/AstrBotDevs/AstrBot/blob/v4.30.5/astrbot/core/provider/provider.py) 决定模型调用边界。由宿主管理 Provider、连接与密钥。检索层只消费文本、向量或按原候选顺序映射的分数。
