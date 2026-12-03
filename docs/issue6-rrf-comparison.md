# Issue #6：RRF 零分候选修复及固定 dev 对照

日期：2026-11-19。审查基线为 `ab3cc1941dbd99dd80769b7ef60fbcd7ac09884a`。

## 修复范围

BM25 独立调用保持原有 top_k 约定；不足时仍按候选原始行序补零分项。
RRF 的词法一路只允许 `score > 0` 的匹配获得 `1/(60+rank)`；补齐项不加分。
E5 的零/负余弦值不作同样过滤，仍按语义排名参与。两路各取至多 100，rank 从 1 开始，并列仍按原始行序。

## 回归验证

使用真实 BM25 和固定模拟语义排名复现 200 条 alpha/beta 候选的反例：
旧代码的三个新测试均失败；修复后全部通过。零词法命中时，首名恢复为 skill-100。
另外覆盖仅两条正分匹配（含语义列表之外的正分候选），验证其余补齐项不会进入词法融合。
实际 E5 集成测试的独立公式校验也已更新。该阶段共 35 项测试通过，无跳过。

## 固定条件

- A 评分器、dev 案例与 gold：`5b8d18727e4a0f7bd909c9c8f086f26305a8467b`。
- Hard 候选 79,141 条，name + newline + description；字段、E5 模型、向量缓存和 256-token 政策不变。
- 候选 SHA-256：`c687c3af83bd44c6923c7deb3cee9c0d6534181cd5fee39b4059364bee655357`。
- 冻结 E5 top100 指纹：`14660938ab3db9cd06be6100241e7a670e590764720ae770a599b04c0ad70e68`。
- 每题 E5 排名只计算一次，两种融合共用同一份列表；RRF k=60、每路深度 100。
- 从 Git 直接加载 ab3cc19 的原始核心代码生成 before，使用修复后的实际 Hybrid 生成 after。
- 虽然 A 后续更新过评分器，这次故意固定原版本，避免把评分器变化混进 RRF 修复效果。
- 所有预测先生成完成，gold 仅由独立评分子进程读取；四项指标直接调用 A 的实现。

## 四项指标

| 方法/版本 | 成功/预期 | Hit@1 | Hit@5 | MRR@20 | NDCG@10 |
|---|---:|---:|---:|---:|---:|
| BM25 控制组 | 15/15 | 0.400000 | 0.533333 | 0.483838 | 0.330521 |
| E5 控制组 | 15/15 | 0.266667 | 0.400000 | 0.311111 | 0.195244 |
| RRF 修复前 | 15/15 | 0.466667 | 0.600000 | 0.512381 | 0.361734 |
| RRF 修复后 | 15/15 | 0.466667 | 0.600000 | 0.512381 | 0.361734 |

控制组与原报告四项指标全部一致，包括 Hit@1 的 BM25 6/15、E5 4/15、RRF 7/15。
变化题数为 **0/15**（完整融合列表及分数）；top20 ID 变化题数为 **0/15**。
这 15 题的 BM25 前 100 均为正分匹配，因此本次 bug 修复不改变它们的融合结果。
不能把“该批 dev 没有变化”解释成“反例不存在”；回归测试验证了实际错误路径。

## 每题首个核心正确技能排名

诊断查看完整融合候选并集（最多 200）；四项指标仍按 @1/@5/@20/@10 截断。
未在并集中出现时明确写明深度；正升降值表示提前。以下没有发生升降的题。

| case_id | 词法正分数（top100） | 修复前 | 修复后 | 提前名次 |
|---|---:|---:|---:|---:|
| 3d-scan-calc__no-history__v1 | 100 | 1 | 1 | 0 |
| adaptive-cruise-control__no-history__v1 | 100 | 1 | 1 | 0 |
| citation-check__no-history__v1 | 100 | 22 | 22 | 0 |
| crystallographic-wyckoff-position-analysis__no-history__v1 | 100 | 7 | 7 | 0 |
| earthquake-phase-association__no-history__v1 | 100 | 1 | 1 | 0 |
| exoplanet-detection-period__no-history__v1 | 100 | 24 | 24 | 0 |
| fix-visual-stability__no-history__v1 | 100 | 76 | 76 | 0 |
| jax-computing-basics__no-history__v1 | 100 | 72 | 72 | 0 |
| manufacturing-fjsp-optimization__no-history__v1 | 100 | 1 | 1 | 0 |
| paper-anonymizer__no-history__v1 | 100 | 1 | 1 | 0 |
| react-performance-debugging__no-history__v1 | 100 | 7 | 7 | 0 |
| scheduling-email-assistant__no-history__v1 | 100 | 5 | 5 | 0 |
| spring-boot-jakarta-migration__no-history__v1 | 100 | 1 | 1 | 0 |
| travel-planning__no-history__v1 | 100 | 5 | 5 | 0 |
| trend-anomaly-causal-inference__no-history__v1 | 100 | 1 | 1 | 0 |

## 复现

先按[运行指南](retrieval-usage.md)准备固定 A 快照、候选库、模型及全量缓存。
A 分支曾重写历史；若旧对象不在本地，先运行 `git fetch origin 5b8d18727e4a0f7bd909c9c8f086f26305a8467b`，
再用 `scripts.snapshot_teammates` 导出原始快照。比较脚本检查评分代码、案例与 gold 的 Git blob 身份，不混用新版本。

```sh
export SKILL_E5_MODEL_DIR="$PWD/.models/multilingual-e5-base"
export SKILL_E5_REVISION=d128750597153bb5987e10b1c3493a34e5a4502a
.venv/bin/python -B -m scripts.project_python -m unittest discover -s tests -v
.venv/bin/python -B -m scripts.project_python -m scripts.compare_rrf
.venv/bin/python -B -m scripts.project_python -m scripts.report_rrf_comparison
```

冻结查询、E5/BM25 top100、实际预测及 A 逐题评分在 `.cache/issue6/`，不提交。
精简证据：[issue6.json](../reports/person_b/issue6.json)。这些是 **dev + Query Only** 的结果，不是完整历史实验。
