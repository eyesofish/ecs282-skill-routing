"""Build concise issue #7 evidence from measured results, not new retrieval."""
import argparse
import hashlib
import json
import re
from pathlib import Path

from scripts.report_rrf_comparison import metrics_row, rank_text

ROOT = Path(__file__).resolve().parents[1]
DEV_CASES = 15
RESTART_FLAG = "all_15_top100_rankings_and_scores_identical"
BASELINE_FLAG = "all_top20_identical_to_recorded_baseline"


def verification_status(record, flag):
    if not isinstance(record, dict):
        return "未核验（无本次核验记录）"
    cases = record.get("cases")
    coverage = f"已比较 {cases}/{DEV_CASES} 题" if type(cases) is int else "记录未注明有效题数"
    if record.get(flag) is False:
        return f"不一致（{coverage}）"
    if record.get(flag) is True and type(cases) is int and cases == DEV_CASES:
        return f"通过（{coverage}）"
    return f"未核验（{coverage}）"


def compare_restart_rankings(before_path, after_path, case_ids):
    if before_path.samefile(after_path):
        raise ValueError("save a separate copy of es-rankings.json before restarting")
    if len(case_ids) != DEV_CASES:
        raise ValueError("expected 15 distinct dev case IDs")

    def top100(data):
        rankings = {}
        for case in json.loads(data):
            case_id = case["case_id"]
            if case_id not in case_ids or case_id in rankings:
                raise ValueError(f"unexpected or duplicate ES case ID: {case_id}")
            rankings[case_id] = [(hit["rank"], hit["skill_id"], hit["score"]) for hit in case["hits"]]
        return rankings

    after_bytes = after_path.read_bytes()
    before, after = top100(before_path.read_bytes()), top100(after_bytes)
    common = before.keys() & after.keys()
    complete = sum(len(before[case]) == len(after[case]) == 100 for case in common)
    matches = all(before[case] == after[case] for case in common)
    # A partial comparison can demonstrate a mismatch, but cannot establish equality for all 15.
    if matches and complete != DEV_CASES:
        matches = None
    return {"cases": len(common), RESTART_FLAG: matches,
            "rankings_file_sha256": hashlib.sha256(after_bytes).hexdigest()}


def restart_verification(directory, before_restart, case_ids):
    record_path = directory / "restart-verification.json"
    rankings_path = directory / "es-rankings.json"
    if before_restart is not None:
        record = compare_restart_rankings(before_restart, rankings_path, case_ids)
        record_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
        return record
    if not record_path.exists():
        return None
    record = json.loads(record_path.read_text(encoding="utf-8"))
    if isinstance(record, dict) and "rankings_file_sha256" in record:
        if not rankings_path.exists() or hashlib.sha256(rankings_path.read_bytes()).hexdigest() != record["rankings_file_sha256"]:
            return None
    return record


def explain_terms(tree):
    result = []

    def visit(node):
        match = re.match(r"weight\((name|description):(.+) in \d+\)", node["description"])
        if match:
            stats = {}

            def values(part):
                for prefix, key in (("boost", "boost"), ("freq,", "tf"), ("n,", "document_frequency"),
                                    ("N,", "documents_with_field"), ("dl,", "field_length"), ("avgdl,", "average_field_length")):
                    if part["description"].startswith(prefix):
                        stats[key] = part["value"]
                for child in part.get("details", []):
                    values(child)

            values(node)
            result.append({"field": match[1], "term": match[2], "contribution": node["value"], "stats": stats})
        for child in node.get("details", []):
            visit(child)

    visit(tree)
    return sorted(result, key=lambda item: (-item["contribution"], item["field"], item["term"]))[:8]


def main(before_restart=None):
    source = json.loads((ROOT / ".cache/issue7/summary.json").read_text(encoding="utf-8"))
    issue6 = json.loads((ROOT / ".cache/issue6/summary.json").read_text(encoding="utf-8"))
    assert source["controls_sha256"] == issue6["frozen_controls_sha256"]
    assert source["e5_rankings_sha256"] == issue6["e5_rankings_sha256"]
    assert all(result["complete"] and result["counts"]["success"] == 15 for result in source["results"].values())
    for name, control in (("python-bm25", "bm25-control"), ("python-rrf", "after")):
        assert source["results"][name]["aggregate"] == issue6["results"][control]["aggregate"]
    summary = {key: value for key, value in source.items() if key != "selected_analyses"}
    analyses = []
    for case in source["selected_analyses"]:
        compact = {key: value for key, value in case.items() if key != "top1"}
        compact["top1"] = {}
        for name, top in case["top1"].items():
            result = {key: value for key, value in top.items() if key not in ("explanation", "description")}
            if "explanation" in top:
                result["explain_terms"] = explain_terms(top["explanation"])
            compact["top1"][name] = result
        analyses.append(compact)
    summary["selected_analyses"] = analyses
    summary["frozen_e5_identical_to_issue6"] = True
    summary["restart_verification"] = restart_verification(
        ROOT / ".cache/issue7", before_restart, {case["case_id"] for case in source["per_case"]})
    baseline_path = ROOT / ".cache/issue6/baseline-ranking-verification.json"
    baseline = json.loads(baseline_path.read_text(encoding="utf-8")) if baseline_path.exists() else None
    summary["recorded_baseline_top20_verification"] = baseline
    (ROOT / "reports/person_b/issue7.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    lines = ["# Issue #7：Elasticsearch BM25 关键词召回受控对照", "",
             "日期：2026-11-19。范围为固定 Hard 全库 79,141 条 × 15 道 dev × Query Only。",
             "正式 Python BM25 接口没有替换；Elasticsearch 仅为这项对照实验。", "",
             "## 固定条件与配置", "",
             "与 [issue #6](issue6-rrf-comparison.md) 共用同一份冻结 E5 top100、原始请求、生效文本、候选顺序、gold 和 A 评分器。",
             "A 版本固定为 5b8d187，审查代码基线为 ab3cc19；没有把新评分器或临时历史案例混进本次实验。",
             f"E5 排名 SHA-256：`{source['e5_rankings_sha256']}`，两个报告中完全一致；ES 对照不进行查询或技能编码。", "",
             "| 项目 | 实际配置 |", "|---|---|",
             f"| Elasticsearch / Lucene | {source['server_version']['number']} / {source['server_version']['lucene_version']} |",
             f"| JVM | bundled {source['jvm']['version']}，{source['jvm']['vm_version']}，512 MB heap |",
             "| 主分片 / 副本 | 1 / 0 |",
             "| 索引字段 | name、description；权重均 1.0；body 不上传也不索引 |",
             "| analyzer | 内置 standard；不删除停用词；max_token_length=255 |",
             "| BM25 | k1=1.5、b=0.75、discount_overlaps=true |",
             "| 查询 | multi_match / most_fields / OR，接收与 Python 一样的有效查询文本 |",
             "| 深度 | 词法各 top100；E5 固定 top100；融合查看完整并集，最多 200 |",
             "| 并列 | score 降序，原始候选 row 升序；ID 仅作标识 |",
             "| RRF | 1/(60+rank)，rank 从 1 起；两种词法都只有正分项加分 |", "",
             "配置文件：[elasticsearch_bm25.json](../experiments/elasticsearch_bm25.json)。",
             "两端都只使用 name/description，但本实验采用 ES 原生分字段统计与 most_fields 求和，",
             "Python 原实现将两个字段拼接并对查询词去重。ES 则保留原生查询词频/boost 和 standard 分词。",
             "所以这是一个明确配置的关键词实现替换，不是单独隔离 analyzer、字段范数或查询词频的消融。",
             "没有根据 gold 修改权重、停用词或配置来挑选最好成绩。", "",
             "## 四项指标与完整性", "",
             "| 方法 | 成功/预期 | Hit@1 | Hit@5 | MRR@20 | NDCG@10 |", "|---|---:|---:|---:|---:|---:|"]
    for method in ("python-bm25", "elasticsearch-bm25", "python-rrf", "elasticsearch-rrf"):
        lines.append(metrics_row(method, source["results"][method]))
    lines += ["", "四组均无失败、缺失、重复或非法案例。ES BM25 的 Hit@1 为 3/15，Python 为 6/15；",
              "对应 RRF 为 4/15 和 7/15。这套固定配置整体退步，不能概括为 Elasticsearch 普遍优于或劣于其他实现。", "",
              "## 全部 15 题的首个核心正确技能排名", "",
              "正的提前名次代表改善；未进深度不虚构具体名次。四项指标仍只计算 @1/@5/@20/@10。",
              "词法深度 100，融合深度为实际候选并集；表格中的大于 20 排名只是诊断，不计 MRR@20。", "",
              "| case_id | Python BM25 → ES BM25 | Python RRF → ES RRF | 词法 / 融合变化 |", "|---|---|---|---|"]
    for row in source["per_case"]:
        pairs = []
        for key in ("lexical", "fusion"):
            pair = row[key]
            pairs.append(rank_text(pair["before_first_core_rank"], pair["before_depth"]) + " → " + rank_text(pair["after_first_core_rank"], pair["after_depth"]))
        changes = []
        for key in ("lexical", "fusion"):
            pair = row[key]
            changes.append(pair["direction"] + (f" ({pair['rank_gain']:+d})" if pair["rank_gain"] is not None else ""))
        lines.append("| " + " | ".join([row["case_id"], *pairs, " / ".join(changes)]) + " |")
    narratives = {
        "3d-scan-calc": "核心技能 mesh-analysis 从词法第 1 掉出 ES 前 100，失去词法贡献后在融合中从 1 降至 156。ES 第一名 land-the-plane 的 the 在名称与描述合计贡献约 139.23/164.25 分；查询中 the 出现 15 次，且名称字段里只在 70/78,954 条中出现。原实现的查询词去重和拼接字段统计没有相同的重复词/稀有标题词放大。这里是实际 _explain 的证据，并不是按 ID 判断相关性。",
        "trend-anomaly-causal-inference": "256-token 截断是两端共同条件。原实现的 data_cleaning 是词法第 1、E5 第 4；ES 把它排出前 100，转而让连字符命名的 data-cleaning-pipeline-generator 排第一。standard 保留 data_cleaning 下划线 token，而 Python 将其拆成 data、cleaning；ES 的 data 在名称和描述分别贡献约 42.11 和 54.40 分。核心技能少掉词法贡献后，融合从 1 降至 12。",
        "citation-check": "ES 第一名 manage-fake 从 Python 词法第 81 升至第 1，主要靠 fake 的描述约 86.02 分、名称约 59.02 分；有效查询中 fake 重复 6 次。原实现更偏向 research-paper-writer 的 research/academic/citations 等覆盖。首个核心正确技能词法从 11 降至 56，融合从 22 降至 112；两种融合的第一名仍是 E5 第 1 的 file-analysis，所以只看 top1 会漏掉明显的正确技能退后。",
        "scheduling-email-assistant": "有效文本里 meeting 重复 6 次；ES 的 meeting 标题和描述分别贡献约 57.07 与 60.86 分，把实际处理会议转写的 meeting 技能推至词法第一。原词法第一 interview-scheduler 匹配 schedule、duration、slots 等更多调度词。首个核心正确技能词法从 26 掉出前 100，融合从 5 退至 6。",
        "react-performance-debugging": "这是改善案例：核心 react-best-practices 的 E5 排名固定为 29，词法仅从 37 升至 36，但原融合第一 nextjs-anti-patterns 的词法名次从 1 降到 81（E5 仍为 30），双路总排名优势大幅减弱，因此核心技能融合从 7 升到 1。ES 词法第一却是匹配 do/work/must 等词的 do-work，不能把融合改善归因于 ES 词法 top1 更相关。",
        "exoplanet-detection-period": "首个核心正确技能从 Python 词法前 100 之外进入 ES 第 78，是比较深度内的召回改善，但仍不改善本题四个截断指标；融合首个核心正确名次仍为 24。ES 第一名 the-optimizer 的 name:the 单项约 107.12 分，查询 the 出现 14 次；两个词法 top1 都不是应据此认定的正确答案。"
    }
    lines += ["", "## 差异最大的代表题及实际匹配证据", "",
              "先按已观测位移或超出深度时可确定的最小位移选前四题，再补改善/进入深度的代表题。",
              "选题发生在四组预测及评分完成之后，不反馈到检索配置。以下原话和技能名均为实验数据。"]
    labels = {"python-bm25": "Python BM25", "elasticsearch-bm25": "ES BM25", "python-rrf": "Python RRF", "elasticsearch-rrf": "ES RRF"}
    for case in analyses:
        task = case["case_id"].split("__")[0]
        lines += ["", "### " + task, "", narratives[task], "",
                  "<details><summary>用户原话（完整；实际检索另受共同 256-token 限制）</summary>", "", "~~~~text",
                  "\n".join(line.rstrip() for line in case["user_request"].splitlines()), "~~~~", "", "</details>", "",
                  "| 方法 | 排第一的原始 skill_id | 技能名 | 该技能的 Python词法 / ES词法 / E5 排名 |", "|---|---|---|---|"]
        for name, top in case["top1"].items():
            routes = " / ".join(str(top["route_ranks"][route]) if top["route_ranks"][route] is not None else ">100"
                                for route in ("python_bm25", "elasticsearch_bm25", "e5"))
            lines.append("| " + " | ".join([labels[name], top["skill_id"], top["name"], routes]) + " |")
        lines += ["", "- Python 独有查询 token：`" + ", ".join(case["python_only_query_terms"]) + "`。",
                  "- ES 独有查询 token：`" + ", ".join(case["es_only_query_terms"]) + "`。",
                  "- Python 词法第一名的实际匹配词：`" + ", ".join(case["top1"]["python-bm25"]["python_matching_terms"]) + "`。",
                  "- ES 词法第一名的实际匹配词：`" + ", ".join(case["top1"]["elasticsearch-bm25"]["es_matching_terms"]) + "`。", "",
                  "| ES 第一名的实际词项贡献 | 分数 | boost | 字段长度 / 平均长度 |", "|---|---:|---:|---|"]
        for weight in case["top1"]["elasticsearch-bm25"]["explain_terms"][:5]:
            stats = weight["stats"]
            lines.append(f"| {weight['field']}:{weight['term']} | {weight['contribution']:.4f} | {stats.get('boost', '—')} | {stats.get('field_length', '—')} / {stats.get('average_field_length', '—')} |")
    lines += ["", "## 复现命令与文件", "",
              "先按[运行指南](retrieval-usage.md)准备原始固定 A 快照、完整候选库和 E5 缓存。",
              "软件安装脚本当前针对 macOS ARM64，发行包和索引均在 `.cache/elasticsearch/`，不安装到全局。",
              "节点只监听 127.0.0.1:19200/19300，512 MB heap、免费 basic，实验结束应停止。",
              "首次安装先估算下载、解压和 200 MB 索引预留，超过项目 5 GB 上限则拒绝继续。", "",
              "```sh", ".venv/bin/python -B -m scripts.project_python -m scripts.compare_rrf",
              ".venv/bin/python -B -m scripts.project_python -m scripts.local_elasticsearch install",
              ".venv/bin/python -B -m scripts.project_python -m scripts.local_elasticsearch start",
              ".venv/bin/python -B -m scripts.project_python -m scripts.compare_elasticsearch",
              "cp .cache/issue7/es-rankings.json .cache/issue7/before-restart.json",
              ".venv/bin/python -B -m scripts.project_python -m scripts.local_elasticsearch stop",
              ".venv/bin/python -B -m scripts.project_python -m scripts.local_elasticsearch start",
              ".venv/bin/python -B -m scripts.project_python -m scripts.compare_elasticsearch",
              ".venv/bin/python -B -m scripts.project_python -m scripts.report_elasticsearch_comparison --before-restart .cache/issue7/before-restart.json",
              ".venv/bin/python -B -m scripts.project_python -m scripts.local_elasticsearch stop", "```", "",
              "首次 compare_rrf 生成 `.cache/issue6/controls.json`，后续身份匹配时复用；compare_elasticsearch 不编码 E5。",
              "", "核验结果", ""]
    for method in ("bm25", "e5", "rrf"):
        record = baseline.get(method) if isinstance(baseline, dict) else None
        lines.append(f"- {method.upper()} 基线 top20 {verification_status(record, BASELINE_FLAG)}")
    lines += [f"- ES 重启前后 top100 排名和分数 {verification_status(summary['restart_verification'], RESTART_FLAG)}", "",
              "建索引前会核对本机节点的版本和集群名。若写入中断，重新运行 compare_elasticsearch 即可。",
              "已有索引的身份匹配时，脚本会补齐缺失行并核对总数。身份不匹配时会退出。",
              f"实测索引 store {source['index_store_bytes']:,} bytes；冻结 E5、原始预测、完整 explain 和运行日志均不提交。",
              "[issue7.json](../reports/person_b/issue7.json) 保存精简配置、全部逐题排名和选定原话/匹配证据。", "",
              "这些是 **dev + Query Only + 此固定 ES 配置** 的结果，不是正式历史、Go 联调或 test 集效果。",
              "本实验未调用付费 API，C 的正式 BM25 接口仍使用原 Python 实现。", "",
              "官方配置说明：[BM25 similarity](https://www.elastic.co/guide/en/elasticsearch/reference/8.17/index-modules-similarity.html)、",
              "[standard analyzer](https://www.elastic.co/guide/en/elasticsearch/reference/8.17/analysis-standard-analyzer.html)、",
              "[multi_match](https://www.elastic.co/guide/en/elasticsearch/reference/8.17/query-dsl-multi-match-query.html)、",
              "[Explain API](https://www.elastic.co/guide/en/elasticsearch/reference/8.17/search-explain.html)。", ""]
    (ROOT / "docs/issue7-elasticsearch-comparison.md").write_text("\n".join(lines), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--before-restart", type=Path, help="compare this saved pre-restart es-rankings.json with the current run")
    main(parser.parse_args().before_restart)
