"""指標③: 出願→公開 リードタイム。

各特許の 出願→公開 リードタイム(月数) = publication_date - application_date。
企業×出願年ごとに 中央値/平均/件数/最小/最大 を集計する。

オーナー解釈: リードタイムが短いほど、その事業への本気度が高い
（早期審査請求・早期公開など、量産化を急ぐ姿勢の代理指標）。

出力CSV列:
  company_id, company_name, application_year, n_records,
  lead_time_months_median, lead_time_months_mean,
  lead_time_months_min, lead_time_months_max
"""
from __future__ import annotations

import polars as pl

from .registry import AnalysisContext, register

_OUT_SCHEMA = {
    "company_id": pl.Utf8,
    "company_name": pl.Utf8,
    "application_year": pl.Int64,
    "n_records": pl.Int64,
    "lead_time_months_median": pl.Float64,
    "lead_time_months_mean": pl.Float64,
    "lead_time_months_min": pl.Float64,
    "lead_time_months_max": pl.Float64,
}


@register("lead_time")
def lead_time(ctx: AnalysisContext) -> dict[str, pl.DataFrame]:
    frame = ctx.company_frame

    # 出願日・公開日が揃う行のみ対象。月数 = 日数差 / 30.44（平均月長）。
    lt = (
        frame.with_columns(
            pl.col("application_date").str.strptime(pl.Date, "%Y-%m-%d", strict=False).alias("_ad"),
            pl.col("publication_date").str.strptime(pl.Date, "%Y-%m-%d", strict=False).alias("_pd"),
        )
        .filter(pl.col("_ad").is_not_null() & pl.col("_pd").is_not_null())
        .with_columns(
            ((pl.col("_pd") - pl.col("_ad")).dt.total_days() / 30.44).alias("lead_time_months")
        )
        # 公開前(負値)や異常値は除外（データ不整合の混入を防ぐ）
        .filter((pl.col("lead_time_months") >= 0) & (pl.col("lead_time_months") <= 120))
    )

    if lt.height == 0:
        return {"lead_time": pl.DataFrame(schema=_OUT_SCHEMA)}

    out = (
        lt.filter(pl.col("application_year").is_not_null())
        .group_by(["company_id", "company_name", "application_year"])
        .agg(
            pl.len().alias("n_records"),
            pl.col("lead_time_months").median().alias("lead_time_months_median"),
            pl.col("lead_time_months").mean().alias("lead_time_months_mean"),
            pl.col("lead_time_months").min().alias("lead_time_months_min"),
            pl.col("lead_time_months").max().alias("lead_time_months_max"),
        )
        .with_columns(
            [
                pl.col(c).round(2)
                for c in (
                    "lead_time_months_median",
                    "lead_time_months_mean",
                    "lead_time_months_min",
                    "lead_time_months_max",
                )
            ]
        )
        .sort(["company_id", "application_year"])
    )
    return {"lead_time": out.select(list(_OUT_SCHEMA.keys()))}
