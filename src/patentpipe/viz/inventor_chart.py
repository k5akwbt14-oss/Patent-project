"""chart: 個人依存度（キーパーソン・リスク）の可視化 3種。

プライバシー厳守: 個人名は一切出さない（集約シェア・匿名ランクのみ）。

1. 企業別・上位発明者シェアの100%積み上げ棒（本命）
     内訳=[1位, 2〜3位, 4〜5位, その他]。1人依存が高い会社ほど最下段(1位)が厚い。
     順序付きカテゴリなので単一色相のオーディナル（濃→淡）＋その他=グレー。
     -> inventor_dependence_stacked.png
2. CR3ランキング（横棒）: 各社の上位3発明者合計シェアを高い順に。役員報告向け。
     -> inventor_cr3_ranking.png
3. 発明者集中カーブ（1社）: 匿名ランク順の累積割合(%)を1軸で。80%到達点を直接ラベル。
     ※旧・パレート図は第2軸(件数×累積%)だったが、2軸は見かけの相関を生むため廃止。
       各人のシェア(%)と累積(%)は同じ単位なので1軸に同居できる。
     -> inventor_pareto_<company_id>.png
"""
from __future__ import annotations

from pathlib import Path

import polars as pl

from . import style as st
from .registry import VizContext, register_chart

_SEG_COLS = ["rank1_share", "rank2_3_share", "rank4_5_share", "others_share"]
# 順序付きカテゴリ（上位→下位）。最後の「その他」だけ中立グレーで背景に退かせる。
_SEG_COLORS = st.ORDINAL_BLUE + [st.MUTED_FILL]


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

    fig, ax = st.page(height=5.4)
    bottom = [0.0] * len(companies)
    x = list(range(len(companies)))
    gap = 0.004  # セグメント間のサーフェス隙間（境界線は引かない）
    # 棒の太さはスロットの半分以下に抑える（Excel既定の極太バーが事務資料感の元）
    width = 0.44
    for col, lab, color in zip(_SEG_COLS, seg_labels, _SEG_COLORS):
        vals = [v if v is not None else 0.0 for v in ov.get_column(col).to_list()]
        drawn = [max(0.0, v - gap) for v in vals]
        ax.bar(x, drawn, bottom=bottom, color=color, width=width, linewidth=0)
        bottom = [b + v for b, v in zip(bottom, vals)]
    # 数値は全セグメントには置かない。話の主役＝「1位」の厚みだけ内側に直接ラベル。
    r1 = [v if v is not None else 0.0 for v in ov.get_column("rank1_share").to_list()]
    for i, v in enumerate(r1):
        if v >= 0.05:
            ax.text(i, v / 2, f"{v * 100:.0f}%", ha="center", va="center",
                    fontsize=10, fontweight="bold", color=st.INK_ON_FILL)
    # 上位3人合計（CR3）を棒の上に置く：これが結論の数値
    cr3 = [v if v is not None else 0.0 for v in ov.get_column("cr3").to_list()]
    for i, v in enumerate(cr3):
        ax.annotate(f"上位3人 {v * 100:.0f}%" if jp else f"CR3 {v * 100:.0f}%",
                    (i, v), xytext=(0, 7), textcoords="offset points",
                    ha="center", va="bottom", fontsize=9, color=st.INK_SECONDARY)
    ax.set_xlim(-0.62, len(companies) - 0.38)
    ax.set_xticks(x)
    ax.set_xticklabels(labels, fontsize=9.5, color=st.INK_SECONDARY)
    ax.set_ylim(0, 1)
    ax.set_yticks([0, 0.25, 0.5, 0.75, 1.0])
    st.percent_axis(ax, "y")
    st.style_axes(ax, grid="y")
    st.axis_note(ax, y_text=("発明者シェア（社内の出願に占める割合）" if jp else "inventor share"))
    st.series_key(fig, list(zip(seg_labels, _SEG_COLORS)),
                  title=("発明者ランク" if jp else "inventor rank"))
    st.header(
        fig,
        ("企業別 上位発明者への依存度" if jp else "Top-inventor dependence by company")
        + ctx.title_suffix,
        sub=("最下段（1位）が厚いほど「1人依存」が強い" if jp else ""),
    )
    st.footer(fig, (
        f"対象 {len(companies)}社 ・ 個人名は非表示（匿名ランクのみ） ・ 数値はCSV inventor_concentration.csv"
        if jp else f"{len(companies)} companies, anonymised ranks"
    ))
    p = ctx.fig_dir / "inventor_dependence_stacked.png"
    st.save(fig, p)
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

    cids = ov.get_column("company_id").to_list()
    labels = [ctx.label(c, n) for c, n in zip(cids, ov.get_column("company_name").to_list())]
    vals = [v if v is not None else 0.0 for v in ov.get_column("cr3").to_list()]

    n = len(labels)
    fig, ax = st.page(height=st.PAD_T + n * 0.46 + 0.82, rail=False)
    y = list(range(n))
    # 単一指標のランキング＝1系列。棒ごとに色を変えない（色は値の二重符号化になる）。
    ax.barh(y, vals, color=st.CATEGORICAL[0], height=0.34, linewidth=0)
    top = max(vals) if vals else 1.0
    for i, v in enumerate(vals):
        ax.text(v + top * 0.018, i, f"{v * 100:.0f}%", va="center", fontsize=10,
                color=st.INK_SECONDARY)
    ax.set_yticks(y)
    ax.set_yticklabels(labels, fontsize=9.5, color=st.INK_SECONDARY)
    ax.set_ylim(-0.7, n - 0.3)
    ax.set_xlim(0, min(1.0, top * 1.22))
    ax.set_xticks([t / 100 for t in range(0, 101, 10) if t / 100 <= min(1.0, top * 1.22)])
    st.percent_axis(ax, "x")
    st.style_axes(ax, grid="x", baseline="left")
    st.axis_note(ax, x_text=("上位3発明者の合計シェア（CR3）" if jp else "top-3 inventor share (CR3)"))
    st.header(
        fig,
        ("キーパーソン集中度 CR3 ランキング" if jp else "Key-person concentration CR3 ranking")
        + ctx.title_suffix,
        sub=("上位3人だけで社内出願の何割を占めるか。高いほど属人リスクが大きい" if jp else ""),
    )
    st.footer(fig, (
        f"対象 {n}社 ・ 個人名は非表示（匿名ランクのみ） ・ 数値はCSV inventor_concentration.csv"
        if jp else f"{n} companies, anonymised ranks"
    ))
    p = ctx.fig_dir / "inventor_cr3_ranking.png"
    st.save(fig, p)
    return [p]


@register_chart("inventor_pareto")
def inventor_pareto(ctx: VizContext) -> list[Path]:
    dist = ctx.results.get("inventor_distribution")
    ic = ctx.results.get("inventor_concentration")
    if dist is None or dist.height == 0:
        return []
    jp = ctx.jp_ok

    # 対象社: settings 指定 > cr3最大の社（自動）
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
    cum = [c * 100 for c in d.get_column("cumulative_share").to_list()]
    total = sum(counts) or 1
    shares = [c / total * 100 for c in counts]

    # 1軸（%）: 棒＝各発明者の単独シェア / 線＝累積シェア。第2軸は使わない。
    fig, ax = st.page(height=5.4)
    ax.bar(ranks, shares, color="#9ec5f4", width=0.62, linewidth=0, zorder=2)
    ax.plot(ranks, cum, color=st.CATEGORICAL[0], lw=2.0, zorder=3, solid_capstyle="round")

    ax.set_ylim(0, 104)
    ax.set_xlim(0, max(ranks) + 1)
    ax.set_yticks([0, 20, 40, 60, 80, 100])
    st.style_axes(ax, grid="y")

    # 80%到達点だけを直接ラベル（全点に数値は置かない）
    idx80 = next((i for i, v in enumerate(cum) if v >= 80), None)
    if idx80 is not None:
        st.line_end(ax, ranks[idx80], cum[idx80], st.CATEGORICAL[0], "o", size=8)
        ax.annotate(
            (f"上位{ranks[idx80]}人で80%" if jp else f"top {ranks[idx80]} = 80%"),
            (ranks[idx80], cum[idx80]), xytext=(10, -16), textcoords="offset points",
            fontsize=9.5, color=st.INK_SECONDARY,
        )
    # 2系列とも凡例箱ではなく直接ラベル（レール／立ち上がりの脇）
    st.rail_labels(ax, [(cum[-1], ("累積シェア" if jp else "cumulative"), st.CATEGORICAL[0])])
    ax.annotate(("各発明者のシェア" if jp else "share per inventor"),
                (ranks[0], shares[0]), xytext=(12, 6), textcoords="offset points",
                fontsize=9.5, color=st.INK_SECONDARY,
                arrowprops=dict(arrowstyle="-", color=st.BASELINE, lw=0.7, shrinkA=0, shrinkB=3))
    st.axis_note(ax, y_text=("シェア（%）" if jp else "share (%)"),
                 x_text=("発明者ランク（匿名 #1…）" if jp else "inventor rank (anonymous #1..)"))
    label = ctx.label(target, cname)
    st.header(
        fig,
        (f"発明者の集中カーブ: {label}" if jp else f"Inventor concentration curve: {label}")
        + ctx.title_suffix,
        sub=("カーブの立ち上がりが急なほど少人数に依存している" if jp else ""),
    )
    st.footer(fig, (
        f"発明者 {len(ranks)}人 ・ 個人名は非表示（匿名ランクのみ） ・ 数値はCSV inventor_distribution.csv"
        if jp else f"{len(ranks)} inventors, anonymised"
    ))
    p = ctx.fig_dir / f"inventor_pareto_{target}.png"
    st.save(fig, p)
    return [p]
