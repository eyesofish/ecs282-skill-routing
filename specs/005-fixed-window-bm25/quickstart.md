# 在 105 条临时 dev 案例上复现三种 BM25 输入策略

在本仓库根目录执行。先按 003 的「一次性准备」安装 Go、Python、B 的依赖，准备固定版本的 B 检出、E5 tokenizer 和 79,141 条 Hard 候选。下文沿用该指南的资产路径。案例来自 A 的 v3.3 临时数据，含 15 道题，每题都有无历史、相关与无关历史的 500、2,000、4,000 token 条件。该批数据用于开发调试，正式实验等待 #11 冻结历史。[资产准备](../003-dev15-bm25-baseline/quickstart.md) · [临时数据约定](../../data/stage2/provisional/README.md)

## 一条命令复现

```sh
python scripts/integration/run_dev105_bm25.py --retrieval-repo ../bm25-retrieval --model-dir ../bm25-assets/model --candidates ../bm25-assets/candidates.jsonl --rewrite-run specs/005-fixed-window-bm25/dev-replay --output-dir ../bm25-runs/dev105-first
```

命令在新目录运行 Query Only 和 Fixed Window，用随代码保存的 105 条真实 DeepSeek 改写独立调用 B 的 Python 接口，逐一核对 2,100 个名次，再验证三个策略各自的严格评分和配对结果。复现所需的案例、候选库、tokenizer 和 B 代码均按内容或 Git 版本核验。这个入口无需 API 密钥。

需要采集新改写时，给当前进程设置 `DEEPSEEK_API_KEY`，移除 `--rewrite-run` 及其参数，指定全新的输出目录。该模式向 DeepSeek 发送 105 条含当前请求和对应历史的改写请求。默认模型为 `deepseek-flash`，提示版本为 `standalone-en-v1`，温度为 0，关闭思考，输出上限为 128 tokens。服务端模型可能更新，精确复跑本轮时使用上面的离线命令。

## 256-token Fixed Window 如何取舍

1. 把当前请求原文放在开头。若历史为空，或当前请求按 B 的策略已占满 256 tokens，直接交给 B。超长请求与 Query Only 同样从右端截断。
2. 从最近一条历史消息向前取，拼接时按原始时间顺序排列。每条消息以换行、角色和空格开头，如 `\nuser: `。每加一条，都用 B 的 `prepare_query` 检查完整拼接文本。256 包含 `query: ` 前缀、角色标记及模型特殊 tokens。
3. 遇到第一条放不下的消息，按 E5 tokenizer 给出的原文位置尝试保留该消息的末尾，再次核算完整输入。连角色和正文片段都装不下时，只保留此前已选的消息。

审计中的 `window.assembled_query` 是交给 B 的原文，`effective_query` 是 B 解码、规范化后用于 BM25 的文本。`window.history_clipped` 记录取窗时舍弃历史的情况。`truncated` 记录 B 收到查询后是否又按模型预算截断。两者可以分别发生。

## 从哪里核验

| 输出目录内的路径 | 内容 |
| --- | --- |
| `result.json` | 整体验收状态、输入身份、依赖版本、各阶段的成功或失败原因。 |
| `<strategy>/runner/` | 105 条排名、逐题查询审计与运行配置。预测遵循 A 的 v1 格式，按原始技能 ID 保留前 20 名。 |
| `<strategy>/evaluation.json` | A 的原样严格报告，含覆盖数、错误、缺失、逐题与汇总指标。 |
| `query_rewriting/rewrites.jsonl`、`query_rewriting/replay-parity.json` | 可直接交给 B 的冻结查询，以及每个名次的复验结论。原始 API 调用信息保存在 `query_rewriting/runner/query-audit.jsonl`。 |
| `paired.csv` | 每个 `case_id` 一行，含三种策略的首位 ID、A 的四项指标、每对排名首次分歧的位置及 top-20 交集大小。首次分歧留空表示 20 个位置全部相同。 |
| `comparison.json` | 无历史等价核验、历史裁剪计数、原始 DeepSeek token 用量与累计 API 耗时，以及可回查的案例。 |

三份严格报告和配对表保存在指定的本地输出目录。仓库中的 `dev-replay/` 保存本轮改写分支的输入审计、对照排名和配置，供组内离线复验。API 耗时是原始调用的网络往返累计时长，离线回放不会产生新的 API 用量。

本轮的覆盖数、复验记录和可回查的案例见[验收记录](validation.md)。
