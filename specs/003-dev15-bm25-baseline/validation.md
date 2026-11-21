# 15 题 Query Only BM25 验收记录

2026-11-21，两轮均成功处理 A 的 15 道无历史 dev 题。每题均返回 20 个不同的 Hard 库原始技能 ID。C 交给 A 的预测与 B 独立直调所得的 300 个名次逐位相同。第二轮从 GitHub 重新克隆共享分支后执行。[下载两轮原始证据](validation-runs.zip) · [队友复现指南](quickstart.md)

| 验收项 | 首轮 `first/` | 干净检出复跑 `second/` |
|---|---:|---:|
| C 成功题数 | 15/15 | 15/15 |
| B 直调对照的位置数 / 不同位置数 | 300 / 0 | 300 / 0 |
| A 严格评分的预期 / 收到 / 成功 | 15 / 15 / 15 | 15 / 15 / 15 |
| A 报告的错误 / 缺失 / 无效 / 意外题数 | 0 / 0 / 0 / 0 | 0 / 0 / 0 / 0 |
| 五个阶段通过数 / 命令退出码 | 5 / 0 | 5 / 0 |

两份 A 报告均为 `complete=true`、`incomplete_policy=error`、`validation_errors=[]`。跨轮按 `case_id` 对齐，15 份有序 ID 列表、15 份逐题评分和四项汇总指标全部相同。

| Hit@1 | Hit@5 | MRR@20 | NDCG@10 |
|---:|---:|---:|---:|
| 0.400000 | 0.533333 | 0.483838 | 0.330521 |

## 代码、资产与命令

两轮使用同一实现提交 `4c7c8340d0558b998449b6f812c67f77a9b0ac62`，C 摘要均记录 `code_dirty=false`、`simulated=false`。C 移植自 `16b4129`，A 的案例、合同和评分器来自 `e377ece`，B 的独立检出为 `e37ffff`。Hard 库有 79,141 个唯一技能，文件为 657,142,278 字节。固定案例、候选库及五个 tokenizer 文件的 SHA-256 可在两轮 `result.json` 中查看。[固定输入合同](contracts/baseline-cli.md)

全量运行环境为原生 Windows、Go 1.27.4、Python 3.12.13、NumPy 2.5.5、PyTorch 2.15.0、Transformers 4.57.6、tokenizers 0.22.2、SentencePiece 0.2.3、jsonschema 4.26.0。两轮共用本地资产和解释器。激活该环境后，从各自的仓库根目录执行下列命令。第二轮将最后一个参数改为 `../dev15-bm25-acceptance/second`。

```sh
python scripts/integration/run_dev15_bm25.py --retrieval-repo ../dev15-b-reference --model-dir ../stage1-bm25/model --candidates ../stage1-bm25/candidates.jsonl --output-dir ../dev15-bm25-acceptance/first
```

## 核对原始输出

压缩包包含每轮的七个原始输出文件。`runner/predictions.jsonl` 是 A 实际评分的预测，`reference.jsonl` 是从原始请求独立生成的 B 排名，`parity.json` 记录逐位对照。完整精度的指标与逐题评分见 `evaluation.json`。两个 `reference.jsonl` 的字节也完全相同，队友可用 SHA-256 直接核对复跑生成的参考文件。

| 证据 | 值 |
|---|---|
| 首轮运行 ID | `dev15-bm25-3bcde0488109409e882b34c3bfc82bc0` |
| 第二轮运行 ID | `dev15-bm25-11e28768cbc34ebeb98f25abe95dabbd` |
| 两轮 `reference.jsonl` 的 SHA-256 | `08cb2c6fce33f103f42d133d94e638d01f473350aa25aca3e9c08dfb7f4ef1db` |
| `validation-runs.zip` 的 SHA-256 | `8c16495084e8aa90051ca3bf327d6095df76b0039555826ca3bff4eaca64c393` |

## 回归测试和失败场景

| 命令 | Windows | Linux（WSL） |
|---|---|---|
| `go test ./... -count=1`，设置 `BM25_TEST_PYTHON` | 49 个顶层用例通过，零跳过 | 49 个顶层用例通过，零跳过 |
| `python -m unittest -v tests.test_bm25_bridge` | 2 项通过 | 2 项通过 |
| `python -m unittest discover -s tests -p 'test_dev15_bm25*.py' -v` | 38 项通过 | 38 项通过 |

Windows 还通过了全仓 `python -m unittest discover -s tests -v` 的 135 项测试，零跳过，并通过 `go vet ./...`。WSL 使用 Go 1.22.2 和 Python 3.12.3 运行上述回归。

- 交换同一题第 19、20 名的两个非相关 ID，A 的四项指标相同。对照报告检出两个不同位置，指出该题第 19 名及两侧原始 ID，总体失败。
- 参考缺一题时，剩余 14 题的 280 个位置参与比较。即使这些位置全部相同且 A 评分完整，总体仍失败。
- 用实际命令传入缺失的候选文件，退出码为 1，预检报告了文件路径，其余四个阶段标为 `not_run`。再次指定已成功的首轮目录，退出码为 1，七个原始文件的 SHA-256 均保持一致。
