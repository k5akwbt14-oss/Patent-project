"""chart: リードタイム（企業別 中央値 出願→公開 月数の推移）。短い＝本気度が高い。"""
from __future__ import annotations

from pathlib import Path

import matplotlib.pyplot as plt
import polars as pl

from .registry import VizContext, register_chart


@register_chart("lead_time")
def lead_time(ctx: VizContext) -> list[Path]:
    lt = ctx.results.get("lead_time")
    if lt is None or lt.height == 0:
        return []
    jp = ctx.jp_ok
    fig, ax = plt.subplots(figsize=(9, 5))
    for cid in sorted(lt.get_column("company_id").unique().to_list()):
        cdf = lt.filter(pl.col("company_id") == cid).sort("application_year")
        cname = cdf.get_column("company_name")[0]
        ax.plot(
            cdf.get_column("application_year").to_list(),
            cdf.get_column("lead_time_months_median").to_list(),
            marker="o",
            label=ctx.label(cid, cname),
        )
    ax.set_title(
        (
            "出願→公開 リードタイム中央値の推移（短い＝本気度）"
            if jp
            else "Median application-to-publication lead time (months)"
        )
        + ctx.title_suffix
    )
    ax.set_xlabel("出願年" if jp else "Application year")
    ax.set_ylabel("月数" if jp else "Months")
    ax.legend(fontsize=8)
    ax.grid(True, alpha=0.3)
    fig.tight_layout()
    p = ctx.fig_dir / "lead_time_median.png"
    fig.savefig(p, dpi=120)
    plt.close(fig)
    return [p]
