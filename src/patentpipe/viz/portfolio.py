"""chart: 技術ポートフォリオ（技術強みマップ）。

1. 強み俯瞰ヒートマップ: 行=会社, 列=技術(分野), 色=RTA(1.0中心の発散カラーマップ)。
   RTA>1 が「強み」色。各マスにRTA数値。レンジは 1.0 を中心に**左右対称**にする
   （TwoSlopeNorm の非対称レンジは弱い側/強い側で濃さの意味が変わり誤読を生む）。
2. 伸び率×規模バブル: X=count, Y=cagr, サイズ=count, 色=RTA, ラベル=技術名。
   右上×高RTA が「次の柱」。会社ごとの small multiples（軸は全社共通＝比較可能）。
"""
from __future__ import annotations

from pathlib import Path

import matplotlib.colors as mcolors
import polars as pl

from . import style as st
from .registry import VizContext, register_chart


def _pick_axis(pf: pl.DataFrame) -> str:
    """描画に使う技術軸。分野(field)があれば優先、無ければ ipc_subclass。"""
    axes = pf.get_column("tech_axis").unique().to_list()
    return "field" if "field" in axes else ("ipc_subclass" if axes else "field")


def _declutter(ax, points: list[tuple[float, float, str]], fontsize: float = 8.5,
               min_gap_pt: float = 11.0) -> None:
    """バブルのラベルを脇に置き、縦に重なる分だけずらして引き出し線で結ぶ。

    points : [(x, y, ラベル), ...]（データ座標）
    パネル右端にはみ出す位置の点は、ラベルを左側へ回して枠外への流出を防ぐ。
    """
    if not points:
        return
    y0, y1 = ax.get_ylim()
    x0, x1 = ax.get_xlim()
    fig = ax.figure
    h_pt = ax.get_position().height * fig.get_figheight() * 72.0
    w_pt = ax.get_position().width * fig.get_figwidth() * 72.0
    span = (y1 - y0) or 1.0
    ordered = sorted(points, key=lambda p: p[1])
    orig = [(p[1] - y0) / span * h_pt for p in ordered]
    pos = list(orig)
    for i in range(1, len(pos)):
        if pos[i] - pos[i - 1] < min_gap_pt:
            pos[i] = pos[i - 1] + min_gap_pt
    over = pos[-1] - h_pt
    if over > 0:
        shift = min(over, pos[0])
        pos = [v - shift for v in pos]
    for (x, y, text), p0, p1 in zip(ordered, orig, pos):
        dy = p1 - p0
        # 概算の文字幅（全角=fontsize pt）で右にはみ出すかを判定してから向きを決める
        need_pt = len(text) * fontsize + 14
        x_pt = (x - x0) / ((x1 - x0) or 1.0) * w_pt
        right = x_pt + need_pt <= w_pt
        arrow = (dict(arrowstyle="-", color=st.BASELINE, linewidth=0.6, shrinkA=0, shrinkB=2)
                 if abs(dy) > 2.0 else None)
        ax.annotate(text, (x, y), xytext=(11 if right else -11, dy),
                    textcoords="offset points", fontsize=fontsize,
                    color=st.INK_SECONDARY, va="center",
                    ha="left" if right else "right",
                    annotation_clip=False, arrowprops=arrow)


@register_chart("portfolio")
def portfolio(ctx: VizContext) -> list[Path]:
    pf = ctx.results.get("portfolio")
    if pf is None or pf.height == 0:
        return []
    axis = _pick_axis(pf)
    base = pf.filter(pl.col("tech_axis") == axis)
    if base.height == 0:
        return []

    jp = ctx.jp_ok
    paths: list[Path] = []
    # 行の並びは企業スロット順で固定（他グラフと同じ並び）
    companies = sorted(base.get_column("company_id").unique().to_list(), key=st.company_slot)
    id2name = {r[0]: r[1] for r in base.select(["company_id", "company_name"]).unique().iter_rows()}
    techs = base.select(["tech_code", "tech_name"]).unique().sort("tech_code")
    tech_codes = techs.get_column("tech_code").to_list()
    tech_labels = techs.get_column("tech_name").to_list() if jp else tech_codes

    # ---- (1) RTA ヒートマップ ----
    mat = []
    for cid in companies:
        row = []
        for tc in tech_codes:
            v = base.filter((pl.col("company_id") == cid) & (pl.col("tech_code") == tc))
            row.append(v.get_column("rta")[0] if (v.height and v.get_column("rta")[0] is not None) else float("nan"))
        mat.append(row)

    flat = [x for r in mat for x in r if x == x]  # NaN除外
    dev = max((abs(x - 1.0) for x in flat), default=0.1) or 0.1
    dev *= 1.08  # 端に貼り付かせない
    norm = mcolors.Normalize(vmin=1.0 - dev, vmax=1.0 + dev)

    nrow, ncol = len(companies), len(tech_codes)
    cell_w, cell_h, pad_b = st.HEAT_CELL_W, st.HEAT_CELL_H, 0.80  # 列ラベルは1行
    fig, ax = st.page(height=st.PAD_T + nrow * cell_h + pad_b,
                      plot_w=ncol * cell_w, pad_b=pad_b)
    st.draw_heatmap(
        ax, mat, [ctx.label(c, id2name.get(c, c)) for c in companies], tech_labels,
        cmap=st.DIVERGING, norm=norm, fmt=lambda v: f"{v:.2f}",
    )
    st.color_key(
        fig, st.DIVERGING, 1.0 - dev, 1.0 + dev,
        ticks=[(1.0 - dev, f"{1 - dev:.2f}"), (1.0, "1.00 " + ("平均" if jp else "avg")),
               (1.0 + dev, f"{1 + dev:.2f}")],
        norm=norm, title="RTA", height_in=nrow * cell_h * 0.62,
    )
    st.header(
        fig,
        ("技術強みマップ（RTA）" if jp else "Tech strength map (RTA)") + ctx.title_suffix,
        sub=("赤=その技術に相対的に強い（RTA>1） / 青=弱い（<1）" if jp
             else "red = RTA > 1 (relative strength)"),
    )
    st.footer(fig, (
        "RTA=その社のその技術シェア ÷ 全社平均シェア ・ 1.00を中心に左右対称の色レンジ ・ 数値はCSV portfolio.csv"
        if jp else "RTA centred on 1.00, symmetric colour range"
    ))
    p1 = ctx.fig_dir / "portfolio_rta_heatmap.png"
    st.save(fig, p1)
    paths.append(p1)

    # ---- (2) 伸び率×規模 バブル（会社ごと small multiples）----
    bub = base.filter(pl.col("cagr").is_not_null() & pl.col("rta").is_not_null())
    if bub.height > 0:
        fig, axes, free = st.page_multiples(len(companies), ncols=2, panel_h=2.05)
        xs_all = bub.get_column("count").to_list()
        ys_all = bub.get_column("cagr").to_list()
        # 軸は全パネル共通。パネルごとに軸が違うと small multiples の意味がなくなる。
        xpad = (max(xs_all) - min(xs_all)) * 0.16 or 1.0
        ypad = (max(ys_all) - min(ys_all)) * 0.09 or 0.05
        xlim = (max(0, min(xs_all) - xpad), max(xs_all) + xpad * 1.6)
        ylim = (min(ys_all) - ypad, max(ys_all) + ypad)
        smax = max(xs_all) or 1
        for idx, cid in enumerate(companies):
            ax = axes[idx]
            ax.set_xlim(*xlim)
            ax.set_ylim(*ylim)
            ax.axhline(0, color=st.BASELINE, lw=0.8, zorder=1)  # 実線ヘアライン（破線は使わない）
            cdf = bub.filter(pl.col("company_id") == cid)
            if cdf.height:
                x = cdf.get_column("count").to_list()
                y = cdf.get_column("cagr").to_list()
                r = cdf.get_column("rta").to_list()
                names = (cdf.get_column("tech_name") if jp else cdf.get_column("tech_code")).to_list()
                sizes = [70 + 330 * (c / smax) for c in x]
                # RTA≒1.0 の円は発散カラーマップの中立色＝ほぼ地の色になるため、
                # ヘアラインの輪郭を与えて「存在」を担保する（重なりの分離も兼ねる）。
                ax.scatter(x, y, s=sizes, c=r, cmap=st.DIVERGING, norm=norm,
                           edgecolors=st.BASELINE, linewidths=0.8, zorder=3)
                _declutter(ax, list(zip(x, y, names)))
            ax.text(0, 1.05, ctx.label(cid, id2name.get(cid, cid)), transform=ax.transAxes,
                    ha="left", va="bottom", fontsize=10.5, fontweight="bold", color=st.INK)
            st.percent_axis(ax, "y")
            st.style_axes(ax, grid="y")
            # 目盛りラベルは左端列・最下段だけ（同じ数字の反復が Excel 感を生む）
            if not st.is_left_panel(fig, idx):
                ax.set_yticklabels([])
            if not st.is_bottom_panel(fig, idx):
                ax.set_xticklabels([])
        if free:
            x, y, w, h = free[0]
            top = y + h * 1.05  # 見出しの高さをパネル題に揃える
            fig.text(x, top, ("読み方" if jp else "how to read"), ha="left", va="top",
                     fontsize=9, color=st.INK_MUTED)
            fig.text(x, top - 0.30 / fig.get_figheight(),
                     ("横軸＝件数、縦軸＝CAGR。\n右へ行くほど数が多く、\n上へ行くほど伸びている。\n円の大きさ＝件数、\n色＝RTA（赤が相対的な強み）。\n軸レンジは全パネル共通。"
                      if jp else "x = count, y = CAGR,\nsize = count, colour = RTA.\nShared axes across panels."),
                     ha="left", va="top", fontsize=9, color=st.INK_SECONDARY, linespacing=1.65)
        st.header(
            fig,
            ("伸び率×規模で見る技術ポートフォリオ" if jp else "Growth x size portfolio") + ctx.title_suffix,
            sub=("横=件数 / 縦=CAGR（年平均成長率）。右上にあるほど「大きくて伸びている」＝次の柱の候補"
                 if jp else "x = count, y = CAGR; colour = RTA"),
        )
        st.footer(fig, (
            "円の大きさ=件数 / 色=RTA ・ 全パネルで軸レンジ共通 ・ 数値はCSV portfolio.csv"
            if jp else "shared axes, colour = RTA"
        ))
        p2 = ctx.fig_dir / "portfolio_growth_bubble.png"
        st.save(fig, p2)
        paths.append(p2)

    return paths
