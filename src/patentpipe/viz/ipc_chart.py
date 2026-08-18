"""chart: IPC構成比（筆頭IPCセクション）。

(1) 全社比較ヒートマップ  (2) 企業別 積み上げ棒の年推移(small multiples)。
"""
from __future__ import annotations

from pathlib import Path

import polars as pl

from . import style as st
from .registry import VizContext, register_chart
from .timeseries_chart import _year_ticks   # 年目盛りの間引きは全図で同じ規則にする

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
    # 年目盛りはパネルの実幅から間引く（53年分を4年刻みで置くと黒帯になる）
    year_pos = {y: i for i, y in enumerate(years)}
    tick_years = [y for y in st.year_ticks(years, axes[0], label_pt=8.5) if y in year_pos]
    xticks = [year_pos[y] for y in tick_years]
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
            ax.set_xticklabels([str(y) for y in tick_years], fontsize=8.5)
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


@register_chart("ipc_section_trend")
def ipc_section_trend(ctx: VizContext) -> list[Path]:
    """主要1セクションだけを取り出した折れ線（全社比較）。

    積み上げ棒は「その年の内訳」は読めるが、**特定セクションの経年変化**は
    積み上がる位置が毎年ずれるため目で追えない（積み上げ図の構造的な弱点）。
    主戦場となるセクションを1つ選び、構成比の推移を素直な折れ線で並べる。
    """
    ipc = ctx.results.get("ipc_composition")
    if ipc is None or ipc.height == 0:
        return []
    base = ipc.filter(
        (pl.col("basis") == "application")
        & (pl.col("ipc_basis") == "primary")
        & (pl.col("scheme") == "ipc_section")
    )
    if base.height == 0:
        return []

    # 主戦場＝全社の件数合計が最大のセクション
    top = (
        base.group_by("code").agg(pl.col("count").sum().alias("n"))
        .sort("n", descending=True)
    )
    section = top.get_column("code")[0]
    sec = base.filter(pl.col("code") == section)
    years = sorted(sec.get_column("year").unique().to_list())
    if len(years) < 2:
        return []

    jp = ctx.jp_ok
    cids = sorted(sec.get_column("company_id").unique().to_list(), key=st.company_slot)
    fig, ax = st.page(height=5.2)
    ends: list[tuple[float, str, str]] = []
    for cid in cids:
        cdf = sec.filter(pl.col("company_id") == cid).sort("year")
        if cdf.height == 0:
            continue
        color = st.company_color(cid)
        xs = cdf.get_column("year").to_list()
        ys = cdf.get_column("ratio").to_list()
        ax.plot(xs, ys, color=color, linewidth=1.8, solid_capstyle="round")
        st.line_end(ax, xs[-1], ys[-1], color, st.company_marker(cid))
        ends.append((ys[-1], ctx.label(cid, cdf.get_column("company_name")[0]), color))
    if not ends:
        return []

    ax.set_xlim(years[0], years[-1])
    ax.set_xticks(_year_ticks(years, ax))
    # 上限は「全期間の最大値」基準。終点だけで決めると空白だらけの版面になる
    ax.set_ylim(0, min(1.0, max(sec.get_column("ratio").to_list()) * 1.25))
    st.percent_axis(ax, "y")
    st.style_axes(ax, grid="y")
    label = _section_label(section, jp).replace("\n", " ")
    st.axis_note(ax, y_text=(f"{label} の構成比" if jp else f"share of {section}"),
                 x_text=("出願年" if jp else "Application year"))
    st.rail_labels(ax, ends)
    st.header(
        fig,
        (f"主戦場セクション {label} の構成比推移" if jp else f"Share trend of IPC section {section}")
        + ctx.title_suffix,
        sub=("積み上げ棒では追えない「1セクションの増減」だけを取り出した図"
             if jp else "single section extracted from the stacked view"),
    )
    st.footer(fig, (
        f"筆頭IPC・出願年基準 ・ 全社の件数が最大のセクションを自動選択 ・ "
        f"数値はCSV ipc_composition.csv"
        if jp else f"primary IPC, largest section"
    ))
    p = ctx.fig_dir / "ipc_section_trend.png"
    st.save(fig, p)
    return [p]
