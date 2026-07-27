"""chart: 出願件数の時系列（全社を1枚に重ねた折れ線。出願年/公開年の2枚）。"""
from __future__ import annotations

from pathlib import Path

import polars as pl
from matplotlib.ticker import MaxNLocator

from . import style as st
from .registry import VizContext, register_chart


def _year_ticks(years: list[int], step: int = 2) -> list[int]:
    """年目盛りは等間隔＋最終年。詰まりすぎる目盛りは Excel 感の元。"""
    ticks = [y for y in years if (y - years[0]) % step == 0]
    if years[-1] not in ticks:
        if ticks and years[-1] - ticks[-1] < step:
            ticks = ticks[:-1]
        ticks.append(years[-1])
    return ticks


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
        ax.set_xticks(_year_ticks(years_sorted))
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
