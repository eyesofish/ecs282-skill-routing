# Issue #15 开发验收记录

2026-11-21（美国太平洋时间），C 使用干净提交 `fe8b1fb0c2272d78663bb25a60247300d142aa16` 构建 Go 运行器。输入为 A 的 15 道开发题 × 7 种条件，共 105 条临时 v3.3 案例。本记录只用于检索联调，正式实验使用 #11 冻结后的数据。[一条命令复现](quickstart.md)

## 九组严格评分与独立复验

| 检索方法 | Query Only | Fixed Window | Query Rewriting | 与 B 直调一致的排名位置 |
| --- | --- | --- | --- | --- |
| BM25 | 105/105 | 105/105 | 105/105 | 6,300/6,300 |
| E5 | 105/105 | 105/105 | 105/105 | 6,300/6,300 |
| RRF | 105/105 | 105/105 | 105/105 | 6,300/6,300 |

九份预测全部通过 A 原有评分器的 `incomplete_policy=error`。每条恰好返回 20 个不同的库中原始技能 ID，共 945 条，错误、缺失、无效及额外条数均为 0。三组 Query Rewriting 均记录 `api_calls=0`。

独立的 Python 进程通过 B 的公共接口检索 945 次，对齐每个案例的完整排名、生效查询、截断前后 token 数、截断标志及候选数。18,900 个名次全部一致。三个方法中，15 道无历史题的 Fixed Window 与 Query Only 的有效查询和全部名次也分别一致。单命令退出码为 0。

本轮输出在 `../dev105-retrieval-runs/first/`。每组的 `evaluation.json` 保存 A 的逐题与汇总指标，根目录的 `paired.csv` 按 105 个案例连接九组结果，SHA-256 为 `0affaad4b84de2a953a786511bcf357ef6922baf116d74e6b81d02b32f5fc52b`。B 独立生成的 `reference.jsonl` 的 SHA-256 为 `b5258d257bbddde470288680612126128039b9e7fc976c9f29f06c0da23795f8`。完整验收状态见 `result.json` 和 `reference-parity.json`。

## 全库向量与环境

| 核验项 | 实测 |
| --- | --- |
| B 的 Python 接口 | `e37ffff7a6b27c256b023fd8f1659e0f7fb5248e` |
| 候选库 | 79,141 个不同的原始技能 ID。文件 SHA-256 为 `c687c3af83bd44c6923c7deb3cee9c0d6534181cd5fee39b4059364bee655357` |
| E5 模型 | `intfloat/multilingual-e5-base@d128750597153bb5987e10b1c3493a34e5a4502a`。模型权重 SHA-256 为 `a18a44fad1d0b46ded15928144138cff1135d5cc8233bdd90be5f18822de09a7` |
| 向量矩阵 | 79,141 × 768，float32。矩阵 SHA-256 为 `dbba7d803886d7cd31f1c8c8a551493f63e4bfc57f9bc26c093ad98fad455b3f`，本次缓存清单 SHA-256 为 `58d1dc322f34bf196b5c7cbdc16ef63aae36553f6eddac844f9589d60cb54477` |
| 运行环境 | Windows，Go 1.27.4，Python 3.12.13，NumPy 2.2.6，PyTorch 2.8.0+cu128，Transformers 4.57.1，tokenizers 0.22.2，SentencePiece 0.2.1 |
| 编码 | RTX 5070 Ti Laptop GPU，`device=cuda`，批大小 32，CPU 线程数 6。全量文档编码累计 308.95 秒 |

B 重新加载缓存后，全部向量均为有限值，L2 范数范围为 0.99999982–1.00000012。独立重编码原始行 0、123、4,096、40,000 和 79,140，五行均与对应缓存向量一致。矩阵身份包含模型与环境。相同案例的 C 与 B 比较在同一缓存和环境中完成。

## 回归

Windows 的 169 个 Python 测试全部通过。完整 Go 测试在 Windows 与 WSL（Go 1.22）通过，Windows 的 `go vet ./...` 通过。边界覆盖包括 RRF 两个 top-100 列表合并后的有效候选数、改写错配或重复、查询一致但名次互换、缓存身份错误和重复运行时保留证据。

本轮重新检索的三组 BM25 结果与 #12 原始开发记录逐位比较，各组 2,100 个位置全部相同。复用的改写来自 `dev105-deepseek-v33-005`，冻结审计 SHA-256 为 `11ad1d980dfa48030290a6572f0ef87b07a1298e353bc9d299280bd8b0f5e2ea`。
