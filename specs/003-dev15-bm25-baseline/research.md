# 003 联调基线的技术决策

依据 [功能规格](spec.md) 和 [质量清单](checklists/requirements.md)，本轮需要验证两件事：C 能交付 A 可评分的完整预测，C 的传输与输出也能保留 B 的逐题排名。下面是为这两项验收选定的接入方式。

## 1. 在 A 的主线引入 C 已验收的代码

**决策**　从包含 A 的 Stage 2 数据和评分器的 `main` 提交 `e377ecedfa4442e8cb519034ae6ad0162ddf058e` 出发。实现时从 C 的本地提交 `16b4129e638844aa9356cdfcb933dd9e3b19053f` 取完整运行器，将运行器及所需测试随功能分支交付。队友从共享功能版本即可取得 C。

**依据**　C 当时已用 5 道真实题验证 Go → B → A，并验证第二题失败时 A 严格报告为 4 成功、1 失败。该提交的父版本含 mock 运行器、案例读取和输出等代码，单独移植最后一次提交的差异会遗漏构建依赖。

| 取用自 C 快照 | 原因 |
| --- | --- |
| `go.mod`、`go.sum`、`cmd/runner/`、`internal/runner/`（含测试及 `testdata/`） | 构建实际 CLI 并复用其索引初始化、超时、错误预测、输出发布逻辑。`bm25_bridge.py` 在编译时被嵌入运行器。 |
| `contracts/embed.go`、`contracts/case.schema.json` | C 的案例读取器嵌入此 Schema。A 的评分合同继续使用主线 `contracts/v1/`。 |
| `tests/test_bm25_bridge.py`、`examples/cases.dev.jsonl` | 复用协议与 mock 回归。五题验收出处为 C 快照中的 `specs/002-stage1-bm25/tasks.md`。 |

**备选及取舍**　整条合并 C 旧分支会涉及 README、忽略规则和协作文件，增加与 A 已合入工作的冲突。按文件引入可直接核对来源；保留主线的 `.gitattributes`（文本 LF）和数据忽略规则，只补本轮产物路径。C 快照的模板、旧文档和本机依赖位置不构成此功能的先决条件。

## 2. 两路检索共用 B 的固定版本及输入

**决策**　使用 B 独立、干净的 Git 检出 `e37ffff7a6b27c256b023fd8f1659e0f7fb5248e`。C 和直接调用均使用其中的 `skill_retrieval/api.py`、同一 B 解释器、同一候选文件和同一个本地 tokenizer。两路都将 `current_request` 原文交给 B 的查询策略。

**依据**　B 的 `SkillSearch.from_paths(..., cache_dir=None)` 会建立 BM25 索引并加载 tokenizer。`from_paths` 本身会导入 PyTorch，运行环境按 B 的 `requirements.txt` 准备；本实验只需 tokenizer 文件，无需 E5 编码权重或向量缓存。固定版本的公共接口已有每路独立运行所需的操作。

**备选及取舍**　把整个检索分支也合并进主线会引入 E5、RRF 和 Elasticsearch 的实验内容。固定 Git 提交既能独立复现 B 侧接口，也能在后续版本升级时明确归因。旧五题报告使用过其他 B 提交，其当时的排名不能代替本轮直调。

## 3. 一条命令驱动两个独立进程

**决策**　用 Python 编排入口 `run_dev15_bm25.py` 运行已编译的 C CLI，固定策略 `query_only` 和 `top_k=20`。C 结束并释放索引后，在独立进程中直接初始化同一 B 版本的 `SkillSearch`，逐条调用 `search(current_request, method="bm25", top_k=20)`，保存每个 `case_id` 的参考 ID 列表。

**依据**　C 通过嵌入的 UTF-8 JSONL 桥接调用 B 的 `request` 接口。独立的 `search` 从原始案例重新取查询，不复用 C 的输出或审计文件；这样可以发现请求传输、题号对应和预测序列化的错误。顺序执行使两个索引不必同时驻留在内存中。

**备选及取舍**　只比较四项汇总指标可能漏掉第 19、20 名对调。用缓存预测作参考也无法验证本次选用的 B 版本和资产。按 `case_id` 对齐后逐位比较能给出首个不同位置及两侧 ID。

## 4. 先验证实验身份，再分别判定排名和评分

**决策**　使用 A 的[开发案例清单](../../data/stage2/dev_base_manifest.json)和[候选库清单](../../data/manifests/eval_core_hard.json)检查输入。固定案例 SHA-256 为 `9c1c5a48af6f8eeb4aac80a93dd0fba3cd120cd37e24b1c96f188a95b9b45743`，Hard 库为 79,141 条，SHA-256 为 `c687c3af83bd44c6923c7deb3cee9c0d6534181cd5fee39b4059364bee655357`。校验本地 tokenizer 对应 `intfloat/multilingual-e5-base` 的 `d128750597153bb5987e10b1c3493a34e5a4502a` 快照。验收时分别保留排名比较结论和 A 严格评分结论。gold 仅交 A 评分。

**依据**　源文件指纹能识别顺序或内容改变的候选库，以及误换成全由合法样本组成的 14 题子集。C 的 `identifyBM25` 会记录实际候选哈希、tokenizer 文件哈希和 Git 状态，其中缺少的 tokenizer 文件会被略过；仅记录这些值不能保证符合预期。A 根据传入文件判定完整性，故外层还需验证固定题集及每题恰好 20 个库内原始 ID。

**备选及取舍**　只采用评分器退出码会遗漏“评分完整但排名错位”。整体通过要求全部 300 个位置相同，且本轮[严格评分](../../docs/evaluation.md)的 `incomplete_policy=error`、`complete=true`，预期、收到和成功均为 15，其他异常计数为 0、无全局错误，四项汇总指标均为有限数。若可评分的预测已经产生，即使排名对照有差异也保留实际评分结果；缺少输入导致某项检查无法执行时应明确记录。

## 5. 隔离运行证据并分层验证

**决策**　每次命令独占一个新运行根目录，将尚未创建的 `runner/` 子路径交给 C。C 在该目录依次发布 `predictions.jsonl`、`query-audit.jsonl` 和 `run_config.json`。外层使用同轮新生成的预测做评分与排名对照，再发布总体结论。一次性安装与操作步骤集中在 [quickstart](quickstart.md)。

**依据**　C 使用排他创建目录并最后写入摘要；编排器预先创建 C 的输出目录会触发正常的拒绝覆盖逻辑。使用路径参数和 UTF-8 读写，使含空格的资产目录、跨行请求和 Unicode 文本都可复现。

**备选及取舍**　覆盖固定结果目录会混入前次成功文件。日常用既有 mock/桥接测试和小型反例验证缺题、重复 ID、末位交换与输入错误；真实发布验收使用完整 Hard 库重复运行。主线 `.specify/memory/constitution.md` 目前为未填写的模板，规划约束取自已确认的规格、A 的 v1 评分合同及已验收的 C/B 接口。
