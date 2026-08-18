"""指標①: 出願件数の時系列推移。

企業別に「出願年別件数」と「公開年別件数」を集計する（各社フルカウント）。
加えて company×year の「単独出願/共同出願」内訳（件数と比率）も出力する。
示唆: 出願年＝R&D投資サイクル、公開年＝量産化/権利化への本気度の目安。
      共同比率＝オープンイノベーション/アライアンス志向の代理指標。

出力CSV:
  applications_timeseries : basis, company_id, company_name, year, count
  applications_solo_joint : basis, company_id, company_name, year,
                            kind(solo|joint), count, ratio
"""
from __future__ import annotations

import polars as pl

from .registry import AnalysisContext, register

_TS_SCHEMA = {
    "basis": pl.Utf8,
    "company_id": pl.Utf8,
    "company_name": pl.Utf8,
    "year": pl.Int64,
    "count": pl.Int64,
}
_SJ_SCHEMA = {
    "basis": pl.Utf8,
    "company_id": pl.Utf8,
    "company_name": pl.Utf8,
    "year": pl.Int64,
    "kind": pl.Utf8,
    "count": pl.Int64,
    "ratio": pl.Float64,
}

_BASES = (("application", "application_year"), ("publication", "publication_year"))


def _timeseries_duckdb(ctx: AnalysisContext) -> "pl.DataFrame | None":
    """DuckDB で タグ付きParquet を直接スキャンし、出願年/公開年別件数を集計する。

    DuckDB は Parquet をアウトオブコアで読める（全件をメモリ展開しない）ので、
    件数集計のような重い処理を 8GB 制約下でも回せる。返り値は Polars DataFrame。
    Parquet が無ければ None（呼び出し側が Polars 経路にフォールバック）。
    """
    path = ctx.tagged_parquet
    if not path:
        return None
    import duckdb

    # read_parquet に絶対パスを渡す。application/publication の2基準を UNION ALL。
    p = str(path).replace("\\", "/")
    sql = f"""
        SELECT 'application' AS basis, company_id, company_name,
               application_year AS year, COUNT(*) AS count
        FROM read_parquet('{p}')
        WHERE application_year IS NOT NULL
        GROUP BY company_id, company_name, application_year
        UNION ALL
        SELECT 'publication' AS basis, company_id, company_name,
               publication_year AS year, COUNT(*) AS count
        FROM read_parquet('{p}')
        WHERE publication_year IS NOT NULL
        GROUP BY company_id, company_name, publication_year
    """
    con = duckdb.connect()
    try:
        res = con.execute(sql)
        cols = [d[0] for d in res.description]
        rows = res.fetchall()
    finally:
        con.close()
    if not rows:
        return None
    # fetchall(タプル列) から Polars へ（pyarrow/pandas 非依存）。dtypeを Polars経路と揃える。
    df = pl.DataFrame(rows, schema=cols, orient="row")
    return df.select(
        pl.col("basis").cast(pl.Utf8),
        pl.col("company_id").cast(pl.Utf8),
        pl.col("company_name").cast(pl.Utf8),
        pl.col("year").cast(pl.Int64),
        pl.col("count").cast(pl.Int64),
    )


@register("applications_timeseries")
def applications_timeseries(ctx: AnalysisContext) -> dict[str, pl.DataFrame]:
    frame = ctx.company_frame

    # --- 件数の時系列 ---
    # 重い件数集計は DuckDB で タグ付きParquet を直接 SQL 集計（8GB制約向けアウトオブコア）。
    # Parquet が無い/空のときは Polars(company_frame) にフォールバック。
    ts = _timeseries_duckdb(ctx)
    if ts is None:
        ts_parts: list[pl.DataFrame] = []
        for basis, year_col in _BASES:
            ts_parts.append(
                frame.filter(pl.col(year_col).is_not_null())
                .group_by(["company_id", "company_name", year_col])
                .agg(pl.len().alias("count"))
                .rename({year_col: "year"})
                .with_columns(pl.lit(basis).alias("basis"))
                .select(list(_TS_SCHEMA.keys()))
            )
        ts = (
            pl.concat(ts_parts, how="vertical_relaxed")
            if ts_parts
            else pl.DataFrame(schema=_TS_SCHEMA)
        )
    ts = ts.sort(["basis", "company_id", "year"])

    # --- 単独/共同 内訳 ---
    sj_parts: list[pl.DataFrame] = []
    for basis, year_col in _BASES:
        g = (
            frame.filter(pl.col(year_col).is_not_null())
            .with_columns(
                pl.when(pl.col("is_joint")).then(pl.lit("joint")).otherwise(pl.lit("solo")).alias("kind")
            )
            .group_by(["company_id", "company_name", year_col, "kind"])
            .agg(pl.len().alias("count"))
            .rename({year_col: "year"})
        )
        totals = g.group_by(["company_id", "year"]).agg(pl.col("count").sum().alias("_t"))
        g = (
            g.join(totals, on=["company_id", "year"], how="left")
            .with_columns((pl.col("count") / pl.col("_t")).alias("ratio"))
            .drop("_t")
            .with_columns(pl.lit(basis).alias("basis"))
            .select(list(_SJ_SCHEMA.keys()))
        )
        sj_parts.append(g)
    sj = (
        pl.concat(sj_parts, how="vertical_relaxed")
        if sj_parts
        else pl.DataFrame(schema=_SJ_SCHEMA)
    ).sort(["basis", "company_id", "year", "kind"])

    return {"applications_timeseries": ts, "applications_solo_joint": sj}
