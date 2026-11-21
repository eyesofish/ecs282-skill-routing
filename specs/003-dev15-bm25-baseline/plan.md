# Implementation Plan: 15 题 Query Only BM25 联调基线

**分支** `003-dev15-bm25-baseline` · **日期** 2026-11-21 · **状态** 已实现，已通过两轮真实数据验收。[验收记录](validation.md)

**输入** [功能规格](spec.md)及[已通过的 16 项质量检查](checklists/requirements.md)。

## Summary

把 C 已通过五题联调的运行器带入包含 A 数据和评分器的主线。用一个 Python 入口依次运行 C 的真实 BM25、B 的独立直调、逐题排名对照和 A 的严格评分。最终判定同时回答两个问题：交给 A 的文件能否对全部 15 题计分，以及其中 300 个名次是否忠实保留 B 的输出。每次验收使用独立的输出目录。

## Technical Context

| 项目 | 本轮选择 |
|---|---|
| 运行环境 | Go 1.22 或以上，建议使用 Python 3.11 或 3.12，支持原生 Windows 和 Linux（含 WSL）。编排器和直调脚本使用标准库。 |
| 依赖 | A 使用仓库的 `requirements-dev.txt`；固定 B 检出的 `requirements.txt` 提供 NumPy、PyTorch、Transformers、SentencePiece。两路 Python 检索及 A 评分共用本轮解释器。BM25 需要 tokenizer，运行时使用本地资产。 |
| 范围与规模 | 15 个固定的原始 dev 请求，79,141 条 Hard 候选，每题 20 个名次。目标是结果可复现。运行耗时记录为诊断信息。 |
| 存储与生命周期 | 本地 UTF-8 JSON/JSONL。C 与 B 各自在一轮中加载一次索引，两者顺序运行以降低峰值内存。一次性下载与验收运行分开。 |
| 测试 | 保留 C 的 Go 单测、进程桥测试和 mock 回归。新增编排与文件合同反例，使用正式资产验证 15 题，并从另一份干净检出重跑。 |

## Constitution Check

本分支继承的 `.specify/memory/constitution.md` 仍是未填写的模板。设计依据是 003 已核准的范围、A 的现行 v1 合同及 B 的固定检索接口。C 旧分支的工作草案提供了模块交接背景。

| 检查 | 研究前 | 设计完成后 |
|---|---|---|
| 模块边界与答案隔离 | A 拥有案例及评分，B 拥有检索，C 拥有传输和实验编排 | 两路检索只收到当前请求。只有 A 的评分进程解析 gold。 |
| 真实基线与可复现性 | 固定同一批 15 题、同一组候选及 tokenizer | 预检确认资产，逐题读取落盘预测对照；最终报告记录输入、版本和两项核验状态。 |
| 回归与失败可见性 | 保留五题运行器已验证的失败处理 | 先用删题、调换名次、缺资产和旧目录等反例写失败测试；评分以严格模式运行。 |

设计复核通过，可以进入任务拆解。

## Project Structure

### 本轮设计文档

| 文件 | 用途 |
|---|---|
| [research.md](research.md) | 来源版本、移植范围、资产校验与独立对照的选择依据 |
| [data-model.md](data-model.md) | 案例、预测、证据之间的关联与运行状态 |
| [contracts/baseline-cli.md](contracts/baseline-cli.md) | 一条命令的输入、输出、阶段状态、退出行为 |
| [quickstart.md](quickstart.md) | 干净检出的准备、执行和复验步骤 |

### 仓库中的实现位置（拟）

| 路径 | 实现责任 |
|---|---|
| `go.mod`、`go.sum`、`cmd/runner/`、`internal/runner/` | 从 C 的完整源树移入运行器、内嵌 BM25 桥及其回归测试。 |
| `contracts/embed.go`、`contracts/case.schema.json`、`tests/test_bm25_bridge.py` | 保留 C 的输入校验与桥测试。A 的评分合同继续由现有 `contracts/v1/` 提供。 |
| `scripts/integration/run_dev15_bm25.py` | 对外命令，负责资产预检、进程生命周期、独立核验及总结果。 |
| `scripts/integration/reference_bm25.py` | 私有直调入口，读取固定案例，调用选定 B 检出中的 `SkillSearch.search` 并写参考排名。 |
| `tests/test_dev15_bm25.py` | 固定题集、资产预检、参考对照、严格报告和退出状态的回归。 |
| `data/stage2/`、`data/manifests/`、`src/evaluation/` | 使用主线已有的题集、清单和严格评分器。 |

## 实施顺序与交接点

1. **接回 C 并保留现有调用方式。** 在实现分支提交从 `16b4129` 选取的完整运行器源文件及依赖，复用其 `--retriever bm25` 路径。队友从共享的集成版本一次检出即可构建 C。B 在独立的固定检出提供检索包。
2. **建立运行边界。** 在新的输出目录内开展预检：固定案例文件的 SHA-256、15 个独立题号和无历史条件，Hard 库字节指纹与条数、B 检出的提交及包状态、五个 tokenizer 文件的指纹。预期身份来自版本控制中的清单或常量。A 的评分代码、v1 合同和 dev gold 使用基准提交对应的文件；可用 Git 路径级对比核验版本，由 A 负责解析标签。把确认的身份写入本轮证据。
3. **生成两份独立排名。** 在临时构建目录编译 C，使用当前解释器调用 B 的常驻桥，让 C 自行创建 `runner/` 并发布预测。C 退出后另启 Python 进程，从同一 B 检出初始化 `SkillSearch.from_paths(..., cache_dir=None)`。两路都输入原始 `current_request`，由 B 实施相同的 256-token 规则。直调过程从原始案例重新生成参考结果。
4. **作出两项独立判定。** 对照器按固定题号核查两份落盘文件，再比较完整有序 ID 列表；A 在主线仓库根目录执行 `python -m src.evaluation.evaluate_predictions`，接收 C 实际产出的预测。即使排名不一致，只要预测文件可供评分，仍保留 A 的判定。整体结论最后发布，细则见[命令合同](contracts/baseline-cli.md)。

## 验证与交付依据

| 规格条件 | 实现时的验证 |
|---|---|
| SC-001、SC-003 | 检查严格报告中的 15/15、全部异常计数为 0、四项有限指标及运行身份。测试少一题、重复、长度错误和单题失败，排除“缩小题集后完整”的假通过。 |
| SC-002 | 两份文件行序相反仍应通过。在合成评分夹具中交换单题第 19、20 名的两个非相关 ID，四项指标应相同，核验仍须报告该题第 19 名的两侧 ID 并整体失败。对参考缺题另作验证。 |
| SC-004 | 干净检出使用文档命令及自己的资产路径，在两个新目录分次验收。比较 15 份有序排名与四项指标。旧目录冲突必须保留原证据。 |
| 既有 C 行为 | 在 Windows 与 Linux 跑 Go 和 Python 桥回归；Go、Python 及资产路径包含空格时仍能传参。小夹具用于故障覆盖，全量验收使用固定 Hard 库。 |

两轮实跑的严格评分、300 个位置的核验计数和跨轮比较见[验收记录](validation.md)。
