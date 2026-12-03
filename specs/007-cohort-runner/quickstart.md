# 运行一批案例的九组检索

在仓库根目录运行以下命令。环境、B 的检出、候选库、模型和全库向量缓存沿用 [006 的准备步骤](../006-dev105-retrieval/quickstart.md)。每次运行使用新的输出目录。

## 用开发数据离线演练

下面使用仓库内已经配对的 105 条临时开发案例和 DeepSeek 改写记录。演练涵盖 Query Only、256-token Fixed Window、Query Rewriting 与 BM25、multilingual E5、RRF 的九种组合。

```sh
python scripts/integration/run_cohort_matrix.py --cohort dev --cases data/stage2/provisional/dev15_v3.3_cases.jsonl --rewrite-run specs/005-fixed-window-bm25/dev-replay --retrieval-repo ../bm25-retrieval --model-dir ../bm25-assets/model --candidates ../bm25-assets/candidates.jsonl --cache-dir ../bm25-assets/full-e5 --output-dir ../runs/dev-rehearsal
```

## 在 A 冻结案例后采集改写

先用 A 发布的 SHA-256 核对收到的案例文件。正式实验按两批运行。

| `--cohort` | 输入 | 九组都成功时交付 |
| --- | --- | --- |
| `main` | 60 道完整请求，每题 7 种条件，共 420 条 | 9 份预测，每份 420 条 |
| `diagnostic` | 20 道依赖历史的请求，每题 4 种条件，共 80 条 | 9 份预测，每份 80 条 |

以下用主测试集举例。将案例路径和资产路径换成本机实际位置。在环境中设置 `DEEPSEEK_API_KEY`，显式指定 `--live-rewrites` 会调用付费 API。每条案例采集一次改写，三种检索器共用。诊断集使用 `--cohort diagnostic`、对应案例文件和独立的输出目录。

```sh
python scripts/integration/run_cohort_matrix.py --cohort main --cases ../frozen/main-cases.jsonl --live-rewrites --retrieval-repo ../bm25-retrieval --model-dir ../bm25-assets/model --candidates ../bm25-assets/candidates.jsonl --cache-dir ../bm25-assets/full-e5 --output-dir ../runs/main-first
```

诊断集沿用 A 的 `dependent-no-history` 和 `dependent-related-500/2000/4000` 条件命名。保留两个案例文件各自的摘要，分别将预测交给 A 评分。生成诊断集配对表前，A 的[分析脚本](../../src/analysis/analyze_runs.py)还需要识别 `dependent-no-history` 基线和带 `dependent-` 前缀的长度条件。

## 复跑与交付

对同一案例文件复跑时，将 `--live-rewrites` 换成 `--rewrite-run ../runs/main-first/bm25/query_rewriting/runner`，指定新的输出目录。重放使用保存的改写文本，三个检索器无需再次请求 DeepSeek。

交付前检查进程退出码和 `result.json`。每个 `<method>/<strategy>/runner/` 目录包含 `predictions.jsonl`、`query-audit.jsonl` 和 `run_config.json`。向 A 提供九份预测、运行记录和对应的案例版本。每条成功预测包含按名次排列的 20 个候选技能 ID。
