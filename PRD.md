# 282 proposal

> 2026-11-14 协作更新：本文保留了早期讨论和任务分工，不同阶段的想法不代表都要实现。当前模块交接以[接口草案](docs/INTERFACES_DRAFT.md)和 [Issue #2](https://github.com/eyesofish/ecs282-skill-routing/issues/2) 为准。C 的查询改写已改为 DeepSeek API；第一轮仍先跑通无模型改写的流程。

1.motivation

Agent 长回话下调用skills 不准确

**1．LongFuncEval（2025）：与你的问题最接近**

IBM Research 专门研究三个因素：工具库变大、工具返回变长、多轮会话变长。其中多轮实验把调用所需的信息放在较早的用户消息或工具返回中，再测量模型能否正确完成后面的函数调用，会话长度从 **10K 增加到 80K tokens**。[论文及实验表 2](https://arxiv.org/html/2505.10570v1#S5.SS3)

在“早期信息来自工具返回”的设置下：

| **模型** | **10K tokens** | **80K tokens** |
| --- | --- | --- |
| ToolACE-8B | 91% | 29% |
| BitAgent-8B | 87% | 32% |
| Granite-3.1-8B | 82% | 4% |

这里测量的是 **AST 调用匹配准确率，包含函数名和参数**，不能把下降全部归因于选错工具。另外，Llama-3.1-70B 在用户直接提供早期信息的设置下保持了很高准确率，所以结果也不是“所有模型必然随长度下降”。[实验设置与结果](https://arxiv.org/html/2505.10570v1)

**2．LLMs Get Lost In Multi-Turn Conversation（2025，ICLR 2026）：支持多轮交互可能造成退化**

这篇将完整任务要求拆成多个对话轮次，六类生成任务的表现平均下降 **39%**，并观察到模型容易依赖早期错误假设、难以纠正。[论文](https://arxiv.org/abs/2505.06120)

它可以支持“多轮交互带来可靠性问题”的动机，但**39% 不是 skill 选择准确率的下降，也不能解释为纯粹增加上下文长度的效果**，因为信息披露方式也改变了。

**3．SKILL.state（2026）：直接讨论长期 skill 执行中的历史累积问题**

作者指出，持续追加观察、动作和推理记录会带来长程执行中的上下文污染；他们改用“固定 skill 说明＋当前结构化状态＋最新观察”，报告任务准确率提高、累计 token 消耗降低。[论文](https://arxiv.org/abs/2608.26263)

这篇更贴近 **skill 执行与状态管理**，尚不能直接证明“会话越长，越容易选择错误的 skill”。

还有一个需要保留的不同结果：Parloa 的客服代理实验发现，对话延长到原来的 2–3 倍时，GPT-4.1 的任务成功率没有显著下降，较小模型对重复和间接表达更敏感。这是企业实验报告，说明影响取决于模型和对话内容。[研究报告](https://www.parloa.com/labs/research/long-conversation-performance/)

上面三篇写进 intro / background 作为previous 作为我们的motivation

**当当前任务不变时，历史会话的长度和内容是否影响 agent 选择正确 skill（previous ）**，以及

独立检索能否缓解这种影响（我们做project的意义）

2. Problem definition

- [ ] **输入：** 历史会话、当前请求、固定的英文 skill 库。
- [ ] **输出：** 一个 skill 或一个候选排名。
- [ ] **控制变量：** 同一个当前任务、相同候选库、相同正确标签。
- [ ] **实验变量：** 历史长度、干扰内容、请求语言、选择方法。
- [ ] **核心指标：** Top-1 准确率、Recall@k，以及相对无历史条件的变化。

## **2. Problem Definition（问题定义）**

- [ ] 输入（Input）： 用户使用英文、中文或中英混合语言提出的自然语言任务描述。
- [ ] 候选库（Skill Library）： 约 79,000 个 Skills，每个 Skill 包含名称和功能描述。
- [ ] 输出（Output）： 根据任务相关性排序的 Top-K Skills。1-3？
- [ ] 研究目标（Goal）： 提高多语言环境下 Skill Selection 的准确率，skills 是否被正确执行（公式）
- [ ] 研究问题（Research Questions）：
  - [ ] RQ1： 不同检索方法（BM25、Embedding、RRF）的表现有何差异？
  - [ ] RQ2： 使用 LLM 进行 Query Rewriting（查询改写）Reranking 带来的准确率提升？
## **3. Methods to Be Implemented（研究方法）**

- Query Rewriting（查询改写）

- [ ] 使用预训练的小型 LLM 整理用户需求，提取任务目标和关键约束。
- [ ] 比较原始输入（无改写）、Zero-shot 和 Few-shot 改写。
- [ ] 可选：比较小模型和大模型的改写效果。

- Candidate Retrieval（候选检索）

- [ ] BM25： 基于关键词匹配检索 Skills。
- [ ] Multilingual E5： 利用预训练 Embedding Model 进行语义检索。
- [ ] RRF： 融合 BM25 和 E5 的检索排名，提高候选排序质量。

- Reranking（重排序，可选）不写proposal

- Evaluation（实验评估）

- [ ] 使用 LLM / Jev 对 Top-K 候选 Skills 进行相关性评分并重新排序。
- [ ] 使用相同的数据集和相关性标签，保证实验公平。 选skills candidates较少的task
- [ ] 准确率指标： Hit@1、Hit@5、MRR@20、NDCG@10。
- [ ] 效率指标： Latency（延迟）、Token Usage（Token 消耗）、Inference Cost（推理成本）。
- [ ] 消融实验（Ablation Study）： 分别比较有无 Query Rewriting、RRF 和 Reranking 时的性能差异。
Evaluation  : 用jev打分 （9.20， 融资20亿——看下怎么部署）

4. Dataset

[https://huggingface.co/datasets/pipizhao/SkillRouter-Eval-Core/raw/main/README.md](https://huggingface.co/datasets/pipizhao/SkillRouter-Eval-Core/raw/main/README.md)

https://arxiv.org/html/2608.04828v1

5. Estimation of computing resources (has to be executable within the course time)

rtx 4090

6.  Justified novelty (based on at least three papers published in the aforementioned top NLP, ML or CV venues in the past 3 years)

—-----------------------------------------------------------------------------

我仔细看了你们现在的六部分计划，并核对了数据集说明、GitHub 仓库以及几篇引用论文。

这个项目有可行性，而且比之前单纯比较 BM25、E5、RRF 更有研究价值。但目前存在几个比较关键的漏洞，如果直接按现有计划写 Proposal，老师可能会要求修改。

最主要的问题是：你们的 Motivation 已经改成了“长对话历史是否影响 Skill Selection”，但 Methods 仍然是原来针对单轮 Query Retrieval 的实验。两部分没有真正对应起来。

## **一、总体评估**

| **模块** | **当前判断** | **主要问题** |
| --- | --- | --- |
| 1. Motivation | 需要调整 | 文献能支持长对话的潜在问题，但不能直接证明 Skill Selection 会下降 |
| 2. Problem Definition | 需要统一 | 混合了长历史、多语言检索、Skill 执行三个不同研究目标 |
| 3. Methods | 缺少关键实验 | 没有定义如何生成、控制和使用历史会话 |
| 4. Dataset | 需要补充 | 现成 Benchmark 没有直接提供你们需要的长对话历史 |
| 5. Computing Resources | 不够具体 | 仅写 RTX 4090 不足以说明计算可行性 |
| 6. Justified Novelty | 尚未满足要求 | 三篇 Motivation 论文中，只有一篇已核实属于指定顶会 |

我认为你们最应该优先解决的是前三项。

## **二、最大的六个问题**

### **问题 1：Motivation 和 Methods 研究的不是同一个问题（构造历史会话+checkpoint?）**

你们现在的 Motivation 是：

当当前任务不变时，历史会话的长度和内容是否影响 Agent 选择正确 Skill？独立检索能否缓解这种影响？

这是一个关于 Conversation History Robustness（长对话历史鲁棒性） 的研究问题。

但目前的 Methods 主要是：

- [ ] 小 LLM Query Rewriting
- [ ] BM25
- [ ] Multilingual E5
- [ ] RRF
- [ ] 可选 Jev Evaluation

这些方法本身可以用于长对话研究，但你们尚未说明它们如何处理历史会话。

举个例子。

假设当前用户任务固定为：

"Review my Python code for security vulnerabilities."

实验条件：

Condition A

没有历史会话

Condition B

10K tokens 历史

Condition C

30K tokens 历史

Condition D

60K tokens 历史

如果你们的 BM25 / E5 始终只接收同一句当前请求，那么：

四种条件下它们的输入完全一样，检索结果也应该一样。

因此，不能用这样的实验来证明检索算法是否具有长对话鲁棒性。

但这不意味着独立 Retriever 没有价值。它可以作为一个不受无关历史干扰的稳定 Baseline。

你们真正要研究的是：

- [ ] 直接让 LLM 阅读完整历史并选择 Skill，会受到什么影响？
- [ ] 独立 Retriever 只读取当前请求，能否保持稳定？
- [ ] 当当前请求依赖历史内容时，小 LLM 能否从历史中提取必要信息，帮助 Retriever 找到正确 Skill？

建议：把上述三种方法明确设为不同的实验条件，而不是把它们全部默认串联成一条 Pipeline。

### **问题 2：历史会话可能是干扰，也可能是必要信息**

这是实验设计中最容易遗漏、但我认为最有研究价值的部分。

考虑两种任务。

场景 A：当前请求已经完整，不需要历史

历史中曾经讨论 PDF、Excel 和邮件。

当前请求：

Review my Python code for security vulnerabilities.

此时最好的方法可能是忽略历史，直接检索 Skill。

场景 B：当前请求不完整，必须依赖历史

历史中用户说：

I need to review my Python code for security vulnerabilities.

当前请求：

Can you help me with that now?

如果只拿当前请求做 BM25 或 E5 检索，就很难知道用户想做什么。

此时独立 Retriever 可能反而不如正确利用历史的 LLM。

因此，如果只研究无关历史，很容易得出一个相对平凡的结论：“忽略历史可以避免历史干扰”。

我建议将历史分成两类：

| **历史类型** | **定义** | **核心测试** |
| --- | --- | --- |
| Irrelevant / Distractor History | 历史内容与当前任务无关或具有误导性 | 系统能不能忽略干扰？ |
| Relevant / Required History | 当前任务必须依靠历史才能理解 | 系统能不能提取必要信息？ |

这会让你们的研究问题更有意义。

### **问题 3：你们的数据集没有直接提供长对话实验**

我核对了[ ](https://huggingface.co/datasets/pipizhao/SkillRouter-Eval-Core)[SkillRouter-Eval-Core](https://huggingface.co/datasets/pipizhao/SkillRouter-Eval-Core) 官方 README。

数据包括：

- [ ] 87 条任务描述
- [ ] 75 条默认参与评分的任务
- [ ] 24 条 Single-Skill 任务
- [ ] 51 条 Multi-Skill 任务
- [ ] Easy Tier：78,361 个候选 Skills
- [ ] Hard Tier：79,141 个候选 Skills
- [ ] `relevance.json`：正确 Skill ID 和分级相关性标签

但 README 没有说明存在你们需要的 10K、30K、60K tokens 的多轮会话历史。

![](https://docs.google.com/docs-images-rt/AIpPl2AT1yb4nUffnfdZtWAu6HjH8h33LHwnAadU6YYMuWFADFw9JZkyHBg3BBXg0a6qEuuEy6WpDN6RoTVzdMmFNDxxr2_SuA3u7hiN__aVYwxfyseIu74Jvw_b3sHhkNGP_smQgdKOQLWxk8Sb5EiqQ41iFf8hY58Q-Uxk=s2048?key=tfp2YLo48oK5Q6MTvVfdIg)

Hugging Face

因此，想研究长对话，必须增加一个新模块：

Controlled Conversation History Construction（受控历史会话构造）。

例如针对同一个 Task 构造三种历史：

- [ ] 无历史：只有当前请求。
- [ ] 无关历史：前面加入一些其他任务的对话。
- [ ] 相关历史：把当前任务的部分必要信息放在前面的会话中。

再进一步控制长度，如 0、4K、16K、32K tokens。

需要特别注意：不能通过重复同一句话来填充所有历史，因为这样可能不符合真实对话特征，也会引入明显偏差。

这个新构造的数据集，反而可以成为你们项目的重要贡献之一。

### **问题 4：不能同时声称研究 Skill Selection 和 Skill Execution（先选selection）**

你们的 Problem Definition 中写了：

提高 Skill Selection 的准确率，Skills 是否被正确执行（公式）。

这里涉及两个不同的评价目标。

|  | **Skill Selection** | **Skill Execution** |
| --- | --- | --- |
| 研究问题 | 选对 Skill 了吗？ | 选中后正确执行了吗？ |
| 输出 | Skill ID / 排名 | Agent 执行轨迹、文件或其他结果 |
| Ground Truth | 正确 Skill 标签 | 任务结果、执行规则、约束 |
| 指标 | Hit@1、Recall@K、MRR | Task Success、Compliance 等 |
| 实验复杂度 | 较低 | 明显更高 |

你们引用的[ ](https://arxiv.org/html/2608.04828v1)[Skill-Use](https://arxiv.org/html/2608.04828v1) 论文确实研究 Skill Trigger、Compliance 和 Boundary，但它有专门的 Docker 执行环境及基于执行轨迹的评分规则。

![](https://docs.google.com/docs-images-rt/AIpPl2AT1yb4nUffnfdZtWAu6HjH8h33LHwnAadU6YYMuWFADFw9JZkyHBg3BBXg0a6qEuuEy6WpDN6RoTVzdMmFNDxxr2_SuA3u7hiN__aVYwxfyseIu74Jvw_b3sHhkNGP_smQgdKOQLWxk8Sb5EiqQ41iFf8hY58Q-Uxk=s2048?key=tfp2YLo48oK5Q6MTvVfdIg)

arXiv

而 SkillRouter-Eval-Core 主要提供的是检索相关性标签，不是完整执行结果。

建议你们这门课只研究 Skill Selection / Retrieval，不研究 Skill Execution。

可以在 Proposal 中写：

We focus on skill selection rather than downstream skill execution.

这样既符合 NLP 课程要求，也能避免项目规模失控。

### **问题 5：Jev 打分不能替代 Ground Truth（数据集里有ground truth？）**

你们计划中写：

Evaluation：用 Jev 打分。

我建议把两者分开。

主要评估：Ground Truth

你们选用的 SkillRouter 数据集已经有 `relevance.json`，可以直接根据真实标签计算 Recall@K、MRR 等指标。

辅助评估：Jev / LLM-as-a-Judge

Jev 可以判断那些没有被 Ground Truth 标注、但看起来也适合该任务的 Skills。

但会有两个风险：

- [ ] Jev 本身可能判断错误，把不合适的 Skill 评为相关。
- [ ] 如果 Jev 既负责 Reranking，又负责最终评分，可能偏向自身的判断，造成不公平。

因此比较稳妥的做法是：

- [ ] 主指标始终基于原始 Ground Truth。
- [ ] Jev 仅用于分析疑似漏标案例。
- [ ] 如果增加 Jev Reranking，评估时不能依赖同一模型对自己排名的主观评分。
- [ ] 抽样人工复核 Jev 的准确性。

另外，你们写的“选 Skills candidates 较少的 Task”，应改成 选择 Ground Truth 中相关 Skills 数量为 1–3 的任务。

因为一个任务对应 1–3 个正确 Skills，不代表候选库里只有 1–3 个 Skills。

### **问题 6：Novelty 引用尚未满足课程要求（搜几篇文章加进去）**

我核实了你列出的三篇论文。

| **论文** | **发表情况** | **能否算入指定顶会三篇** |
| --- | --- | --- |
| LongFuncEval（2025） | 目前核实到 arXiv 版本 | 尚未证实合格 |
| LLMs Get Lost In Multi-Turn Conversation | ICLR 2026 正式论文 | 可以 |
| SKILL.state（2026） | 目前核实到 arXiv 预印本 | 尚未证实合格 |

其中 LLMs Get Lost In Multi-Turn Conversation 已经能在 ICLR 2026 官方 Proceedings 中找到，属于老师允许的 Venue。

![](https://docs.google.com/docs-images-rt/AIpPl2AT1yb4nUffnfdZtWAu6HjH8h33LHwnAadU6YYMuWFADFw9JZkyHBg3BBXg0a6qEuuEy6WpDN6RoTVzdMmFNDxxr2_SuA3u7hiN__aVYwxfyseIu74Jvw_b3sHhkNGP_smQgdKOQLWxk8Sb5EiqQ41iFf8hY58Q-Uxk=s2048?key=tfp2YLo48oK5Q6MTvVfdIg)

ICLR Proceedings

另外两篇目前只能作为背景参考，不能在未核实正式会议发表信息的情况下算进老师要求的三篇。

![](https://docs.google.com/docs-images-rt/AIpPl2AT1yb4nUffnfdZtWAu6HjH8h33LHwnAadU6YYMuWFADFw9JZkyHBg3BBXg0a6qEuuEy6WpDN6RoTVzdMmFNDxxr2_SuA3u7hiN__aVYwxfyseIu74Jvw_b3sHhkNGP_smQgdKOQLWxk8Sb5EiqQ41iFf8hY58Q-Uxk=s2048?key=tfp2YLo48oK5Q6MTvVfdIg)

arXiv

+1

还有一个问题：这三篇主要涉及长上下文 Function Calling、多轮对话退化、长程 Skill 执行状态管理。

它们能够支持你的 Motivation，但还不能充分支持你们 Query Rewriting + Independent Retrieval 的创新性。

你们还需要寻找近三年正式发表的论文，重点围绕：

- [ ] Conversational Query Reformulation
- [ ] Long-Context Retrieval / Context Distraction
- [ ] Tool or Skill Retrieval / Selection

并说明你们的方法与已有研究有什么不同。

## **三、我建议的修改版研究方案**

我建议不要完全推翻你们目前的工作，而是把原来的 Bilingual Skill Retrieval 项目升级成：

History-Aware Skill Routing: Evaluating the Impact of Conversation History on Skill Selection

中文：研究长对话历史对 Skill 选择的影响，以及独立检索和查询改写能否缓解这种影响。

核心研究问题可以收敛成：

当用户的当前任务保持不变时，历史会话的长度、相关性和干扰内容如何影响 Skill Selection？使用独立检索与 Query Rewriting 能否提高鲁棒性？

### **修改后的 Problem Definition**

- [ ] Input：历史对话 [Equation]、当前请求 [Equation]、固定 Skill Library [Equation]。
- [ ] Output：一个排序后的 Top-K Skill 列表。
- [ ] Ground Truth：每个任务对应的 1–3 个相关 Skills（筛选后）。
- [ ] Controlled Variables：当前任务、正确 Skill 标签、候选库和模型配置。
- [ ] Independent Variables：历史长度、历史相关性、请求语言、Routing 方法。
- [ ] Metrics：Hit@1、Recall@K、MRR、Latency、Token Cost。
- [ ] Scope：仅研究 Skill Selection，不评估 Skill 的实际执行。

如果包含多 Skill 任务，要注意 Hit@1 只表示第一名是否属于正确集合，不能说明所有需要的 Skills 都被找到。因此还应该报告 Recall@3，或者 Exact Set Match（最终选中的 Skill 集合是否与正确集合一致）。

### **修改后的 Methods**

Dataset：原始 Tasks + Ground Truth

Construct Conversation Histories

No History / Distractor / Relevant History

0K / 4K / 16K / 32K tokens（建议实验档位）

Compare Routing Methods

A. Context-aware LLM Selector

根据历史及当前请求，判断候选 Skills

B. Query-only Retriever

只使用当前请求进行 BM25 / E5 / RRF 检索

C. History-aware Query Rewriting + Retrieval

小 LLM 从历史与当前请求提取必要信息，再进行检索

Ground-Truth Evaluation

Accuracy / Recall / Ranking / Latency / Cost

这里有一个实现上的关键细节：

不能直接让 LLM 读完 8 万个 Skills 再选择。

对于 Context-aware LLM Selector，可以先使用统一的候选召回器构造例如 Top-20 或 Top-50 的候选集合，然后让 LLM 在相同候选中选择。

为了公平，可以同时报告：

- [ ] 固定候选集上的选择质量：比较 LLM 判断是否受到历史干扰。
- [ ] 完整 Pipeline 的效果：比较不同检索与改写方法最终能否找回正确 Skills。

否则，检索器和 LLM 面对的候选范围不同，结果很难解释。

### **推荐的三个实验**

| **实验** | **目的** | **最重要的对比** |
| --- | --- | --- |
| Experiment 1：History Length | 历史越长，Skill Selection 是否下降？ | 0K、4K、16K、32K |
| Experiment 2：History Relevance | 不同历史内容的影响是否不同？ | 无关历史 vs 必需历史 |
| Experiment 3：Routing Strategies | 哪种方法最稳健、成本最低？ | LLM Selector vs Query-only Retriever vs Rewriting + Retrieval |

如果时间紧张，我建议先用英文请求完成全部实验，再将中文、中英混合作为扩展。

因为你们现在已经增加了“历史长度 × 历史相关性 × 选择方法”三个维度，如果再完整交叉三种语言，实验数量会迅速增加。

## **四、Dataset 和 RTX 4090 是否足够？**

RTX 4090 适合运行部分本地 Embedding 和小型量化 LLM 实验，但不能仅凭 GPU 型号判断全部方案可行。

RTX 4090 通常有 24GB 显存。E5 这类 Embedding 模型和部分量化的小型 LLM 可以考虑本地运行，但 32K 甚至更长上下文会增加 KV Cache 的显存需求。

建议 Proposal 明确写出：

- [ ] 选定的 Embedding Model 和小型 LLM 名称。
- [ ] 使用的候选池（Easy 还是 Hard）。
- [ ] 预计任务数，以及过滤后实际保留多少。
- [ ] 每个任务生成几个历史条件。
- [ ] 每种方法的调用次数与预计 Token 总量。
- [ ] 使用本地 GPU 还是外部 API，以及预估费用。
- [ ] 通过小规模 Pilot 估计实际运行时间。

另外，73 或 75 个任务并不算多，尤其筛选 1–3 个相关 Skills 后可能更少。

因此建议使用 paired evaluation（同一任务在不同条件下配对比较）和 Bootstrap Confidence Intervals，而不是把一个任务的多个历史版本都当作独立样本。

还有一个重要的数据构造问题：如果你们利用某个任务的原始描述生成历史，再把其中一部分内容移动到过去的消息，那么需要检查新的“当前请求”是否仍然包含足够信息。否则你们比较的就不再是完全相同的当前任务条件。可以将“完整当前请求”和“依赖历史的当前请求”作为两个不同实验组。

## **五、现在最值得优先修改的地方**

按优先级排列的 Proposal 修改清单

统一研究问题：长历史如何影响 Skill Selection

明确区分无关历史与必须依赖的历史

设计历史生成方法和长度控制

将 Skill Execution 从主要研究目标中删除

定义 LLM Selector 公平的候选集合

明确 Ground Truth 为主、Jev 为辅助评估

核查三篇以上指定顶会论文并建立 Novelty 联系

补全 RTX 4090 上的模型、显存、时间与费用估算

0/8 项完成

## **六、我对你们最终研究方向的建议**

你们现在实际上有两个可以成立的研究方向：

| **方向** | **研究问题** | **工作量** |
| --- | --- | --- |
| A：Multilingual Skill Retrieval | Query Rewriting 能否提升多语言 Skill 检索准确率？ | 较低，已有大量代码可以复用 |
| B：Long-Conversation Skill Routing | 历史会话是否干扰 Skill 选择？独立检索能否缓解？ | 较高，需要设计新 Benchmark 条件 |

如果你们决定采用现在的 Long-Conversation Motivation，我更建议方向 B。

它的研究问题更清晰，也能将“历史会话构造”“独立 Skill Router”“小 LLM 查询改写”连成一个有逻辑的研究。

但要注意：独立检索不能自动解决所有长对话问题。 当当前请求完整时，它可以忽略无关历史；当当前请求需要历史才能理解时，它又必须有选择地利用历史。这种矛盾恰好是你们可以研究的核心。

最后，你们可以把整个 Proposal 的中心句定为：

We investigate how conversation history length and relevance affect skill selection, and whether lightweight query reformulation combined with independent skill retrieval improves robustness under limited computational resources.

这句话能够同时连接 Motivation、Problem Definition、Methods、Dataset 和 Computing Resources。

目前最应该先完成的不是新增 Jev 或 Random Forest，而是把历史条件设计出来，用少量任务做 Pilot，确认长历史确实造成了可以测量的差异。如果没有明显差异，你们仍然可以研究鲁棒性，但就不应该预设所有方法都会随历史长度下降。

# Paper_pre

1.intro

bg(seq, expensive)+Speculative Execution

不修改模型架构、不改变训练流程、不重新训练模型的情况下，加速推理过程

Fsj 1 2 4

zsy 3.1-3.4

Yy 3.5-3.6 (5) 6

最后定一下QA

# Tab 3

# **ECS 282 Final Project — Task Assignment**

**Project:** Skill Routing in Long Conversations: Query Rewriting and Independent Retrieval

## **Person A — Dataset, History Generation & Evaluation**

**Tasks:**

- [ ] Download and preprocess SkillRouter Eval Core (79,141 skills).
- [ ] Split benchmark tasks into development (~15) and test (~60) sets.
- [ ] Generate conversation histories:
  - [ ] Lengths: 500, 2,000, 4,000 tokens.
  - [ ] Types: Related and Unrelated.
  - [ ] Include No History (420 total conditions).
- [ ] Create 20 history-dependent requests.
- [ ] Implement evaluation metrics: Hit@1, Hit@5, MRR@20, NDCG@10.
- [ ] Analyze how history length and relevance affect retrieval accuracy.

**Deliverables:** Processed dataset, generated histories, evaluation scripts, and analysis results.

## **Person B — Skill Retrieval & Ranking**

**Tasks:**

- [ ] Implement BM25 keyword-based retrieval.
- [ ] Implement Multilingual E5 Base embedding retrieval.
- [ ] Precompute and cache embeddings for 79,141 skills.
- [ ] Implement Hybrid Retrieval using RRF:
  - [ ] Retrieve Top 100 from BM25 and E5.
  - [ ] Combine rankings using RRF (k=60).
  - [ ] Return final Top 20 skills.
- [ ] Enforce the 256-token retrieval input limit.
- [ ] Measure retrieval latency and compare BM25, E5, and Hybrid performance.

**Deliverables:** BM25, E5, and Hybrid retrieval modules, cached embeddings, and retrieval results.

## **Person C — Query Rewriting & Experiment Pipeline**

**2026-11-14 更新：** C 的查询改写改用 DeepSeek API，利用已有 API 余额，不要求本地部署生成模型。前文有关小型本地改写模型的讨论属于早期方案；正式报告按实际使用的 DeepSeek 型号描述，不能继续声称实验使用 Qwen2.5-3B-Instruct。具体模型 ID、版本及思考模式在查询改写设计中确定，并在正式实验中记录。

**Tasks:**

- [ ] Implement query rewriting using DeepSeek API (no local LLM deployment or training required).
- [ ] Design and compare instruction-only and few-shot prompts.
- [ ] Implement three input strategies:
  - [ ] Query Only: Current request only.
  - [ ] Fixed Window: Current request + recent history (256-token limit).
  - [ ] Query Rewriting: Use full history to rewrite the request.
- [ ] Integrate rewriting with the retrieval modules.
- [ ] Automate experiments across all history conditions and retrieval methods.
- [ ] Record rewriting API round-trip latency, token usage, API cost, and truncation rates.
- [ ] Compare the selected DeepSeek model with Gemma 3 4B IT on a limited subset if time and resources permit; this comparison is outside the core implementation.

**Deliverables:** Query rewriting module, baseline strategies, experiment runner, and cost analysis.

## **Implementation Plan**

| **Phase** | **Person A** | **Person B** | **Person C** |
| --- | --- | --- | --- |
| 1. Preparation | Prepare dataset | Set up retrieval models | Configure DeepSeek API and select model |
| 2. Implementation | Generate histories and metrics | Implement BM25, E5, RRF | Implement rewriting and baselines |
| 3. Testing | Validate histories and metrics | Test retrieval accuracy | Test rewriting and run pilot |
| 4. Integration | Provide test data and evaluation | Provide retrieval functions | Integrate the pipeline |
| 5. Experiments | Analyze history effects | Analyze retrieval performance | Run experiments and analyze costs |
| 6. Final Report | Dataset and evaluation sections | Retrieval section | Rewriting and experiments section |

## **Shared Responsibilities**

- [ ] Agree on input/output formats before implementation.
- [ ] Integrate and debug the complete pipeline together.
- [ ] Review experimental results and perform error analysis.
- [ ] Collaborate on the final report and presentation.

**Workload:** Approximately 1/3 per person, with adjustments based on actual implementation effort.

**GPU Requirements:**

- [ ] Person A: No GPU required.
- [ ] Person B: GPU recommended for E5 embedding generation.
- [ ] Person C: No local GPU required for core query rewriting; use DeepSeek API.

**Note:** Complete the core English experiments first. Chinese/mixed-language experiments and the limited Gemma comparison can be deferred if time or computing resources are insufficient.
