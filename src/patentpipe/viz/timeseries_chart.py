"""chart: 出願件数の時系列（全社を1枚に重ねた折れ線。出願年/公開年の2枚）。"""
from __future__ import annotations

from pathlib import Path

import matplotlib.pyplot as plt
import polars as pl

from .registry import VizContext, register_chart


@register_chart("timeseries")
def timeseries(ctx: VizContext) -> list[Path]:
    ts = ctx.results.get("applications_timeseries")
    if ts is None or ts.height == 0:
        return []
    jp = ctx.jp_ok
    titles = {
        "application": "出願年別 出願件数（全社比較）" if jp else "Applications by application year",
        "publication": "公開年別 件数（全社比較）" if jp else "Publications by publication year",
    }
    paths = []
    for basis in ("application", "publication"):
        sub = ts.filter(pl.col("basis") == basis)
        if sub.height == 0:
            continue
        fig, ax = plt.subplots(figsize=(9, 5))
        for cid in sorted(sub.get_column("company_id").unique().to_list()):
            cdf = sub.filter(pl.col("company_id") == cid).sort("year")
            cname = cdf.get_column("company_name")[0]
            ax.plot(
                cdf.get_column("year").to_list(),
                cdf.get_column("count").to_list(),
                marker="o",
                label=ctx.label(cid, cname),
            )
        ax.set_title(titles[basis] + ctx.title_suffix)
        ax.set_xlabel("年" if jp else "Year")
        ax.set_ylabel("件数" if jp else "Count")
        ax.legend(fontsize=8)
        ax.grid(True, alpha=0.3)
        fig.tight_layout()
        p = ctx.fig_dir / f"timeseries_{basis}.png"
        fig.savefig(p, dpi=120)
        plt.close(fig)
        paths.append(p)
    return paths
