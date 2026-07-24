"""chart: 個人依存度（キーパーソン・リスク）の可視化 3種。

プライバシー厳守: 個人名は一切出さない（集約シェア・匿名ランクのみ）。

1. 企業別・上位発明者シェアの100%積み上げ棒（本命）
     内訳=[1位, 2〜3位, 4〜5位, その他]。1人依存が高い会社ほど最下段(1位)が厚い。
     -> inventor_dependence_stacked.png
2. CR3ランキング（横棒）: 各社の上位3発明者合計シェアを高い順に。役員報告向け。
     -> inventor_cr3_ranking.png
3. パレート図（1社）: 対象社の発明者別出願数(多い順の棒)＋累積割合(折れ線, 第2軸)。80%補助線。
     x=匿名ランク(発明者#1..)。対象社は既定で cr3 最大の社（settingsで指定可）。
     -> inventor_pareto_<company_id>.png
"""
from __future__ import annotations

from pathlib import Path

import matplotlib.pyplot as plt
import polars as pl

from .registry import VizContext, register_chart

_SEG_COLS = ["rank1_share", "rank2_3_share", "rank4_5_share", "others_share"]


def _overall(ic: pl.DataFrame) -> pl.DataFrame:
    return ic.filter(pl.col("scope") == "overall")


@register_chart("inventor_dependence_stacked")
def inventor_dependence_stacked(ctx: VizContext) -> list[Path]:
    ic = ctx.results.get("inventor_concentration")
    if ic is None or ic.height == 0:
        return []
    ov = _overall(ic).sort("rank1_share", descending=True)
    if ov.height == 0:
        return []
    jp = ctx.jp_ok

    companies = ov.get_column("company_id").to_list()
    labels = [ctx.label(c, n) for c, n in zip(companies, ov.get_column("company_name").to_list())]
    seg_labels = (
        ["1位", "2〜3位", "4〜5位", "その他"] if jp else ["#1", "#2-3", "#4-5", "others"]
    )
    colors = ["#c1121f", "#f08c00", "#ffd166", "#adb5bd"]

    fig, ax = plt.subplots(figsize=(max(6, len(companies) * 1.3), 5))
    bottom = [0.0] * len(companies)
    x = range(len(companies))
    for col, lab, color in zip(_SEG_COLS, seg_labels, colors):
        vals = [v if v is not None else 0.0 for v in ov.get_column(col).to_list()]
        ax.bar(x, vals, bottom=bottom, label=lab, color=color)
        for i, (b, v) in enumerate(zip(bottom, vals)):
            if v >= 0.05:  # 5%以上のセグメントに%注記
                ax.text(i, b + v / 2, f"{v*100:.0f}%", ha="center", va="center", fontsize=7)
        bottom = [b + v for b, v in zip(bottom, vals)]
    ax.set_xticks(list(x))
    ax.set_xticklabels(labels, rotation=20, ha="right")
    ax.set_ylim(0, 1)
    ax.set_ylabel("発明者シェア" if jp else "inventor share")
    ax.set_title(("企業別 上位発明者への依存度（1位が厚い＝1人依存）" if jp else "Top-inventor dependence by company") + ctx.title_suffix)
    ax.legend(fontsize=8, ncol=4, loc="upper center", bbox_to_anchor=(0.5, -0.12))
    fig.tight_layout()
    p = ctx.fig_dir / "inventor_dependence_stacked.png"
    fig.savefig(p, dpi=120)
    plt.close(fig)
    return [p]


@register_chart("inventor_cr3_ranking")
def inventor_cr3_ranking(ctx: VizContext) -> list[Path]:
    ic = ctx.results.get("inventor_concentration")
    if ic is None or ic.height == 0:
        return []
    ov = _overall(ic).sort("cr3", descending=False)  # 横棒は下から上へ昇順→上が最大
    if ov.height == 0:
        return []
    jp = ctx.jp_ok

    labels = [ctx.label(c, n) for c, n in zip(ov.get_column("company_id").to_list(), ov.get_column("company_name").to_list())]
    vals = [v if v is not None else 0.0 for v in ov.get_column("cr3").to_list()]

    fig, ax = plt.subplots(figsize=(8, max(3, len(labels) * 0.6)))
    y = range(len(labels))
    ax.barh(list(y), vals, color="#1d3557")
    for i, v in enumerate(vals):
        ax.text(v + 0.01, i, f"{v*100:.0f}%", va="center", fontsize=8)
    ax.set_yticks(list(y))
    ax.set_yticklabels(labels)
    ax.set_xlim(0, min(1.0, max(vals) * 1.25 if vals else 1.0))
    ax.set_xlabel("上位3発明者の合計シェア (CR3)" if jp else "Top-3 inventor share (CR3)")
    ax.set_title(("キーパーソン集中度 CR3 ランキング" if jp else "Key-person concentration CR3 ranking") + ctx.title_suffix)
    fig.tight_layout()
    p = ctx.fig_dir / "inventor_cr3_ranking.png"
    fig.savefig(p, dpi=120)
    plt.close(fig)
    return [p]


@register_chart("inventor_pareto")
def inventor_pareto(ctx: VizContext) -> list[Path]:
    dist = ctx.results.get("inventor_distribution")
    ic = ctx.results.get("inventor_concentration")
    if dist is None or dist.height == 0:
        return []
    jp = ctx.jp_ok

    # 対象社: settings 指定 > cr3最大の社（自動）
    target = ""
    raw = getattr(ctx.settings, "raw", {}) or {} if ctx.settings is not None else {}
    target = (raw.get("inventor", {}) or {}).get("pareto_company", "") or ""
    if not target and ic is not None and ic.height > 0:
        ov = _overall(ic)
        if ov.height > 0:
            target = ov.sort("cr3", descending=True).get_column("company_id")[0]
    if not target:
        target = dist.get_column("company_id")[0]

    d = dist.filter(pl.col("company_id") == target).sort("inventor_rank")
    if d.height == 0:
        return []
    cname = d.get_column("company_name")[0]

    ranks = d.get_column("inventor_rank").to_list()
    counts = d.get_column("patent_count").to_list()
    cum = d.get_column("cumulative_share").to_list()

    fig, ax1 = plt.subplots(figsize=(max(7, len(ranks) * 0.25), 5))
    ax1.bar(ranks, counts, color="#457b9d", alpha=0.85)
    ax1.set_xlabel(("発明者ランク（匿名 #1..）" if jp else "inventor rank (anonymous #1..)"))
    ax1.set_ylabel("出願件数" if jp else "patent count")

    ax2 = ax1.twinx()
    ax2.plot(ranks, [c * 100 for c in cum], color="#e63946", marker=".", ms=4, lw=1.2)
    ax2.axhline(80, color="gray", ls="--", lw=0.8)
    ax2.set_ylim(0, 105)
    ax2.set_ylabel("累積割合 (%)" if jp else "cumulative (%)")

    label = ctx.label(target, cname)
    ax1.set_title((f"発明者パレート図: {label}（80%線）" if jp else f"Inventor Pareto: {label}") + ctx.title_suffix)
    fig.tight_layout()
    p = ctx.fig_dir / f"inventor_pareto_{target}.png"
    fig.savefig(p, dpi=120)
    plt.close(fig)
    return [p]
