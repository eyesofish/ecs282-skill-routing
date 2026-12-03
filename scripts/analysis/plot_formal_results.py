#!/usr/bin/env python3
"""Draw the report figures from analyze_runs.py output.

Figure 1 (main cohort): task-paired change in a metric against the same task's
no-history case, per history condition, strategy and retriever, with the 95%
bootstrap interval stored by analyze_runs.py.

Figure 2 (diagnostic cohort): mean metric per condition for each strategy and
retriever. The dependent request without history is the baseline.

Usage:
    python scripts/analysis/plot_formal_results.py \
        --main reports/formal-117b1c8/main-analysis.json \
        --diagnostic reports/formal-117b1c8/diagnostic-analysis.json \
        --out-dir reports/formal-117b1c8/figures

Requires matplotlib (not in requirements-dev.txt; plotting only).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

METHODS = (("bm25", "BM25"), ("e5", "E5"), ("rrf", "RRF"))
# Fixed categorical order; validated palette (light surface). Marker shape is the
# secondary encoding because two hues sit below 3:1 contrast on white.
STRATEGIES = (
    ("query_only", "Query Only", "#257de0", "o"),
    ("fixed_window", "Fixed Window", "#f47230", "s"),
    ("query_rewriting", "Query Rewriting", "#00b894", "^"),
)
MAIN_CONDITIONS = (
    "related-500", "related-2000", "related-4000",
    "unrelated-500", "unrelated-2000", "unrelated-4000",
)
MAIN_TICKS = ("R-500", "R-2k", "R-4k", "U-500", "U-2k", "U-4k")
DIAG_CONDITIONS = (
    "dependent-no-history", "dependent-related-500",
    "dependent-related-2000", "dependent-related-4000",
)
DIAG_TICKS = ("none", "500", "2k", "4k")
TEXT = "#1f1f1f"
MUTED = "#6b6b6b"
GRID = "#e6e6e6"


def style_axes(ax) -> None:
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(MUTED)
        ax.spines[side].set_linewidth(0.6)
    ax.tick_params(colors=MUTED, labelcolor=TEXT, labelsize=7, width=0.6, length=2.5)
    ax.yaxis.grid(True, color=GRID, linewidth=0.6)
    ax.set_axisbelow(True)


def index(rows: list[dict], *keys: str) -> dict:
    return {tuple(r[k] for k in keys): r for r in rows if r.get("label_type") == "all"}


def plot_main(analysis: dict, metric: str, out: Path) -> None:
    rows = index(analysis["versus_no_history"], "method", "strategy", "condition_id")
    tasks = analysis["inputs"]["tasks"]
    fig, axes = plt.subplots(1, 3, figsize=(6.3, 2.25), sharey=True)
    offsets = (-0.22, 0.0, 0.22)
    for ax, (method, method_label) in zip(axes, METHODS):
        style_axes(ax)
        ax.axhline(0, color=MUTED, linewidth=0.8, zorder=1)
        for (strategy, label, color, marker), dx in zip(STRATEGIES, offsets):
            xs, ys, lo, hi = [], [], [], []
            for i, cond in enumerate(MAIN_CONDITIONS):
                m = rows[(method, strategy, cond)]["metrics"][metric]
                xs.append(i + dx)
                ys.append(m["mean_difference"])
                lo.append(m["mean_difference"] - m["ci95"][0])
                hi.append(m["ci95"][1] - m["mean_difference"])
            ax.errorbar(xs, ys, yerr=[lo, hi], fmt=marker, color=color, ms=4,
                        mec="white", mew=0.6, elinewidth=1.0, capsize=0,
                        label=label, zorder=3)
        ax.axvline(2.5, color=GRID, linewidth=0.8, zorder=0)
        ax.set_xticks(range(len(MAIN_TICKS)), MAIN_TICKS)
        ax.set_title(method_label, fontsize=8, color=TEXT, pad=3)
    axes[0].set_ylabel(f"Δ{metric} vs. no history", fontsize=7.5, color=TEXT)
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="upper center", ncol=3, frameon=False,
               fontsize=7, bbox_to_anchor=(0.5, 1.02))
    fig.text(0.5, 0.005, f"History condition (R = related, U = unrelated; tokens). "
             f"Paired by task, n = {tasks} tasks; bars = 95% bootstrap CI.",
             ha="center", fontsize=6.5, color=MUTED)
    fig.tight_layout(rect=(0, 0.04, 1, 0.92), w_pad=0.6)
    save(fig, out)


def plot_diagnostic(analysis: dict, metric: str, out: Path) -> None:
    rows = index(analysis["summary"], "method", "strategy", "condition_id")
    tasks = analysis["inputs"]["tasks"]
    fig, axes = plt.subplots(1, 3, figsize=(6.3, 2.1), sharey=True)
    for ax, (method, method_label) in zip(axes, METHODS):
        style_axes(ax)
        for strategy, label, color, marker in STRATEGIES:
            ys = [rows[(method, strategy, c)]["metrics"][metric] for c in DIAG_CONDITIONS]
            ax.plot(range(len(ys)), ys, color=color, linewidth=2, marker=marker,
                    ms=5, mec="white", mew=0.6, label=label, zorder=3)
        ax.set_xticks(range(len(DIAG_TICKS)), DIAG_TICKS)
        ax.set_ylim(bottom=0)
        ax.set_title(method_label, fontsize=8, color=TEXT, pad=3)
    axes[0].set_ylabel(f"Mean {metric}", fontsize=7.5, color=TEXT)
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="upper center", ncol=3, frameon=False,
               fontsize=7, bbox_to_anchor=(0.5, 1.02))
    fig.text(0.5, 0.005, f"Related history length before the dependent request "
             f"(tokens); n = {tasks} tasks per point.",
             ha="center", fontsize=6.5, color=MUTED)
    fig.tight_layout(rect=(0, 0.04, 1, 0.92), w_pad=0.6)
    save(fig, out)


def save(fig, out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out.with_suffix(".pdf"), bbox_inches="tight")
    fig.savefig(out.with_suffix(".png"), dpi=200, bbox_inches="tight")
    plt.close(fig)
    print(f"wrote {out.with_suffix('.pdf')} and .png")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--main", type=Path, required=True)
    parser.add_argument("--diagnostic", type=Path, required=True)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--metric", default="MRR@20",
                        choices=("Hit@1", "Hit@5", "MRR@20", "NDCG@10"))
    args = parser.parse_args()
    plt.rcParams.update({"font.family": "serif", "pdf.fonttype": 42})
    main_analysis = json.loads(args.main.read_text(encoding="utf-8"))
    diag_analysis = json.loads(args.diagnostic.read_text(encoding="utf-8"))
    plot_main(main_analysis, args.metric, args.out_dir / "main-paired-delta")
    plot_diagnostic(diag_analysis, args.metric, args.out_dir / "diagnostic-recovery")


if __name__ == "__main__":
    main()
