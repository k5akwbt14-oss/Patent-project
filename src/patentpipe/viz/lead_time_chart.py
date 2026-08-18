"""chart: リードタイム（企業別 中央値 出願→公開 月数の推移）。短い＝本気度が高い。"""
from __future__ import annotations

from pathlib import Path

import polars as pl
from matplotlib.ticker import MaxNLocator

from . import style as st
from .registry import VizContext, register_chart
from .timeseries_chart import _year_ticks


@register_chart("lead_time")
def lead_time(ctx: VizContext) -> list[Path]:
    lt = ctx.results.get("lead_time")
    if lt is None or lt.height == 0:
        return []
    jp = ctx.jp_ok
    fig, ax = st.page(height=5.5)
    cids = sorted(lt.get_column("company_id").unique().to_list(), key=st.company_slot)
    ends: list[tuple[float, str, str]] = []
    all_years: list[int] = []
    for cid in cids:
        cdf = lt.filter(pl.col("company_id") == cid).sort("application_year")
        cname = cdf.get_column("company_name")[0]
        years = cdf.get_column("application_year").to_list()
        vals = cdf.get_column("lead_time_months_median").to_list()
        color = st.company_color(cid)
        ax.plot(years, vals, color=color, linewidth=1.8, solid_capstyle="round")
        if years:
            st.line_end(ax, years[-1], vals[-1], color, st.company_marker(cid))
            ends.append((vals[-1], ctx.label(cid, cname), color))
            all_years += years
    years_sorted = sorted(set(all_years))
    ax.set_xlim(years_sorted[0], years_sorted[-1])
    ax.set_xticks(_year_ticks(years_sorted, ax))
    ax.yaxis.set_major_locator(MaxNLocator(nbins=5, steps=[1, 2, 5, 10]))
    st.style_axes(ax, grid="y")
    st.axis_note(ax, y_text=("月数（中央値）" if jp else "months (median)"),
                 x_text=("出願年" if jp else "Application year"))
    st.rail_labels(ax, ends)
    st.header(
        fig,
        ("出願→公開 リードタイム中央値の推移" if jp
         else "Median application-to-publication lead time (months)") + ctx.title_suffix,
        sub=("線が下にあるほど公開が早い＝早期権利化に本気" if jp else ""),
    )
    st.footer(fig, (
        f"対象 {len(cids)}社 ・ 出願年 {years_sorted[0]}–{years_sorted[-1]} ・ 数値はCSV lead_time.csv"
        if jp else f"{len(cids)} companies, {years_sorted[0]}-{years_sorted[-1]}"
    ))
    p = ctx.fig_dir / "lead_time_median.png"
    st.save(fig, p)
    return [p]
