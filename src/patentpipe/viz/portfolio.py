"""chart: 技術ポートフォリオ（技術強みマップ）。

1. 強み俯瞰ヒートマップ: 行=会社, 列=技術(分野), 色=RTA(1.0中心の発散カラーマップ)。
   RTA>1 が「強み」色。各マスにRTA数値。
2. 伸び率×規模バブル: X=count, Y=cagr, サイズ=count, 色=RTA, ラベル=技術名。
   右上×高RTA が「次の柱」。会社ごとの small multiples。0除算・少数データはガード。
"""
from __future__ import annotations

from pathlib import Path

import matplotlib.pyplot as plt
import matplotlib.colors as mcolors
import polars as pl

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
    companies = sorted(base.get_column("company_id").unique().to_list())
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
    fig, ax = plt.subplots(figsize=(max(6, len(tech_codes) * 1.3), max(3, len(companies) * 0.8)))
    if flat and min(flat) < 1.0 < max(flat):
        norm = mcolors.TwoSlopeNorm(vmin=min(flat), vcenter=1.0, vmax=max(flat))
    else:
        norm = None  # 発散不可（全て片側）なら通常スケール
    im = ax.imshow(mat, aspect="auto", cmap="coolwarm", norm=norm)
    ax.set_xticks(range(len(tech_codes)))
    ax.set_xticklabels(tech_labels, rotation=30, ha="right", fontsize=8)
    ax.set_yticks(range(len(companies)))
    ax.set_yticklabels([ctx.label(c, id2name.get(c, c)) for c in companies])
    for i in range(len(companies)):
        for j in range(len(tech_codes)):
            val = mat[i][j]
            if val == val:
                ax.text(j, i, f"{val:.2f}", ha="center", va="center", fontsize=7)
    ax.set_title(("技術強みマップ（RTA, >1=強み）" if jp else "Tech strength map (RTA, >1 = strength)") + ctx.title_suffix)
    fig.colorbar(im, ax=ax, label="RTA")
    fig.tight_layout()
    p1 = ctx.fig_dir / "portfolio_rta_heatmap.png"
    fig.savefig(p1, dpi=120)
    plt.close(fig)
    paths.append(p1)

    # ---- (2) 伸び率×規模 バブル（会社ごと small multiples）----
    bub = base.filter(pl.col("cagr").is_not_null() & pl.col("rta").is_not_null())
    if bub.height > 0:
        ncol = min(3, len(companies)) or 1
        nrow = (len(companies) + ncol - 1) // ncol
        fig, axes = plt.subplots(nrow, ncol, figsize=(5 * ncol, 3.6 * nrow), squeeze=False)
        rta_vals = bub.get_column("rta").to_list()
        bnorm = (
            mcolors.TwoSlopeNorm(vmin=min(rta_vals), vcenter=1.0, vmax=max(rta_vals))
            if (min(rta_vals) < 1.0 < max(rta_vals))
            else None
        )
        for idx, cid in enumerate(companies):
            ax = axes[idx // ncol][idx % ncol]
            cdf = bub.filter(pl.col("company_id") == cid)
            if cdf.height == 0:
                ax.set_title(ctx.label(cid, id2name.get(cid, cid)), fontsize=9)
                continue
            x = cdf.get_column("count").to_list()
            y = cdf.get_column("cagr").to_list()
            r = cdf.get_column("rta").to_list()
            sizes = [max(30, c * 3) for c in x]
            sc = ax.scatter(x, y, s=sizes, c=r, cmap="coolwarm", norm=bnorm, alpha=0.8, edgecolors="k", linewidths=0.5)
            for xi, yi, name in zip(x, y, (cdf.get_column("tech_name").to_list() if jp else cdf.get_column("tech_code").to_list())):
                ax.annotate(name, (xi, yi), fontsize=6, xytext=(3, 3), textcoords="offset points")
            ax.axhline(0, color="gray", lw=0.6, ls="--")
            ax.set_title(ctx.label(cid, id2name.get(cid, cid)), fontsize=9)
            ax.set_xlabel("件数" if jp else "count", fontsize=8)
            ax.set_ylabel("CAGR", fontsize=8)
        for idx in range(len(companies), nrow * ncol):
            fig.delaxes(axes[idx // ncol][idx % ncol])
        fig.suptitle(("伸び率×規模バブル（色=RTA, 右上×濃赤=次の柱）" if jp else "Growth x size bubble (color=RTA)") + ctx.title_suffix)
        fig.tight_layout(rect=(0, 0, 1, 0.96))
        p2 = ctx.fig_dir / "portfolio_growth_bubble.png"
        fig.savefig(p2, dpi=120)
        plt.close(fig)
        paths.append(p2)

    return paths
