"""G5: 全国出願総数に占めるシェア推移（上段=実数 / 下段=シェア% の2段組み）。

日本全体の特許出願は2000年代前半をピークに減り続けている。個社の実数だけを見せると
「この会社が研究開発を絞った」に読めるが、実際は分母ごと縮んでいるだけのことがある。
主役は下段のシェア（分母は `article/national.py` の全国出願総数）で、上段の実数は
「シェアの動きが分子のせいか分母のせいか」を確かめるために添える。だから2段で1枚、
x軸（年）は上下で完全に共有する。
"""
from __future__ import annotations

import polars as pl
from matplotlib.ticker import MaxNLocator

from ...viz import style as st
from .. import national as nat
from ..context import ArticleContext
from ..registry import FigureResult, register_figure

# 分子（個社の件数）を信用できる最初の年。
# 出願人の識別番号→社名の解決が効くのはこの年からで、それ以前は分子が桁で欠ける
# （実測: 日東電工は 1990年11件 → 1991年480件。旧社名で拾い直しても1974-83年に17件だけ）。
# 企業固有ではなくコーパス側の性質なので、他社の記事でも同じ下限を使う。
NUMERATOR_TRUSTED_FROM = 1991


@register_figure("G5", "全国出願総数に占めるシェア推移", priority=3)
def g5(ctx: ArticleContext) -> FigureResult | None:
    # 分母が無ければこの図は成立しない。例外にせず None（呼び出し側がスキップを通知する）
    if ctx.national is None:
        return None

    # 分子: 年ごとの出願件数。frame は 1行=(出願×系列) なので素の行数だと
    # 共同出願の系列で二重計上になる。必ず出願番号の異なり数で数える
    comp = (
        ctx.frame.filter(pl.col("application_year").is_not_null())
        .group_by("application_year")
        .agg(pl.col("application_number").n_unique().alias("company_apps"))
        .sort("application_year")
    )
    n_null_year = (ctx.frame.filter(pl.col("application_year").is_null())
                   .get_column("application_number").n_unique())

    y0 = max(NUMERATOR_TRUSTED_FROM, ctx.years[0])
    y1 = ctx.years[-1]
    if y0 > y1:
        return None  # 信用できる区間に1年も掛からない（描ける数字が無い）

    # 下限より前に「見えている」件数。描かないが、黙って捨てず warnings に出す
    pre = comp.filter(pl.col("application_year") < y0)
    pre_n = int(pre.get_column("company_apps").sum()) if pre.height else 0

    # 表: 図とCSVの共通の元。範囲内の欠年は「このコーパスで拾えた出願が0件」という
    # 事実なので0で埋める（分母は全年あるため、欠け＝未収録ではない）
    table = (
        pl.DataFrame({"application_year": list(range(y0, y1 + 1))},
                     schema={"application_year": pl.Int64})
        .join(comp, on="application_year", how="left")
        .join(ctx.national.rename({"n": "national_apps"}), on="application_year", how="left")
        .with_columns(pl.col("company_apps").fill_null(0))
        .with_columns((pl.col("company_apps") / pl.col("national_apps")).alias("share"))
        .select("application_year", "company_apps", "national_apps", "share", "trusted")
    )
    n_total = int(table.get_column("company_apps").sum())
    if n_total == 0:
        return None  # 範囲内に1件も無いなら図にしない

    # 網掛けの起点は「分子の公開ラグ」と「分母の打ち切り」の早い方。
    # ctx.incomplete_from（直近2年）だけだと、分母が trusted=False になる年
    # （収録の打ち切り）が実線のまま残ることがある
    untrusted = table.filter(pl.col("trusted") == False)  # noqa: E712  (polars式のため)
    band_from = ctx.incomplete_from
    if untrusted.height:
        band_from = min(band_from, int(untrusted.get_column("application_year").min()))

    # ---- 描画 -------------------------------------------------------------
    # 系列→色は webapp と同じ規則で宣言する（検索式の系列IDは companies.yaml に無いので、
    # 宣言しないと初出順のグローバルに落ちて実行のたびに色が変わりうる）。
    # 複数系列でも図は合算1本なので、主役=先頭スロットの色で塗る
    sids = sorted(ctx.frame.get_column("company_id").unique().to_list())
    st.set_company_order(sids)
    color = st.company_color(sids[0])
    marker = st.company_marker(sids[0])

    fig, axes, _ = st.page_multiples(2, ncols=1, panel_h=2.15)
    ax_n, ax_s = axes

    years = table.get_column("application_year").to_list()
    counts = table.get_column("company_apps").to_list()
    shares = table.filter(pl.col("share").is_not_null())

    ax_n.plot(years, counts, color=color, linewidth=1.8, solid_capstyle="round")
    st.line_end(ax_n, years[-1], counts[-1], color, marker)

    sy = shares.get_column("application_year").to_list()
    sv = shares.get_column("share").to_list()
    ax_s.plot(sy, sv, color=color, linewidth=1.8, solid_capstyle="round")
    st.line_end(ax_s, sy[-1], sv[-1], color, marker)

    # x軸は上下で完全共有。目盛りの位置も同じ配列を使い、ラベルは下段だけに出す
    # （年を2回読ませない）。刻みは style.year_ticks（ベタ打ちすると4桁ラベルが黒帯になる）
    ticks = st.year_ticks(years, ax_s)
    for ax in (ax_n, ax_s):
        ax.set_xlim(y0, y1)
        ax.set_xticks(ticks)
        ax.set_ylim(bottom=0)  # 件数もシェアもゼロ基線から（途中始まりは差を誇張する）
        st.style_axes(ax, grid="y")
    ax_n.set_xticklabels([])
    # nbins は timeseries_chart.py と同じ6。5だと1,000件弱のレンジで500刻み
    # （罫線3本）まで粗くなった（実測）
    ax_n.yaxis.set_major_locator(MaxNLocator(nbins=6, integer=True, steps=[1, 2, 5, 10]))
    # steps を指定しないと 0.08% 刻みのような半端な目盛りになり、ピークの上に
    # 目盛りが無い（実際になった）。1/2/5系に丸めて 0.10% 刻みへ寄せる
    ax_s.yaxis.set_major_locator(MaxNLocator(nbins=5, steps=[1, 2, 5, 10]))
    st.percent_axis(ax_s, decimals=2)  # 0.2〜0.3%帯なので小数第2位まで（実測で桁を確認済み）

    # 未確定区間: 網掛け＋線を落とす。「未確定」の文字は上段だけ（2回書かない）
    if band_from <= y1:
        st.incomplete_band(ax_n, band_from, y1, label="未確定")
        st.incomplete_band(ax_s, band_from, y1, label="")
        for ax in (ax_n, ax_s):
            st.dim_after(ax, band_from)

    # 線は1本ずつなので凡例は置かず、各段の左上に量の名前を直接書く
    st.axis_note(ax_n, y_text="出願件数（件）")
    st.axis_note(ax_s, y_text="全国シェア（%）", x_text="出願年")

    st.header(
        fig,
        f"全国出願総数に占めるシェア推移 — {ctx.config.company}",
        sub=(f"上段=出願件数（実数）／下段=全国の特許出願に占めるシェア。"
             f"{y0}年より前は出願人の識別が効かないため描かない"),
    )
    # 「分母の性質 → 母集団 → n」を全部載せる契約なので3行ぶん確保する。
    # 2行だと `n=` が溢れて黙って消える（実際に消えた）。この図は上下2段で
    # pad_b を広く取っているので3行目を置く余地がある。
    st.footer(fig, f"{nat.share_note()} ・ "
                   f"{ctx.population_note(n_total, extra='件数=出願番号の異なり数')}",
              max_lines=3)

    paths = st.save_article(fig, ctx.fig_dir() / "g05_national_share.png")

    warnings: list[str] = []
    if pre_n:
        warnings.append(
            f"{ctx.years[0]}–{y0 - 1}年に見えている{pre_n}件は描いていない"
            f"（{y0}年より前は識別番号→社名の解決が効かず、分子が実態より桁で欠けるため）")
    if n_null_year:
        warnings.append(f"出願年が取れない{n_null_year}件は集計から除外した")
    warnings.append(
        f"{nat.UNDERCOUNT_FROM}年以降の分母は公表統計より約12%低い（公開前に取下げた出願を"
        f"含まない）。分子も同じコーパスなのでシェアでは相当程度相殺されるが、"
        f"公表値と突き合わせる場合は実数側がズレる")
    warnings.append(
        f"{band_from}年以降は未公開ぶんが未収録（網掛け）。この区間の下降は打ち切りであって"
        f"実勢ではない")

    caption = (
        f"{ctx.config.company}（{ctx.scope_label}）の特許出願件数（上段）と、"
        f"全国出願総数に占めるシェア（下段）。{y0}–{y1}年・出願日ベース。"
        f"全国の出願自体が2000年代前半以降減っているため、実数の増減はシェアで読み替える。")

    return FigureResult(paths=paths, table=table, caption=caption, warnings=warnings)
