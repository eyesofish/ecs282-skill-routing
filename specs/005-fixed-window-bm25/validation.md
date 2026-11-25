# Issue #12 开发验收记录

2026-11-21（美国太平洋时间），C 在 A 的 105 条 v3.3 临时 dev 案例上完成三策略 BM25 对照。真实改写采集使用 `main` 的 `a34eb9b`，运行 ID 为 `dev105-deepseek-v33-005`。随后在干净的 `529dbfd` 上运行离线复现命令，读取随分支保存的原始改写记录。正式实验的数据冻结由 #11 跟进。[复现命令](quickstart.md) · [数据使用范围](../../data/stage2/provisional/README.md)

| 策略 | A 预期 / 收到 / 成功 | 每条不同的原始 ID 数 | 错误 / 缺失 / 无效 / 意外 |
| --- | --- | --- | --- |
| Query Only | 105 / 105 / 105 | 20 | 0 / 0 / 0 / 0 |
| Fixed Window | 105 / 105 / 105 | 20 | 0 / 0 / 0 / 0 |
| DeepSeek Query Rewriting | 105 / 105 / 105 | 20 | 0 / 0 / 0 / 0 |

三份报告均采用 A 的 `incomplete_policy=error`，记录 `complete=true`、`validation_errors=[]`。一条命令的所有阶段通过，退出码为 0。每题按 `case_id` 对齐，`paired.csv` 共 105 行数据。以下是对输入和复现链路的单独核验。

- 无历史的 15 组中，Fixed Window 与 Query Only 的生效文本和全部 300 个排名位置逐一相同。Query Only 在每题的七种条件下也与 003 独立调用 B 的原始排名相同，共 2,100 个位置。
- 90 条带历史的案例都发生了历史裁剪。48 条保留了最近的历史，其中 44 条最早保留的消息只保留末尾。其余 42 条带历史的案例来自 7 道当前请求自身已经超出预算的题目，运行器将完整预算用于当前请求。用 B 的 tokenizer 复验了两种本地策略的 210 条生效文本、截断标志和 token 数。
- DeepSeek 返回 `deepseek-flash` 共 105 次成功响应，输入 269,157 tokens，输出 3,213 tokens，API 往返耗时合计 95.29 秒。独立调用 B 重放保存的 105 条改写，全部 2,100 个名次相同。

## 三个可回查的例子

在输出的 `paired.csv` 按下表的 `case_id` 找到同一题的三个首位 ID、逐题指标与排名差异。在对应策略的 `runner/query-audit.jsonl` 可查看输入全文。

| 案例 | 从审计中可见的差别 |
| --- | --- |
| `adaptive-cruise-control__related-4000__v1` | 当前请求已占 848 tokens。Fixed Window 和 Query Only 使用相同的前 256 tokens，得到相同的 20 个 ID。DeepSeek 将请求压缩为包含 PID 控制器、模拟器和传感器数据的短查询。 |
| `citation-check__related-4000__v1` | 当前请求占 215 tokens。Fixed Window 保留了最后一条消息谈论文标题清洗的末尾。改写则明确提取 BibTeX 输入、标题排序和 JSON 输出，三种检索的首位 ID 各不相同。 |
| `fix-visual-stability__unrelated-4000__v1` | 当前任务是修复 Next.js 页面抖动，最近三条消息却在谈 `problem.json` 和输出路径。Fixed Window 收入了这些无关内容，首位为 `other/file-safety`。改写回到布局偏移与 CLS；Query Only 只检索原始页面修复请求。 |

## 复跑与回归

本轮使用 `../dev15-b-reference`、`../stage1-bm25/model` 与 `../stage1-bm25/candidates.jsonl` 三项资产，离线输出位于 `../dev105-bm25-runs/first`。复跑可使用不同的绝对路径。`query_rewriting/rewrites.jsonl` 的 SHA-256 为 `2f2e1cc633eec39713be75f52e7b6684b14cabecb6f132164582278e34f9c7f0`，`paired.csv` 为 `d79bf473470841fd6f9763bfeceb317c743340993ea4cec06bf3618a4c5bd4c1`。逐题指标和详细排名保存在开发输出目录。

Windows 全仓 159 个 Python 测试通过。Windows 与 WSL（Go 1.22.2）均通过 `go test -count=1 ./...`，Windows 通过 `go vet ./...`。新增测试覆盖空历史、超长请求和历史、Unicode、预算边界、配对错位、缓存身份与排名不匹配，以及离线阶段失败时跳过后续付费调用。
