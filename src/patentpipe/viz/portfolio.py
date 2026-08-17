"""chart: 技術ポートフォリオ（技術強みマップ）。

1. 強み俯瞰ヒートマップ: 行=会社, 列=技術(分野), 色=RTA(1.0中心の発散カラーマップ)。
   RTA>1 が「強み」色。各マスにRTA数値。レンジは 1.0 を中心に**左右対称**にする
   （TwoSlopeNorm の非対称レンジは弱い側/強い側で濃さの意味が変わり誤読を生む）。
2. 技術別 伸び率ドットプロット: 1行=技術, 点=各社のCAGR。同じ行に各社が並ぶので
   「この技術で誰が伸びているか」を1目盛りで比較できる（旧: 会社ごとのバブル）。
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
    cell_w, cell_h = st.HEAT_CELL_W, st.HEAT_CELL_H
    # 分野名は長い（今後さらに増える）。セル幅に収まるよう折り返し、
    # 行数ぶんだけ下余白を足してフッターと衝突させない。
    col_labels = [st.wrap_cjk(t, max_pt=(cell_w - 0.12) * 72.0, fontsize=9.0)
                  for t in tech_labels]
    label_rows = max(l.count("\n") + 1 for l in col_labels) if col_labels else 1
    pad_b = 0.80 + 0.18 * (label_rows - 1)
    fig, ax = st.page(height=st.PAD_T + nrow * cell_h + pad_b,
                      plot_w=ncol * cell_w, pad_b=pad_b)
    st.draw_heatmap(
        ax, mat, [ctx.label(c, id2name.get(c, c)) for c in companies], col_labels,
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

    # ---- (2) 技術別 伸び率ドットプロット（1枚）----
    # 旧: 会社ごと small multiples のバブル（x=件数, y=CAGR, サイズ=件数, 色=RTA）。
    # 位置・面積・色に3つの量を載せると、どれも正確には読めない上に
    # パネルを跨いだ比較（＝この図の目的）が視線移動でしか行えなかった。
    # 新: 1行=技術、点=各社のCAGR。**同じ行の中で各社が横に並ぶ**ので比較が1目盛りで済む。
    #     件数は隣接の RTAヒートマップとCSVが持つ（1枚に詰め込まない）。
    dot = base.filter(pl.col("cagr").is_not_null())
    if dot.height > 0:
        # 行の並びは全社合計件数の多い順（＝業界での大きさ順）
        order = (
            dot.group_by(["tech_code", "tech_name"])
            .agg(pl.col("count").sum().alias("n"))
            .sort("n", descending=True)
        )
        rows = order.get_column("tech_code").to_list()
        row_labels = (order.get_column("tech_name") if jp else order.get_column("tech_code")).to_list()
        nrow = len(rows)

        fig, ax = st.page(height=st.PAD_T + nrow * 0.62 + 0.92, pad_l=1.85)
        vals = dot.get_column("cagr").to_list()
        lo, hi = min(vals), max(vals)
        pad = (hi - lo) * 0.12 or 0.02
        ax.set_xlim(lo - pad, hi + pad)
        ax.set_ylim(nrow - 0.5, -0.5)

        for i, tc in enumerate(rows):
            sub = dot.filter(pl.col("tech_code") == tc)
            ys = sub.get_column("cagr").to_list()
            if len(ys) > 1:
                # 各社の散らばりを1本のヘアラインで示す（点だけだと行の幅が読めない）
                ax.plot([min(ys), max(ys)], [i, i], color=st.GRID, linewidth=1.4,
                        solid_capstyle="round", zorder=1)
            for r in sub.iter_rows(named=True):
                ax.plot([r["cagr"]], [i], marker=st.company_marker(r["company_id"]),
                        markersize=7, color=st.company_color(r["company_id"]),
                        markeredgecolor=st.SURFACE, markeredgewidth=1.2,
                        linestyle="none", zorder=3)

        ax.axvline(0, color=st.BASELINE, linewidth=0.9, zorder=2)  # 増減の境目
        ax.set_yticks(range(nrow))
        ax.set_yticklabels(row_labels, fontsize=9.5, color=st.INK_SECONDARY)
        st.percent_axis(ax, "x")
        st.style_axes(ax, grid="x", baseline=None)
        st.axis_note(ax, x_text=("CAGR（年平均成長率）" if jp else "CAGR"))
        st.series_key(
            fig,
            [(ctx.label(c, id2name.get(c, c)), st.company_color(c)) for c in companies],
            title=("企業" if jp else "companies"),
        )
        st.header(
            fig,
            ("技術別 伸び率くらべ" if jp else "Growth by technology") + ctx.title_suffix,
            sub=("同じ技術の中で各社の伸び（CAGR）を横に並べる。右にあるほど伸びている"
                 if jp else "one row per technology; dots are companies"),
        )
        st.footer(fig, (
            "縦線=増減の境目(0%) ・ 灰線=その技術での各社の散らばり ・ "
            "件数と強み(RTA)は上のヒートマップとCSV portfolio.csv"
            if jp else "vertical line = 0%; grey line = spread across companies"
        ))
        p2 = ctx.fig_dir / "portfolio_growth_dots.png"
        st.save(fig, p2)
        paths.append(p2)

    return paths
