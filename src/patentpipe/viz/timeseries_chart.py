"""chart: 出願件数の時系列（全社を1枚に重ねた折れ線。出願年/公開年の2枚）。"""
from __future__ import annotations

from pathlib import Path

import polars as pl
from matplotlib.ticker import MaxNLocator

from . import style as st
from .registry import VizContext, register_chart


# 指数化の起点年に必要な最低件数。1〜2件を分母にすると指数が数万%まで飛ぶ。
MIN_BASE = 20


def _year_ticks(years: list[int], ax=None) -> list[int]:
    """年目盛りの間引き。実体は style.year_ticks（軸幅から刻みを決める全図共通規則）。

    旧実装は step=2 固定で、53年分の実データでは4桁ラベルが密着して黒帯になった。
    """
    return st.year_ticks(years, ax)


@register_chart("timeseries")
def timeseries(ctx: VizContext) -> list[Path]:
    ts = ctx.results.get("applications_timeseries")
    if ts is None or ts.height == 0:
        return []
    jp = ctx.jp_ok
    spec = {
        "application": {
            "title": "出願年別 出願件数（全社比較）" if jp else "Applications by application year",
            "sub": "各社が毎年どれだけ出願しているか" if jp else "",
            "x": "出願年" if jp else "Application year",
        },
        "publication": {
            "title": "公開年別 件数（全社比較）" if jp else "Publications by publication year",
            "sub": "公開年で数え直した件数（直近年は未公開分が残るため少なく出る）" if jp else "",
            "x": "公開年" if jp else "Publication year",
        },
    }
    paths = []
    for basis in ("application", "publication"):
        sub = ts.filter(pl.col("basis") == basis)
        if sub.height == 0:
            continue
        fig, ax = st.page(height=5.5)
        # 系列は「色＋終点マーカー形状」の二重エンコード。色は企業に固定（順位で変えない）。
        cids = sorted(sub.get_column("company_id").unique().to_list(), key=st.company_slot)
        ends: list[tuple[float, str, str]] = []
        all_years: list[int] = []
        for cid in cids:
            cdf = sub.filter(pl.col("company_id") == cid).sort("year")
            cname = cdf.get_column("company_name")[0]
            years = cdf.get_column("year").to_list()
            counts = cdf.get_column("count").to_list()
            color = st.company_color(cid)
            # マーカーは全点に打たない（Excelの「マーカー付き折れ線」を避ける）
            ax.plot(years, counts, color=color, linewidth=1.8, solid_capstyle="round")
            if years:
                st.line_end(ax, years[-1], counts[-1], color, st.company_marker(cid))
                ends.append((counts[-1], ctx.label(cid, cname), color))
                all_years += years
        years_sorted = sorted(set(all_years))
        ax.set_xlim(years_sorted[0], years_sorted[-1])
        ax.set_xticks(_year_ticks(years_sorted, ax))
        ax.yaxis.set_major_locator(MaxNLocator(nbins=6, integer=True, steps=[1, 2, 5, 10]))
        ax.set_ylim(bottom=0)  # 件数はゼロ基線から（途中から始めると差を誇張する）
        st.style_axes(ax, grid="y")
        st.axis_note(ax, y_text=("件数" if jp else "count"), x_text=spec[basis]["x"])
        # 凡例箱は置かず、右レールへ直接ラベル（重なりは引き出し線で解消）
        st.rail_labels(ax, ends)
        st.header(fig, spec[basis]["title"] + ctx.title_suffix, sub=spec[basis]["sub"])
        st.footer(fig, (
            f"対象 {len(cids)}社 ・ {years_sorted[0]}–{years_sorted[-1]}年 ・ 数値はCSV applications_timeseries.csv"
            if jp else f"{len(cids)} companies, {years_sorted[0]}-{years_sorted[-1]}"
        ))
        p = ctx.fig_dir / f"timeseries_{basis}.png"
        st.save(fig, p)
        paths.append(p)
    return paths


@register_chart("timeseries_index")
def timeseries_index(ctx: VizContext) -> list[Path]:
    """出願件数を「起点年=100」に指数化した1枚。

    絶対件数の折れ線は、規模が10倍違う会社を並べると**大きい会社の形しか見えない**。
    誰が伸びたか/縮んだかを比べたいときは水準を揃える必要がある。

    ## 起点年の決め方（2026-08-17 変更）
    以前は「対象期間の最初の年」で固定していた。**これが全期間だと壊れる。**
    実測: 1973年に出願があるのは5社中1社（東レ・1件）だけで、
    他4社は0除算で描かれず、残った1社が38,000%まで伸びる図になった。

    いまは **全社が `MIN_BASE` 件以上を出している最初の年**を起点にする。
    そんな年が無ければ「条件を満たす社数が最大の年」に落とし、
    描けなかった社数をフッターに書く（黙って落とさない）。
    起点より前は描かない（一部の社しか居ない区間を見せても比較にならない）。
    """
    ts = ctx.results.get("applications_timeseries")
    if ts is None or ts.height == 0:
        return []
    sub = ts.filter(pl.col("basis") == "application")
    if sub.height == 0:
        return []

    years_sorted = sorted(sub.get_column("year").unique().to_list())
    jp = ctx.jp_ok
    cids = sorted(sub.get_column("company_id").unique().to_list(), key=st.company_slot)

    # 会社 → {年: 件数}
    per: dict[str, dict[int, int]] = {}
    for cid in cids:
        cdf = sub.filter(pl.col("company_id") == cid)
        per[cid] = dict(zip(cdf.get_column("year").to_list(),
                            cdf.get_column("count").to_list()))

    def first_year_all_at(floor: int) -> int | None:
        """全社が `floor` 件以上を出した最初の年。無ければ None。"""
        return next((y for y in years_sorted
                     if all(per[c].get(y, 0) >= floor for c in cids)), None)

    # 実データでは20件を要求できるが、合成サンプルや小さな分野では誰も満たさない。
    # **要求を段階的に緩める**（20 → 5 → 1）。緩めた事実はフッターに出す
    floor = next((f for f in (MIN_BASE, 5, 1) if first_year_all_at(f) is not None), 0)
    if floor:
        base_year = first_year_all_at(floor)
    else:
        floor = 1
        base_year = max(years_sorted,
                        key=lambda y: (sum(per[c].get(y, 0) >= 1 for c in cids), -y))
    if sum(per[c].get(base_year, 0) >= floor for c in cids) == 0:
        return []
    span = [y for y in years_sorted if y >= base_year]

    fig, ax = st.page(height=5.5)
    ends: list[tuple[float, str, str]] = []
    drawn = 0
    for cid in cids:
        base = per[cid].get(base_year, 0)
        if base < floor:
            continue  # 起点年の母数が小さい社は指数が暴れるので描かない
        cdf = sub.filter((pl.col("company_id") == cid)
                         & (pl.col("year") >= base_year)).sort("year")
        years = cdf.get_column("year").to_list()
        idx = [c / base * 100 for c in cdf.get_column("count").to_list()]
        color = st.company_color(cid)
        ax.plot(years, idx, color=color, linewidth=1.8, solid_capstyle="round")
        st.line_end(ax, years[-1], idx[-1], color, st.company_marker(cid))
        ends.append((idx[-1], ctx.label(cid, cdf.get_column("company_name")[0]), color))
        drawn += 1
    if not drawn:
        return []

    ax.axhline(100, color=st.BASELINE, linewidth=0.9, zorder=1)  # 起点＝100の基準線
    ax.set_xlim(span[0], span[-1])
    ax.set_xticks(_year_ticks(span, ax))
    ax.set_ylim(bottom=0)
    st.style_axes(ax, grid="y")
    st.axis_note(ax, y_text=(f"{base_year}年=100" if jp else f"{base_year}=100"),
                 x_text=("出願年" if jp else "Application year"))
    st.rail_labels(ax, ends)
    st.header(
        fig,
        (f"出願件数の推移（{base_year}年=100）" if jp else f"Applications indexed ({base_year}=100)")
        + ctx.title_suffix,
        sub=("規模の違いを揃えて「伸び方」だけを比べる。100の線より上なら起点年より多い"
             if jp else "levels normalised to compare growth, not size"),
    )
    skipped = len(cids) - drawn
    note = (f"（起点年に{floor}件未満の{skipped}社は除外）" if skipped else "")
    st.footer(fig, (
        f"対象 {drawn}社{note} ・ {span[0]}–{span[-1]}年 ・ "
        f"起点は全社が{floor}件以上出した最初の年 ・ 件数そのものは別図/CSV applications_timeseries.csv"
        if jp else f"{drawn} companies, indexed to {base_year}"
    ))
    p = ctx.fig_dir / "timeseries_index.png"
    st.save(fig, p)
    return [p]
