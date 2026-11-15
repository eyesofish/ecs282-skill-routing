# A / B / C 接口草案

状态：已发布到 [GitHub Issue #2](https://github.com/eyesofish/ecs282-skill-routing/issues/2) 征求 A/B 反馈。当前分工提案为 A 负责历史生成（包括模型调用与脚本）、C 负责历史使用策略和查询改写。接口细节仍是讨论稿，不代表三人已确认；字段与文件名是本项目提案，不是上游数据集原有格式。

模块分工：A = @Fan-1988，B = @serena-0，C = @eyesofish。

目的：让 A、B 可以继续使用 Python，让 C 使用 Go 编排实验，并由 C 负责跨语言适配。

2026-11-14 更新：C 确认第一轮按 A/B/C 在同一台机器上运行考虑，并接受文件交接、Go 启动 Python 子进程和 JSONL 通信的设计方向。此方向待 A/B 反馈，讨论集中在 Issue #2。自有程序同机运行不要求外部模型服务也部署在本机。

## 1. 谁依赖谁

| 方向 | 交付内容 | 提供方负责 | 使用方负责 |
| --- | --- | --- | --- |
| A → B | 候选 skill 库及版本信息 | A 固定数据版本、保留原始 skill ID | B 建索引、缓存，记录使用的候选库版本 |
| A → C | 不带答案的实验样例 | A 准备当前请求、历史、样例 ID、数据划分 | C 按策略生成检索 query |
| C → B | 检索请求 | C 指定 query、方法、top_k | B 检索，返回有序 skill ID |
| B → C | 检索结果及处理信息 | B 返回排名、实际检索文本与截断信息 | C 将结果关联到实验样例并保存 |
| C → A | 预测文件及运行配置 | C 保存成功和失败记录 | A 与独立标签关联，计算指标 |

```text
A 候选库 ───────────────────→ B 建索引
A 实验样例 → C 选择输入策略 → B 检索 → C 保存预测 → A 评估
A 答案标签 ─────────────────────────────────────→ A 评估
```

A 的评估代码可以由 C 自动启动；职责上的“C → A”不意味着每次都需要人工交接。

## 2. A → B：skills.jsonl 与 dataset_manifest.json

候选记录保留 `skill_id`、`name`、`description`、`body`。ID 不重编、不依据是否正确来过滤候选。原始 source 可以保留作审计元数据，但不能作为相关性特征。

manifest 至少记录 dataset_id、数据集 revision、tier、候选文件校验值、候选总数；B 的索引记录同一版本信息。

B 负责将候选记录转换为索引文本。name/description/body 的组合及候选文本截断策略需要统一确认，记录在索引配置中。A 不为 BM25、E5 分别生产不同候选池。

建议先用 Hard，与 PRD 的 79,141 候选规模一致。少量候选可以用于连通性检查，必须标注为 smoke 数据，不能当成正式评估结果。

## 3. A → C：cases.jsonl

机器可读的单案例合同见 [case.schema.json](../contracts/case.schema.json)。这是 C 在 plan 阶段补充的共享草案，供 A/C 对照；它不要求 A 更换语言。Schema 之外还需检查重复 JSON 键、全空白文本、重复案例编号、跨 dev/test 及文件大小。当前 C 的本地 Go 输入层已按此合同更新并通过测试，本轮验收和交接见 [C_HANDOFF.md](C_HANDOFF.md)；文件交付格式没有因此改变。

一行代表一个原始任务在一个历史条件下的输入。下面当前请求是中文缩写演示；正式英文样例应保留完整原文。

```json
{
  "case_id": "3d-scan-calc__no-history__v1",
  "task_id": "3d-scan-calc",
  "split": "dev",
  "condition_id": "no-history",
  "current_request": "根据 STL 扫描和材料密度计算零件质量。",
  "history": []
}
```

- `case_id`：该数据版本内唯一标识；同一任务的不同历史实例必须有不同 ID。
- `task_id`：对应原始标签的关联键；Go 程序只用它关联记录，不把它放入模型 prompt。
- `condition_id`：引用 manifest 中的历史条件定义，不靠解析 case_id 推断实验条件。
- `history`：按发生顺序排列的消息数组；初版消息结构为 `{"role":"user","content":"..."}` 或 assistant。同一字段结构用于所有策略。
- `current_request`：最新用户请求，单独存放，不再重复追加到 history。
- 无历史用空数组，不用 null。禁止携带 `skill_names`、正确 skill ID、相关性标签。
- A 负责数据清理；C 在开始检索前检查整份案例文件。缺少必需字段、已约定字段类型或值不合法、重复编号、跨集合混用或携带已知答案字段时，整批拒绝并报告可定位的错误，不发起检索、不生成新结果、不修改原文件。未知字段默认接受并保留；再次序列化同一案例时也应保留，但业务只使用约定字段，未知字段不进入模型或检索输入。C 不自动补值、修补格式或跳过坏案例。新增字段要参与业务时再更新接口约定。这条兼容规则已在 C 本地输入层实现并测试，本轮验收和交接见 [C_HANDOFF.md](C_HANDOFF.md)。
- A 负责历史生成所需的模型调用、prompt、脚本、长度与质量检查，并保存固定历史；生成模型与资源方案由 A 提出、团队协调。C 负责查询改写模型，不在每次运行时随机重建历史。
- 同一 task_id 派生的所有案例属于同一个 dev/test 集合。依赖历史的改写请求应保留原任务目标，并经人工核查，才能沿用其标签。
- 条件定义记录相关性类别、目标长度、实测长度、生成参数和用于计数的 tokenizer 版本；具体长度口径待确认。

C 的查询改写方案（2026-11-14 与 C 确认）：改用 DeepSeek API，利用 C 已有的 API 余额，替代原先的 Qwen2.5-3B-Instruct 方案。由 Go 直接调用 HTTP API，不要求本地部署生成模型，也不必为调用 API 单独增加 Python 中转。当前模拟运行器仍离线运行；真实 API 接入属于后续查询改写功能。

具体模型 ID 与思考模式在后续查询改写设计中确定。正式比较应固定并记录服务商、请求的模型 ID、当时公布的版本、调用日期、prompt 和生成参数，保存改写结果及用量；服务商更新模型别名时应分开标记实验批次，不能声称同一别名永久对应同一模型。API 调用耗时包含网络与服务端等待，不标作纯模型推理耗时。长历史是否容得下需按选定模型核对。此次更换不替 A 决定历史生成模型，也不改变 B 的 E5 检索模型要求。

已核对 [DeepSeek 官方接口文档](https://api-docs.deepseek.com/)和[模型列表](https://api-docs.deepseek.com/quick_start/pricing/)（2026-11-14）：支持 HTTP Chat Completions 接口。接入时从环境变量 DEEPSEEK_API_KEY 读取密钥；自动化单元测试使用模拟响应，真实 API 留给小规模联调与实验。此处仅记录方案，尚未配置密钥或发起付费调用。

候选和标签有 `gt/` 前缀，这是原始 ID，系统不能据此前缀优待候选；返回 ID 仅用于标识与评估。

## 4. C → B：检索请求；B → C：检索响应

候选库在检索器初始化时加载一次，不随每条请求重复传输。请求示例使用占位 ID 与示意 query：

```json
{
  "request_id": "run-demo__case-001__query-only__bm25",
  "query": "Calculate mass from an STL mesh and material density",
  "method": "bm25",
  "top_k": 20
}
```

B 接收已由 C 选择策略形成的 query，不负责读取完整历史、决定输入策略或接触答案。

成功响应示意，排名不代表真实运行结果：

```json
{
  "request_id": "run-demo__case-001__query-only__bm25",
  "status": "ok",
  "ranked_skill_ids": ["gt/mesh-analysis"],
  "effective_query": "Calculate mass from an STL mesh and material density",
  "query_tokens_before": 14,
  "query_tokens_after": 14,
  "truncated": false,
  "retrieval_latency_ms": 12.0
}
```

此处 tokens、耗时与仅一项结果均为格式演示。真实候选数足够时，返回恰好 top_k 个结果；不足时返回 min(top_k, pool_size) 个并记录池规模。

- `method` 初步使用 bm25、e5、rrf；top_k 必须是正整数，实验初版固定 20。
- 返回顺序就是排名，最相关项在前。ID 必须属于当前候选池，且不得重复。
- 最小接口不要求分数，避免混用 BM25、余弦和 RRF 的不同分值尺度。
- 不支持的方法、模型失败、索引未准备好等返回 status=error、request_id、明确的 error.code 与 error.message，不伪装成成功的空排名。
- 检索耗时记录 B 的本地检索阶段；C 另记调用总耗时，索引构建和模型加载不混入每次检索耗时。批处理的耗时统计另行约定。
- B 执行 PRD 中的最终 256-token 输入限制，并返回实际生效文本。具体 tokenizer、前缀是否占预算、超长 query 截断方向待确认。
- C 的 Fixed Window 需要按相同口径构造窗口。C 可调用共享 Python 预处理能力，避免 Go 与 Python 各写一套 token 规则。

B 先提供可直接调用的 Python 检索函数，C 负责 Go/Python 适配。

按同机运行前提，建议第一轮由 Go 启动一个在本次运行期间持续工作的 Python 子进程，通过标准输入/输出交换 JSONL：Go 写一行请求，Python 返回一行响应。第一轮顺序处理请求；索引和模型在进程中复用，不为每条请求重新加载。

C 负责把 B 的检索函数包装成上述读写入口；B 可以直接调用自己的函数进行开发和测试。标准输出只写响应，日志写到标准错误；每条响应及时刷新，并携带对应的 request_id。进程启动、退出和超时的具体规则在适配功能的设计中补充。本段是接口提案，不属于当前模拟运行器的实现范围。

## 5. C → A：predictions.jsonl、run_config.json

每条预测至少包含 run_id、case_id、strategy、method、status。成功记录带 ranked_skill_ids；失败记录带 error。strategy 为 query_only、fixed_window、query_rewriting 之一。

run_config 记录 schema_version、dataset_version、候选库/索引版本、所选案例、策略与检索方法、模型/tokenizer revision、prompt 版本、生成参数、随机种子和代码版本。

A 按 case_id 找到 task_id 与条件，再关联独立标签。预测的唯一键为 (run_id, case_id, strategy, method)，重复或未知 ID 必须报错。

每个预定实验组合都要有结果或显式失败记录。A 必须检查缺失、失败和无效 ID，报告完成数与失败数；不得静默丢弃后报告成完整实验。正式比较前应完成全部预定案例，未完成结果标注为 partial。

建议沿用上游 core 评估：排除 generic_only，正确集合采用 core_gt_ids（缺失时回退 gt_skill_ids），分级 nDCG 使用 relevance；具体指标公式仍需 A 明确记录。dev/test 在同一 task_id 层面划分，不按历史条件随机拆分。

## 6. 第一轮交付与待讨论事项

第一轮：A 提供 3–5 条 dev 无历史案例、候选数据与独立标签；B 提供 BM25；C 实现 Query Only 并保存预测；A 输出可核对的指标。样例中的真实标签只供人工验收和评估读取。

待讨论：

1. 当前分工提案：A 生成历史，C 决定如何使用历史，B 只检索；A/B 对实现困难或资源需求在 Issue #2 反馈。
2. 候选索引使用哪些文本字段？
3. 历史长度与 256-token 检索限制分别怎样计数、截断？
4. 第一轮按同机运行考虑，建议 C 用持续运行的 Python 子进程 + JSONL 适配 B；待 A/B 反馈，确定启动入口与异常处理规则。
5. A/B 的首次交付日期及联调日期。

职责说明及需要 A/B 反馈的事项已发布到 GitHub Issue #2，并 @ 两位负责人。后续汇总回复更新本稿；未确认事项保留 proposal 标记，不能写成已达成团队共识。

来源：[数据集](https://huggingface.co/datasets/pipizhao/SkillRouter-Eval-Core)、[官方评估实现](https://github.com/zhengyanzhao1997/SkillRouter/blob/main/src/evaluate_predictions.py)、本仓库 PRD 的 A/B/C 分工。
