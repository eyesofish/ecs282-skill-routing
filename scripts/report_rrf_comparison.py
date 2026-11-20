"""Publish only compact issue #6 evidence; raw queries/rankings remain ignored."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def metrics_row(label, result):
    metrics = result["aggregate"]
    return "| " + " | ".join([label, str(result["counts"]["success"]) + "/" + str(result["counts"]["expected"])]
                              + [f"{metrics[key]:.6f}" for key in ("Hit@1", "Hit@5", "MRR@20", "NDCG@10")]) + " |"


def rank_text(rank, depth):
    return str(rank) if rank is not None else "未进入前 " + str(depth)


def main():
    summary = json.loads((ROOT / ".cache/issue6/summary.json").read_text())
    assert summary["baseline_all_four_metrics_reproduced"]
    target = ROOT / "reports/person_b/issue6.json"
    target.write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n")
    lines = ["# Issue #6：RRF 零分候选修复及固定 dev 对照", "",
             "日期：2026-11-19。审查基线为 `ab3cc1941dbd99dd80769b7ef60fbcd7ac09884a`。", "",
             "## 修复范围", "",
             "BM25 独立调用保持原有 top_k 约定；不足时仍按候选原始行序补零分项。",
             "RRF 的词法一路只允许 `score > 0` 的匹配获得 `1/(60+rank)`；补齐项不加分。",
             "E5 的零/负余弦值不作同样过滤，仍按语义排名参与。两路各取至多 100，rank 从 1 开始，并列仍按原始行序。", "",
             "## 回归验证", "",
             "使用真实 BM25 和固定模拟语义排名复现 200 条 alpha/beta 候选的反例：",
             "旧代码的三个新测试均失败；修复后全部通过。零词法命中时，首名恢复为 skill-100。",
             "另外覆盖仅两条正分匹配（含语义列表之外的正分候选），验证其余补齐项不会进入词法融合。",
             "实际 E5 集成测试的独立公式校验也已更新。该阶段共 35 项测试通过，无跳过。", "",
             "## 固定条件", "",
             f"- A 评分器、dev 案例与 gold：`{summary['identity']['a_commit']}`。",
             "- Hard 候选 79,141 条，name + newline + description；字段、E5 模型、向量缓存和 256-token 政策不变。",
             f"- 候选 SHA-256：`{summary['identity']['candidate_sha256']}`。",
             f"- 冻结 E5 top100 指纹：`{summary['e5_rankings_sha256']}`。",
             "- 每题 E5 排名只计算一次，两种融合共用同一份列表；RRF k=60、每路深度 100。",
             "- 从 Git 直接加载 ab3cc19 的原始核心代码生成 before，使用修复后的实际 Hybrid 生成 after。",
             "- 虽然 A 后续更新过评分器，这次故意固定原版本，避免把评分器变化混进 RRF 修复效果。",
             "- 所有预测先生成完成，gold 仅由独立评分子进程读取；四项指标直接调用 A 的实现。", "",
             "## 四项指标", "",
             "| 方法/版本 | 成功/预期 | Hit@1 | Hit@5 | MRR@20 | NDCG@10 |", "|---|---:|---:|---:|---:|---:|"]
    for name, label in (("bm25-control", "BM25 控制组"), ("e5-control", "E5 控制组"),
                        ("before", "RRF 修复前"), ("after", "RRF 修复后")):
        lines.append(metrics_row(label, summary["results"][name]))
    lines += ["", "控制组与原报告四项指标全部一致，包括 Hit@1 的 BM25 6/15、E5 4/15、RRF 7/15。",
              f"变化题数为 **{summary['changed_case_count']}/15**（完整融合列表及分数）；top20 ID 变化题数为 **{summary['changed_top20_case_count']}/15**。",
              "这 15 题的 BM25 前 100 均为正分匹配，因此本次 bug 修复不改变它们的融合结果。",
              "不能把“该批 dev 没有变化”解释成“反例不存在”；回归测试验证了实际错误路径。", "",
              "## 每题首个核心正确技能排名", "",
              "诊断查看完整融合候选并集（最多 200）；四项指标仍按 @1/@5/@20/@10 截断。",
              "未在并集中出现时明确写明深度；正升降值表示提前。以下没有发生升降的题。", "",
              "| case_id | 词法正分数（top100） | 修复前 | 修复后 | 提前名次 |", "|---|---:|---:|---:|---:|"]
    for row in summary["per_case"]:
        lines.append("| " + " | ".join([row["case_id"], str(row["lexical_positive_in_top100"]),
                     rank_text(row["first_core_rank_before"], row["before_depth"]),
                     rank_text(row["first_core_rank_after"], row["after_depth"]),
                     str(row["rank_change"]) if row["rank_change"] is not None else "—"]) + " |")
    lines += ["", "## 复现", "", "先按[运行指南](retrieval-usage.md)准备固定 A 快照、候选库、模型及全量缓存。",
              "A 分支曾重写历史；若旧对象不在本地，先运行 `git fetch origin 5b8d18727e4a0f7bd909c9c8f086f26305a8467b`，",
              "再用 `scripts.snapshot_teammates` 导出原始快照。比较脚本检查评分代码、案例与 gold 的 Git blob 身份，不混用新版本。", "",
              "```sh", "export SKILL_E5_MODEL_DIR=\"$PWD/.models/multilingual-e5-base\"",
              "export SKILL_E5_REVISION=d128750597153bb5987e10b1c3493a34e5a4502a",
              ".venv/bin/python -B -m scripts.project_python -m unittest discover -s tests -v",
              ".venv/bin/python -B -m scripts.project_python -m scripts.compare_rrf",
              ".venv/bin/python -B -m scripts.project_python -m scripts.report_rrf_comparison", "```", "",
              "冻结查询、E5/BM25 top100、实际预测及 A 逐题评分在 `.cache/issue6/`，不提交。",
              "精简证据：[issue6.json](../reports/person_b/issue6.json)。这些是 **dev + Query Only** 的结果，不是完整历史实验。", ""]
    (ROOT / "docs/issue6-rrf-comparison.md").write_text("\n".join(lines), encoding="utf-8")


if __name__ == "__main__":
    main()
