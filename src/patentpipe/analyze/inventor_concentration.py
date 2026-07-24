"""指標: 個人依存度（キーパーソン・リスク）。

会社別（および会社×IPCセクション別）に、発明者への集中度を測る:
  - top1_share / top5_share : 上位1/5発明者の出願件数占有率
  - rank1_share / rank2_3_share / rank4_5_share / others_share : 1位/2〜3位/4〜5位/その他の
    構成比（4つで合計1.0）。100%積み上げ棒の内訳に使う。
  - cr3                     : 上位3発明者の合計シェア（役員報告向けサマリ）
  - hhi                     : 発明者集中度指数（ハーフィンダール指数 = Σ(share_i^2)）
解釈: 特定少数の発明者への依存が高い＝その発明者の離職・異動が事業リスク。

加えて、パレート図用に inventor_distribution.csv（overall のみ）を出力:
  company_id, company_name, scope, inventor_rank(匿名ランク1..N), patent_count, cumulative_share

★プライバシー配慮★
発明者名(inventor_names)は本メトリクスの内部処理に限定して使用する。
出力CSV/図には個人名を一切出さず、集約値（シェア/HHI）と**匿名ランク番号**のみにする。
社内分析(オーナー閲覧)でも同様に集約/匿名で、そのまま公開系へ流用しても安全な形。
個人ノードのネットワーク図は作らない方針。

出力(inventor_concentration.csv)列: scope, company_id, company_name, n_patents, n_inventors,
  top1_share, top5_share, cr3, rank1_share, rank2_3_share, rank4_5_share, others_share, hhi
"""
from __future__ import annotations

import polars as pl

from .registry import AnalysisContext, register

_SCHEMA = {
    "scope": pl.Utf8,
    "company_id": pl.Utf8,
    "company_name": pl.Utf8,
    "n_patents": pl.Int64,
    "n_inventors": pl.Int64,
    "top1_share": pl.Float64,
    "top5_share": pl.Float64,
    "cr3": pl.Float64,
    "rank1_share": pl.Float64,
    "rank2_3_share": pl.Float64,
    "rank4_5_share": pl.Float64,
    "others_share": pl.Float64,
    "hhi": pl.Float64,
}

_DIST_SCHEMA = {
    "company_id": pl.Utf8,
    "company_name": pl.Utf8,
    "scope": pl.Utf8,
    "inventor_rank": pl.Int64,
    "patent_count": pl.Int64,
    "cumulative_share": pl.Float64,
}


@register("inventor_concentration")
def inventor_concentration(ctx: AnalysisContext) -> dict[str, pl.DataFrame]:
    frame = ctx.company_frame
    # 発明者が1名以上いる特許のみ対象
    base = frame.filter(pl.col("inventor_names").list.len() > 0).select(
        ["company_id", "company_name", "inventor_names", "ipc_primary"]
    )
    if base.height == 0:
        return {
            "inventor_concentration": pl.DataFrame(schema=_SCHEMA),
            "inventor_distribution": pl.DataFrame(schema=_DIST_SCHEMA),
        }

    # scope="overall" と scope="ipc_section:<X>"（筆頭IPCの1桁）の2系統に行を複製
    overall = base.with_columns(pl.lit("overall").alias("scope"))
    ipc = base.filter(pl.col("ipc_primary").is_not_null()).with_columns(
        (pl.lit("ipc_section:") + pl.col("ipc_primary").str.slice(0, 1)).alias("scope")
    )
    both = pl.concat([overall, ipc], how="vertical_relaxed")

    # 特許件数（1行=1特許×company なので行数がそのまま件数）
    npat = both.group_by(["company_id", "company_name", "scope"]).agg(
        pl.len().alias("n_patents")
    )

    # 発明者ごとの担当特許件数（内部処理。実名はここから先へ出さない）
    inv_counts = (
        both.select(["company_id", "scope", "inventor_names"])
        .explode("inventor_names", empty_as_null=True)
        .drop_nulls("inventor_names")
        .rename({"inventor_names": "inventor"})
        .group_by(["company_id", "scope", "inventor"])
        .agg(pl.len().alias("c"))
    )

    # 降順ソート済みの件数リストから各種シェアを算出
    agg = inv_counts.group_by(["company_id", "scope"]).agg(
        pl.col("c").sort(descending=True).alias("_cs"),
        pl.col("c").sum().alias("total"),
        pl.col("inventor").n_unique().alias("n_inventors"),
        pl.col("c").pow(2).sum().alias("_sq"),
    )
    agg = agg.with_columns(
        pl.col("_cs").list.get(0, null_on_oob=True).fill_null(0).alias("_r1"),
        pl.col("_cs").list.slice(1, 2).list.sum().fill_null(0).alias("_r23"),
        pl.col("_cs").list.slice(3, 2).list.sum().fill_null(0).alias("_r45"),
        pl.col("_cs").list.slice(0, 3).list.sum().fill_null(0).alias("_t3"),
        pl.col("_cs").list.slice(0, 5).list.sum().fill_null(0).alias("_t5"),
    )
    agg = agg.with_columns(
        (pl.col("_r1") / pl.col("total")).alias("top1_share"),
        (pl.col("_r1") / pl.col("total")).alias("rank1_share"),
        (pl.col("_r23") / pl.col("total")).alias("rank2_3_share"),
        (pl.col("_r45") / pl.col("total")).alias("rank4_5_share"),
        (pl.col("_t3") / pl.col("total")).alias("cr3"),
        (pl.col("_t5") / pl.col("total")).alias("top5_share"),
        (pl.col("_sq") / (pl.col("total") ** 2)).alias("hhi"),
    )
    agg = agg.with_columns(
        (1.0 - pl.col("rank1_share") - pl.col("rank2_3_share") - pl.col("rank4_5_share")).alias(
            "others_share"
        )
    )

    share_cols = [
        "top1_share", "top5_share", "cr3",
        "rank1_share", "rank2_3_share", "rank4_5_share", "others_share", "hhi",
    ]
    out = (
        npat.join(agg, on=["company_id", "scope"], how="left")
        .with_columns([pl.col(c).round(4) for c in share_cols])
        .select(list(_SCHEMA.keys()))
        .sort(["scope", "company_id"])
    )

    dist = _distribution(inv_counts, base)
    return {"inventor_concentration": out, "inventor_distribution": dist}


def _distribution(inv_counts: pl.DataFrame, base: pl.DataFrame) -> pl.DataFrame:
    """パレート図用の分布（overall のみ）。匿名ランク・累積シェアを出す（実名は出さない）。"""
    ov = inv_counts.filter(pl.col("scope") == "overall")
    if ov.height == 0:
        return pl.DataFrame(schema=_DIST_SCHEMA)

    name_map = base.select("company_id", "company_name").unique()

    ov = ov.sort(["company_id", "c"], descending=[False, True])
    ov = ov.with_columns(
        pl.col("company_id").cum_count().over("company_id").cast(pl.Int64).alias("inventor_rank"),
        pl.col("c").sum().over("company_id").alias("_tot"),
    )
    ov = ov.with_columns(
        (pl.col("c").cum_sum().over("company_id") / pl.col("_tot")).alias("cumulative_share")
    )
    return (
        ov.join(name_map, on="company_id", how="left")
        .rename({"c": "patent_count"})
        .with_columns(pl.col("cumulative_share").round(6))
        .select(list(_DIST_SCHEMA.keys()))
        .sort(["company_id", "inventor_rank"])
    )
