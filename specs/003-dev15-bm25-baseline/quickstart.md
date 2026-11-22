# 复现 15 题 Query Only BM25 基线

从集成仓库运行 `scripts/integration/run_dev15_bm25.py`。命令用 C 生成预测，独立调用 B 对照全部 300 个名次，再把 C 的预测交给 A 严格评分。已验证的依赖版本、两轮原始输出和对照结果见[验收记录](validation.md)。

## 一次性准备

准备 Git、Go 1.22 或更高版本，以及 Python 3.11 或 3.12。从共享分支取得干净检出，后续命令均在此仓库根目录执行。以下示例把依赖、B 的代码、模型文件和运行结果放在项目的相邻目录，路径可自行替换。

```sh
git clone --branch 003-dev15-bm25-baseline https://github.com/eyesofish/ecs282-skill-routing.git dev15-baseline
cd dev15-baseline
```

分别在 Windows PowerShell 或 Linux shell 激活环境。

```powershell
py -3.12 -m venv ../bm25-venv
& ../bm25-venv/Scripts/Activate.ps1
```

```sh
python3.12 -m venv ../bm25-venv
. ../bm25-venv/bin/activate
```

随后两平台使用同一组命令。B 的真实 BM25 入口在初始化时导入 PyTorch。CPU 环境即可，模型目录只需 tokenizer 文件。

```sh
git clone https://github.com/eyesofish/ecs282-skill-routing.git ../bm25-retrieval
git -C ../bm25-retrieval checkout --detach e37ffff7a6b27c256b023fd8f1659e0f7fb5248e
python -m pip install -r requirements-dev.txt -r ../bm25-retrieval/requirements.txt
go mod download
```

两个 requirements 文件给出依赖范围。跨机器复跑同一轮时，按首轮 `result.json` 记录的 Python、NumPy、PyTorch、Transformers、tokenizers、SentencePiece 和 jsonschema 版本准备环境，再核对排名与分数。

生成 Hard 候选库，将本机生成的清单单独保存，再用 A 随仓库发布的清单核验。预期为 79,141 个唯一技能、657,142,278 字节，候选文件 SHA-256 为 `c687c3af83bd44c6923c7deb3cee9c0d6534181cd5fee39b4059364bee655357`。

```sh
python scripts/data/prepare_eval_core.py --revision 20a03920e7f08d76b67af367350d25ef4468198e --raw-dir ../bm25-assets/raw --output ../bm25-assets/candidates.jsonl --metadata ../bm25-assets/built-manifest.json
python scripts/data/verify_candidate_library.py --raw-dir ../bm25-assets/raw --candidates ../bm25-assets/candidates.jsonl --metadata data/manifests/eval_core_hard.json
```

用 Transformers 随附的 `huggingface_hub` 将下列五个文件下载到专用目录。首次准备时使用新目录，让后续离线运行都使用这套固定 tokenizer。

```sh
python -c "from huggingface_hub import snapshot_download; snapshot_download(repo_id='intfloat/multilingual-e5-base', revision='d128750597153bb5987e10b1c3493a34e5a4502a', allow_patterns=['config.json','sentencepiece.bpe.model','special_tokens_map.json','tokenizer.json','tokenizer_config.json'], local_dir='../bm25-assets/model')"
```

## 一条命令运行

```sh
python scripts/integration/run_dev15_bm25.py --retrieval-repo ../bm25-retrieval --model-dir ../bm25-assets/model --candidates ../bm25-assets/candidates.jsonl --output-dir ../bm25-runs/first
```

命令处理固定的 `data/stage2/dev_no_history_cases.jsonl`。同轮证据都在 `../bm25-runs/first/`。入口参数和退出状态见[命令合同](contracts/baseline-cli.md)。

| 查看文件 | 核验内容 |
| --- | --- |
| `runner/predictions.jsonl`、`runner/query-audit.jsonl`、`runner/run_config.json` | C 输出 15 条严格 v1 预测及对应运行记录，每题恰好 20 个不同的原始技能 ID。 |
| `reference.jsonl`、`parity.json` | B 独立直调的结果与 C 的最终预测按题号对齐。核验覆盖 15 题、300 个名次，差异为零。 |
| `evaluation.json` | A 报告 `complete=true`、`incomplete_policy=error`，预期、收到和成功均为 15，失败、缺失、无效和意外均为零，全局错误为空。可读出四项有限的汇总指标。 |
| `result.json` | `overall` 显示总体结论，`stages.parity.status` 和 `stages.scoring.status` 分别给出排名、评分阶段的结论。全部验收条件通过时命令退出码为 0。 |

## 复跑和故障验证

在相同环境和资产下，换一个全新的结果目录执行同一条命令。

```sh
python scripts/integration/run_dev15_bm25.py --retrieval-repo ../bm25-retrieval --model-dir ../bm25-assets/model --candidates ../bm25-assets/candidates.jsonl --output-dir ../bm25-runs/second
```

两轮均应返回 0。对照两份预测中各 `case_id` 的有序 `ranked_skill_ids`，再比较两份 `evaluation.json` 的 `aggregate`。预期各题次序和四项数值完全一致。运行标识及耗时可以各自记录。

- 将候选参数改为不存在的 `../bm25-assets/missing.jsonl`，使用新的 `--output-dir`。预期返回非零并指出缺失资产。
- 用已完成的 `../bm25-runs/first` 再次作为输出目录。预期返回非零，首轮证据仍可查看。
- 运行下列回归，覆盖两路输入、C 的协议桥、严格评分及一条命令复跑。Go 的桥接测试使用当前 Python 解释器。PowerShell 中先执行 `$env:BM25_TEST_PYTHON = (python -c "import sys; print(sys.executable)")`，Linux shell 中执行 `export BM25_TEST_PYTHON="$(command -v python)"`。

```sh
go test ./... -count=1
python -m unittest -v tests.test_bm25_bridge
python -m unittest discover -s tests -p 'test_dev15_bm25*.py' -v
```
