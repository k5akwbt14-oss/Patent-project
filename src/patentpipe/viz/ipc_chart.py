"""chart: IPC構成比（筆頭IPCセクション）。

(1) 全社比較ヒートマップ  (2) 企業別 積み上げ棒の年推移(small multiples)。
"""
from __future__ import annotations

from pathlib import Path

import polars as pl

from . import style as st
from .registry import VizContext, register_chart

# 色・インクは共通デザイン（style.py）から。ここでは別名だけ用意する。
SEQ_BLUE = st.SEQ_BLUE_SOFT   # 量(構成比)向け 単一色相ブルー 明→暗（最暗端は抑える）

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
    sections = sorted(base.get_column("code").unique().to_list())
    id2name = {r[0]: r[1] for r in base.select(["company_id", "company_name"]).unique().iter_rows()}
    # 行の並びは企業スロット順で固定（全グラフで同じ順に並べる＝読み手の記憶が効く）
    companies = sorted(base.get_column("company_id").unique().to_list(), key=st.company_slot)
    years = sorted(base.get_column("year").unique().to_list())
    paths = []

    # ---- (1) ヒートマップ: 全期間集計の company×section シェア ----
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
    ncol, nrow = len(sections), len(companies)
    # セルは固定寸法。可変にすると2枚のヒートマップで見た目が揃わない。
    cell_w, cell_h, pad_b = st.HEAT_CELL_W, st.HEAT_CELL_H, 0.98  # 列ラベルが2行なので下を広く
    fig, ax = st.page(height=st.PAD_T + nrow * cell_h + pad_b,
                      plot_w=ncol * cell_w, pad_b=pad_b)
    vmax = max((max(row) for row in mat), default=0.0) or 1.0
    vmax = min(1.0, vmax * 1.12)  # 最大値をレンジ上端に貼り付けない（真っ暗なマスを作らない）
    st.draw_heatmap(
        ax, mat, [ctx.label(c, id2name.get(c, c)) for c in companies],
        [_section_label(s, jp) for s in sections],
        cmap=SEQ_BLUE, vmin=0.0, vmax=vmax, fmt=lambda v: f"{v * 100:.0f}%",
        text_color=st.INK,  # 近い値のセルで白黒が入れ替わらないよう固定
    )
    st.color_key(
        fig, SEQ_BLUE, 0.0, vmax,
        ticks=[(0.0, "0%"), (vmax / 2, f"{vmax * 50:.0f}%"), (vmax, f"{vmax * 100:.0f}%")],
        title=("構成比" if jp else "share"), height_in=nrow * cell_h * 0.62,
    )
    st.header(
        fig,
        ("筆頭IPCセクション構成比（全社比較）" if jp else "Primary IPC section share") + ctx.title_suffix,
        sub=("濃いマスほど、その分野に出願が偏っている" if jp else ""),
    )
    st.footer(fig, (
        f"筆頭IPC・出願年基準 ・ {years[0]}–{years[-1]}年の累計 ・ 数値はCSV ipc_composition.csv"
        if jp else f"primary IPC, {years[0]}-{years[-1]}"
    ))
    p1 = ctx.fig_dir / "ipc_heatmap.png"
    st.save(fig, p1)
    paths.append(p1)

    # ---- (2) 企業別 積み上げ棒（年推移）small multiples ----
    #     セクション色はカテゴリカル固定スロット（セクション記号に固定。社ごとに変えない）。
    sec_color = {sec: st.CATEGORICAL[i % len(st.CATEGORICAL)] for i, sec in enumerate(sections)}
    fig, axes, free = st.page_multiples(len(companies), ncols=2, panel_h=1.95)
    gap = 0.008  # 積み上げセグメント間のサーフェス隙間（境界線は引かない）
    xticks = [i for i, y in enumerate(years) if (y - years[0]) % 4 == 0]
    for idx, cid in enumerate(companies):
        ax = axes[idx]
        cdf = base.filter(pl.col("company_id") == cid)
        bottom = [0.0] * len(years)
        for sec in sections:
            vals = [
                (v.get_column("ratio")[0] if (v := cdf.filter((pl.col("year") == y) & (pl.col("code") == sec))).height else 0.0)
                for y in years
            ]
            ax.bar(range(len(years)), [max(0.0, v - gap) for v in vals], bottom=bottom,
                   color=sec_color[sec], width=0.6, linewidth=0)
            bottom = [b + v for b, v in zip(bottom, vals)]
        ax.text(0, 1.04, ctx.label(cid, id2name.get(cid, cid)), transform=ax.transAxes,
                ha="left", va="bottom", fontsize=10.5, fontweight="bold", color=st.INK)
        ax.set_xlim(-0.7, len(years) - 0.3)
        ax.set_ylim(0, 1)
        ax.set_yticks([0, 0.5, 1.0])
        ax.set_xticks(xticks)
        st.percent_axis(ax, "y")
        st.style_axes(ax, grid=None, baseline="bottom")
        # 目盛りラベルは左端列・最下段だけ（同じ数字の反復が Excel 感を生む）
        if not st.is_left_panel(fig, idx):
            ax.set_yticklabels([])
        if st.is_bottom_panel(fig, idx):
            ax.set_xticklabels([str(years[i]) for i in xticks], fontsize=8.5)
        else:
            ax.set_xticklabels([])
    # 空きスロットを凡例に使う（余白の穴を塞ぐ）
    if free:
        x, y, w, h = free[0]
        st.series_key(
            fig, [(_section_label(s, jp).replace("\n", " "), sec_color[s]) for s in sections],
            top=y + h * 1.05, x=x,  # 見出しの高さをパネル題に揃える
            title=("IPCセクション" if jp else "IPC section"),
        )
    st.header(
        fig,
        ("企業別 筆頭IPCセクション構成比の推移" if jp else "Primary IPC section trend by company")
        + ctx.title_suffix,
        sub=("各社の技術構成が年ごとにどう動いたか（縦は各年の100%内訳・縦軸横軸は全社共通）" if jp else ""),
    )
    st.footer(fig, (
        f"筆頭IPC・出願年基準 ・ {years[0]}–{years[-1]}年 ・ 数値はCSV ipc_composition.csv"
        if jp else f"primary IPC, {years[0]}-{years[-1]}"
    ))
    p2 = ctx.fig_dir / "ipc_stacked_by_company.png"
    st.save(fig, p2)
    paths.append(p2)
    return paths
