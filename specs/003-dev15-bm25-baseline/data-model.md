# 15 题 BM25 基线的数据与验收证据

## 固定输入

| 实体 | 标识与用途 | 有效条件 |
| --- | --- | --- |
| 开发案例 | `case_id` 标识一题，`task_id` 供 A 关联答案。B 与 C 各自从案例读取原始 `current_request`。 | 固定文件含 15 个不同的 `case_id`，全部满足 `split=dev`、`condition_id=no-history`、`history=[]`。 |
| Hard 候选库 | `skill_id` 是库内唯一的非空字符串。排名保留其原始值及大小写。 | 文件含 79,141 条候选，行序属于输入身份。两路均使用 A 清单中同一份候选文件。 |
| 检索设置 | 两路共用同一 B 版本、tokenizer 文件及其查询截断规则，取前 20 名。 | 审计信息可以保存生效的查询和截断数。B 直调从原始请求独立计算排名。 |
| 评分答案 | A 从 `data/stage2/dev_gold.jsonl` 按 `task_id` 配对。 | 答案文件仅交给 A 的评分进程。查询、参考排名和预测的数据结构均没有答案字段。 |

固定案例文件是 `data/stage2/dev_no_history_cases.jsonl`。在 A 的 `e377ece` 版本，其 LF 形式的 SHA-256 为 `9c1c5a48af6f8eeb4aac80a93dd0fba3cd120cd37e24b1c96f188a95b9b45743`。预期题号集合来自这份经过核验的文件。候选 SHA-256 取自同版本 `data/manifests/eval_core_hard.json` 的 `output.sha256`。两项均按文件原始字节核对。

## 排名记录

- **C 预测**写入 `runner/predictions.jsonl`，每个预期案例一行，遵循 [A 的 v1 预测合同](../../contracts/v1/prediction.schema.json)。`schema_version` 是字符串 `"1.0"`。同一次运行使用同一 `run_id`，以及 `strategy=query_only`、`method=bm25`。成功时 `ranked_skill_ids` 是 20 个互不重复的库内原始字符串，按检索顺序排列。单题检索失败时记录 `status=error`、空数组及非空错误原因。
- **B 直调参考**写入 `reference.jsonl`。每行仅含字符串 `case_id` 和有序字符串数组 `ranked_skill_ids`。从 B 的实际返回中按原顺序提取 20 个原始 ID，适用与 C 成功预测相同的长度、唯一性和库内归属校验。参考生成失败须记录在本轮结果中。
- **逐题对照**读取已经落盘的 C 预测和 B 参考。两边分别检查重复题号、缺题和多题，然后按预期 `case_id` 配对，忽略文件行序。合法列表从第 1 名比到第 20 名。`parity.json` 用 `status`、`expected_cases`、`compared_cases`、`compared_positions`、`mismatch_count` 和 `differences` 记录结论、实际覆盖及差异。名次不同的题至少保留第一处差异的名次、C 的 ID 和 B 的 ID。缺行或非法列表单独记录，不能计入已比较的 20 个位置。

## 一轮运行的状态与文件

每轮独占一个新输出目录。在目录已存在或无法安全创建时，命令返回非零，保留原目录。所有核验均引用本轮路径。

| 相对运行目录的文件 | 生产者 | 用途 |
| --- | --- | --- |
| `runner/predictions.jsonl`、`runner/query-audit.jsonl`、`runner/run_config.json` | C 运行器 | 交给 A 的预测、题级查询审计、C 的运行状态及输入指纹。 |
| `reference.jsonl` | B 独立直调 | 从同一组 15 条原始请求生成的参考排名。 |
| `parity.json` | 对照程序 | 比较 C 和参考排名的覆盖情况及逐题差异。 |
| `evaluation.json` | A 严格评分器 | 当前 C 预测的评分原件，包括逐题状态、总数、汇总指标和校验错误。 |
| `result.json` | 基线命令 | `run_id`、`overall`（`passed` 或 `failed`）、`stages`（`preflight`、`runner`、`reference`、`parity`、`scoring`）、原因和可用证据相对路径。记录实际代码版本、输入与 tokenizer 指纹，或引用本轮包含这些值的审计文件。 |

环节结果用 `passed`、`failed`、`not_run` 表达。`failed` 表示已经执行并观测到错误。`not_run` 表示前置输入不可用，并注明原因。原始文件可能因前序失败而没有生成。只要 C 已发布本轮预测，就可独立调用 A 评分，即使直调参考生成或排名核验失败。字段含义见[命令与证据合同](contracts/baseline-cli.md)。

**排名通过**要求两份记录各自恰好覆盖预期 15 题，15 对合法列表的 300 个位置全部相等。**评分通过**要求 A 的退出码为 0、`incomplete_policy=error`、`complete=true`、运行标识与本轮一致。`expected`、`predictions_received`、`success` 均为 15，`error`、`missing`、`invalid`、`unexpected` 均为 0，`validation_errors=[]`，且 Hit@1、Hit@5、MRR@20、NDCG@10 均为有限数值。

输入、C 预测、B 参考、排名对照、严格评分及最终证据写入全部成功后，命令才以 0 退出。任一环节失败或未运行，整体均失败并返回非零。已取得的独立评分或排名诊断仍可查看。写盘中断不能留下表示本轮通过的摘要。
