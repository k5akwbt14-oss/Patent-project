"""chart: IPC構成比（筆頭IPCセクション）。

(1) 全社比較ヒートマップ  (2) 企業別 積み上げ棒の年推移(small multiples)。
"""
from __future__ import annotations

from pathlib import Path

import matplotlib.pyplot as plt
import polars as pl
from matplotlib.colors import LinearSegmentedColormap

from .registry import VizContext, register_chart

# シーケンシャル単一色相（ブルー・明→暗）。量(構成比)向けの検証済みランプ。
# 最も薄い step は「ほぼゼロ」を表し背景に溶ける。
_SEQ_BLUE_STEPS = [
    "#cde2fb", "#b7d3f6", "#9ec5f4", "#86b6ef", "#6da7ec", "#5598e7", "#3987e5",
    "#2a78d6", "#256abf", "#1c5cab", "#184f95", "#104281", "#0d366b",
]
SEQ_BLUE = LinearSegmentedColormap.from_list("seq_blue", _SEQ_BLUE_STEPS)

# テキスト用インク（系列色ではなく中立インクで数値を書く）
_INK_DARK = "#1f2933"
_INK_LIGHT = "#ffffff"
_SURFACE = "#ffffff"

# IPCセクション名（横軸の補足用）。jp_ok=False時は英語にフォールバック。
IPC_SECTION_JP = {
    "A": "生活必需品",
    "B": "処理・運輸",
    "C": "化学・冶金",
    "D": "繊維・紙",
    "E": "固定構造物",
    "F": "機械・加熱",
    "G": "物理",
    "H": "電気",
}
IPC_SECTION_EN = {
    "A": "Necessities",
    "B": "Operations",
    "C": "Chemistry",
    "D": "Textiles",
    "E": "Constructions",
    "F": "Mechanical",
    "G": "Physics",
    "H": "Electricity",
}


def _section_label(code: str, jp: bool) -> str:
    """'C' -> 'C\n化学・冶金'（軸ラベル用）。未知コードはコードのみ。"""
    names = IPC_SECTION_JP if jp else IPC_SECTION_EN
    name = names.get(code)
    return f"{code}\n{name}" if name else code


@register_chart("ipc_composition")
def ipc_composition(ctx: VizContext) -> list[Path]:
    ipc = ctx.results.get("ipc_composition")
    if ipc is None or ipc.height == 0:
        return []

    # 出願年基準・筆頭・IPCセクションに絞る
    base = ipc.filter(
        (pl.col("basis") == "application")
        & (pl.col("ipc_basis") == "primary")
        & (pl.col("scheme") == "ipc_section")
    )
    if base.height == 0:
        return []

    jp = ctx.jp_ok
    companies = sorted(base.get_column("company_id").unique().to_list())
    sections = sorted(base.get_column("code").unique().to_list())
    id2name = {r[0]: r[1] for r in base.select(["company_id", "company_name"]).unique().iter_rows()}
    paths = []

    # (1) ヒートマップ: 全期間集計の company×section シェア
    agg = base.group_by(["company_id", "code"]).agg(pl.col("count").sum().alias("c"))
    tot = agg.group_by("company_id").agg(pl.col("c").sum().alias("t"))
    agg = agg.join(tot, on="company_id").with_columns((pl.col("c") / pl.col("t")).alias("share"))

    mat = [
        [
            (v.get_column("share")[0] if (v := agg.filter((pl.col("company_id") == cid) & (pl.col("code") == sec))).height else 0.0)
            for sec in sections
        ]
        for cid in companies
    ]
    nrow, ncol = len(companies), len(sections)
    fig, ax = plt.subplots(figsize=(max(7, ncol * 1.25), max(3, nrow * 0.82)))
    fig.patch.set_facecolor(_SURFACE)
    ax.set_facecolor(_SURFACE)

    # pcolormesh：セル間に均一な白境界を入れてマス目を際立たせる（シーケンシャル単一色相）。
    vmax = max((max(row) for row in mat), default=0.0) or 1.0
    mesh = ax.pcolormesh(
        mat, cmap=SEQ_BLUE, vmin=0.0, vmax=vmax,
        edgecolors=_SURFACE, linewidth=2.0,
    )
    ax.invert_yaxis()  # 先頭企業を上に
    ax.set_aspect("auto")

    # 目盛りはセル中央・マーク線は消してすっきり
    ax.set_xticks([j + 0.5 for j in range(ncol)])
    ax.set_xticklabels([_section_label(s, jp) for s in sections], fontsize=9)
    ax.set_yticks([i + 0.5 for i in range(nrow)])
    ax.set_yticklabels([ctx.label(c, id2name.get(c, c)) for c in companies], fontsize=9)
    ax.tick_params(length=0)
    for sp in ax.spines.values():
        sp.set_visible(False)

    ax.set_title(
        ("筆頭IPCセクション構成比（全社比較）" if jp else "Primary IPC section share") + ctx.title_suffix,
        loc="left", fontsize=13, fontweight="bold", pad=12,
    )

    # 各マスに割合(%)。濃いマスは白字、薄いマスは濃インクでコントラスト確保。
    for i in range(nrow):
        for j in range(ncol):
            share = mat[i][j]
            if share <= 0:
                continue
            # セル背景色の輝度から文字色を自動決定（薄いセル→濃紺 / 濃いセル→白）
            r, g, b, _ = SEQ_BLUE(share / vmax if vmax else 0.0)
            lum = 0.299 * r + 0.587 * g + 0.114 * b
            ax.text(
                j + 0.5, i + 0.5, f"{share * 100:.0f}%",
                ha="center", va="center", fontsize=9,
                color=_INK_LIGHT if lum < 0.55 else _INK_DARK,
            )

    # カラーバーは非表示（全セルに数値があるため冗長）。グラフ領域をすっきりさせる。
    fig.tight_layout()
    p1 = ctx.fig_dir / "ipc_heatmap.png"
    fig.savefig(p1, dpi=150, facecolor=_SURFACE)
    plt.close(fig)
    paths.append(p1)

    # (2) 企業別 積み上げ棒（年推移）
    years = sorted(base.get_column("year").unique().to_list())
    ncol = min(3, len(companies)) or 1
    nrow = (len(companies) + ncol - 1) // ncol
    fig, axes = plt.subplots(nrow, ncol, figsize=(5 * ncol, 3.2 * nrow), squeeze=False)
    for idx, cid in enumerate(companies):
        ax = axes[idx // ncol][idx % ncol]
        cdf = base.filter(pl.col("company_id") == cid)
        bottom = [0.0] * len(years)
        for sec in sections:
            vals = [
                (v.get_column("ratio")[0] if (v := cdf.filter((pl.col("year") == y) & (pl.col("code") == sec))).height else 0.0)
                for y in years
            ]
            ax.bar(range(len(years)), vals, bottom=bottom, label=sec)
            bottom = [b + v for b, v in zip(bottom, vals)]
        ax.set_title(ctx.label(cid, id2name.get(cid, cid)), fontsize=9)
        ax.set_xticks(range(len(years)))
        ax.set_xticklabels([str(y) for y in years], rotation=90, fontsize=6)
        ax.set_ylim(0, 1)
    for idx in range(len(companies), nrow * ncol):
        fig.delaxes(axes[idx // ncol][idx % ncol])
    handles, labels = axes[0][0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="upper right", fontsize=7, ncol=2)
    fig.suptitle(("企業別 筆頭IPCセクション構成比の推移" if jp else "Primary IPC section trend by company") + ctx.title_suffix)
    fig.tight_layout(rect=(0, 0, 1, 0.96))
    p2 = ctx.fig_dir / "ipc_stacked_by_company.png"
    fig.savefig(p2, dpi=120)
    plt.close(fig)
    paths.append(p2)
    return paths
