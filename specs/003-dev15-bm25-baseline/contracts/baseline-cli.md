# Dev15 BM25 命令合同

从集成仓库根目录执行以下命令。首次运行所需的依赖和资产见[复现指南](../quickstart.md)。

```sh
python scripts/integration/run_dev15_bm25.py --retrieval-repo ../bm25-retrieval --model-dir ../bm25-assets/model --candidates ../bm25-assets/candidates.jsonl --output-dir ../bm25-runs/first
```

## 调用与输入

| 参数 | 约定 |
|---|---|
| `--retrieval-repo` | 包含 `skill_retrieval/` 的 B 检出。HEAD 为 `e37ffff7a6b27c256b023fd8f1659e0f7fb5248e`，该包与固定提交一致。两条检索路径均从该检出加载。 |
| `--model-dir` | `intfloat/multilingual-e5-base` 在 `d128750597153bb5987e10b1c3493a34e5a4502a` 的本地 tokenizer。校验 config、tokenizer、tokenizer_config、special_tokens_map 四个 JSON 和 sentencepiece.bpe.model 的固定 SHA-256，排除额外的 tokenizer 覆盖文件。文件名和准备方式见[复现指南](../quickstart.md)。 |
| `--candidates` | A 固定 Hard 库 JSONL。按跟踪清单 `data/manifests/eval_core_hard.json` 校验 79,141 条及文件字节指纹，保持原始行序。 |
| `--output-dir` | 本次新目录，由总入口独占创建。路径已存在时退出，原有内容保持完整。 |

入口固定使用 `data/stage2/dev_no_history_cases.jsonl`、`query_only`、`bm25` 及 top 20。案例按文件原始字节验证 SHA-256 `9c1c5a48af6f8eeb4aac80a93dd0fba3cd120cd37e24b1c96f188a95b9b45743`，并确认 15 个唯一 `case_id`、`split=dev`、`condition_id=no-history`、`history=[]`。运行器与直调只消费请求文本，A 的独立评分子进程接收 dev gold。

预检使用以下已核对的 tokenizer 文件指纹。下载工具在目录中创建的缓存元数据可以保留；额外的 `added_tokens.json` 会改变 tokenizer 的加载输入，应报告资产不匹配。[固定上游快照](https://huggingface.co/intfloat/multilingual-e5-base/tree/d128750597153bb5987e10b1c3493a34e5a4502a)

| 文件 | SHA-256 |
|---|---|
| `config.json` | `9dab198f24c8c0879e481cf7822005d5ecbceedbacb390ffafa594e28d31bac4` |
| `sentencepiece.bpe.model` | `cfc8146abe2a0488e9e2a0c56de7952f7c11ab059eca145a0a727afce0db2865` |
| `special_tokens_map.json` | `06e405a36dfe4b9604f484f6a1e619af1a7f7d09e34a8555eb0b77b66318067f` |
| `tokenizer.json` | `62c24cdc13d4c9952d63718d6c9fa4c287974249e16b7ade6d5a85e7bbb75626` |
| `tokenizer_config.json` | `efb5c0d09722e5fe59a462cd2a9976ee216d55b037597d997cd3fe833216da15` |

## 与现有入口的参数对应

下表以 `OUT` 代表本轮新目录，`CASES` 代表固定案例文件，`B`、`POOL`、`MODEL` 代表已验证的三个资产路径。编排器解析成绝对路径，按参数数组启动子进程，使含空格的路径能完整传入。

| 环节 | 调用约定 |
|---|---|
| C 运行器 | 在集成仓库构建 `./cmd/runner`。将 `--input CASES --output-dir OUT/runner --run-id RUN_ID --retriever bm25 --strategy query_only --top-k 20 --retrieval-repo B --python PYTHON --candidates POOL --model-dir MODEL --retrieval-timeout 5m` 传给生成的可执行文件。`PYTHON` 为外层命令的 `sys.executable`。 |
| B 独立直调 | 新进程直接从 B 检出导入 `SkillSearch`，调用 `from_paths(candidates=POOL, model_dir=MODEL, revision=固定版本, cache_dir=None)` 一次。对原始案例调用 `search(current_request, method="bm25", top_k=20)`。 |
| A 严格评分 | 从集成仓库根目录用同一解释器执行 `-m src.evaluation.evaluate_predictions --cases CASES --gold data/stage2/dev_gold.jsonl --predictions OUT/runner/predictions.jsonl --candidates POOL --incomplete-policy error --output OUT/evaluation.json`。 |

## 证据文件

| 文件（相对本次输出目录） | 内容与用途 |
|---|---|
| `runner/predictions.jsonl` | C 发布且 A 实际读取的 v1 预测。用 `case_id` 对齐；成功行须含 20 个唯一、合法且有序的原始 ID。 |
| `runner/query-audit.jsonl`、`runner/run_config.json` | C 的逐题诊断和最终运行摘要。核对检索配置、输入身份、成功数、完成状态和 `simulated=false`。 |
| `reference.jsonl` | 每个成功直调案例写 `case_id` 和 `ranked_skill_ids`，顺序为直接调用 B 所得顺序。运行器的传输结果不参与生成此文件。 |
| `parity.json` | 本轮排名核验的 `status`、`expected_cases`、`compared_cases`、`compared_positions`、`mismatch_count`、`differences`。逐题按从 1 开始的名次核对。 |
| `evaluation.json` | A 的原样严格报告。A 可以因输入错误退出而没有生成文件，此时记录评分失败。 |
| `result.json` | 最后发布的验收结论。记录 `run_id`、`overall`、`stages`、可定位的原因、资产与代码身份、解释器/依赖版本及相对证据路径。每次运行使用独立的 `run_id`。 |

## 判定

- `stages` 分别记录 `preflight`、`runner`、`reference`、`parity` 和 `scoring`。每项 `status` 为 `passed`、`failed` 或 `not_run`，失败或跳过带原因。总入口检查进程退出状态及本轮输出内容。
- **排名**：先检查两侧有无缺题、额外题、重复题号、无效行或非法 ID。完整且有效的题对才计入 `compared_cases`，对应的 20 个位置计入 `compared_positions`；在这些位置统计不同 ID 的总数 `mismatch_count`。结构问题另外写入 `differences`，即使不同位置数为 0 也会使核验失败。每个排名不同的题记录 `case_id`、首个不同名次、C 值和直调值。只有 15 题、300 个位置、零差异且无结构错误才通过。
- **评分**：在集成仓库用 `--incomplete-policy error` 运行 A。要求退出码 0、`run` 对应本次 ID/策略/方法、`complete=true`、`incomplete_policy=error`、`validation_errors=[]`。`counts.expected`、`predictions_received`、`success` 均为 15，`error`、`missing`、`invalid`、`unexpected` 均为 0。`aggregate` 中 Hit@1、Hit@5、MRR@20、NDCG@10 必须为有限数值。
- **失败与退出**：有本轮 C 预测时，直调、排名或 C 的部分失败均不能挡住独立评分。若直调生成了部分参考，排名核验仍指出缺失题号。缺少必需文件时，相应后续阶段标为 `not_run`。所有阶段通过才发布 `overall=passed` 并返回 0；其他情况返回非零。已取得新目录且能写盘时发布失败摘要。中断留下的部分文件不能代替最终结论。
