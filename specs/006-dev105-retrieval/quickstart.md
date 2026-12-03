# 复现 105 条开发案例的九组检索对照

这条命令在同一批 v3.3 临时 dev 案例上运行 Query Only、Fixed Window、Query Rewriting，每种策略分别调用 B 的 BM25、multilingual E5 和 RRF。C 的 Go 运行器生成九份预测，A 的评分器逐份做严格核验，最后独立运行 B 的 `SkillSearch.search` 逐位对照。三种方法共享 #12 冻结的改写，无需 API 密钥。正式实验等待 #11 完成数据冻结。[数据使用约定](../../data/stage2/provisional/README.md)

## 一次性准备

在本仓库根目录，激活装有 B 检索依赖和 A 评分依赖的 Python 3.11 或 3.12 环境。安装 Go 1.22 或更新版本。在 003 的指南中完成 B 仓库检出、Hard 候选库和 tokenizer 的准备。B 的提交为 `e37ffff7a6b27c256b023fd8f1659e0f7fb5248e`。下面继续使用该指南的 `../bm25-retrieval` 和 `../bm25-assets` 路径。[003 资产准备](../003-dev15-bm25-baseline/quickstart.md)

将同版本的 E5 权重补到包含五个 tokenizer 文件的模型目录。命令按固定 revision 下载，后续运行逐字节核对 safetensors 的 SHA-256。

```sh
python -c "from huggingface_hub import hf_hub_download; hf_hub_download('intfloat/multilingual-e5-base','model.safetensors',revision='d128750597153bb5987e10b1c3493a34e5a4502a',local_dir='../bm25-assets/model')"
```

用 B 的 `build_cache` 生成完整向量库，每行对应原始候选行号。以下命令使用 CPU。如当前 PyTorch 支持 CUDA，可改用 `--device cuda`。后续检索会读取缓存记载的设备、批大小和线程数。在另一种设备或依赖版本上重建时，指定新的缓存目录。

```sh
python scripts/integration/dev105_cache.py --retrieval-repo ../bm25-retrieval --model-dir ../bm25-assets/model --candidates ../bm25-assets/candidates.jsonl --cache-dir ../bm25-assets/full-e5 --device cpu
```

成功后应有 `manifest.json` 和 `vectors.f32`。矩阵有 79,141 行、768 列，采用 float32，共 243,121,152 字节。B 在加载时会核对语料的内容及顺序、模型签名、索引配置及矩阵摘要。相同资产可重复运行准备命令以验证并复用已有缓存。

## 一条命令运行

```sh
python scripts/integration/run_dev105_matrix.py --retrieval-repo ../bm25-retrieval --model-dir ../bm25-assets/model --candidates ../bm25-assets/candidates.jsonl --cache-dir ../bm25-assets/full-e5 --output-dir ../bm25-runs/dev105-matrix-first
```

使用新的输出目录。命令默认读取本分支的 `specs/005-fixed-window-bm25/dev-replay`。每种方法都通过 Go 运行器重新检索，改写组传给检索器的是保存的改写原文。Fixed Window 的 256-token 预算包含 E5 查询前缀和特殊 tokens。原文与 B 规范化后的生效文本均可在审计中查阅。[窗口规则](../005-fixed-window-bm25/quickstart.md) · [本轮实测](validation.md)

| 输出目录内的路径 | 核验内容 |
| --- | --- |
| `result.json` | 每个阶段的状态、输入和缓存身份。整体验收通过时退出码为 0。 |
| `<method>/<strategy>/runner/` | Go 生成的 105 条预测、逐题输入审计及运行配置。 |
| `<method>/<strategy>/evaluation.json` | A 的严格报告，含覆盖数、错误、缺失与四项逐题指标。 |
| `reference.jsonl`、`reference-parity.json` | B 独立计算的排名及逐组对照，完整一轮覆盖 945 条预测、18,900 个位置，同时核对实际生效文本与截断记录。 |
| `paired.csv` | 每个案例一行，按方法和策略列出首位原始 skill ID 与 A 的指标，供临时 dev 调试。 |

比较不同设备上的结果时保留各自的模型、缓存和依赖版本。文库中有分数相近的候选，复现检查按同一环境中 C 与 B 的逐位结果判定。
