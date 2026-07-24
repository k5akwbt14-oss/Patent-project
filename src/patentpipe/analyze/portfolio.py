"""指標: 会社別 技術ポートフォリオ（技術強みマップ）。

「その会社がどの技術に強みを持つか」を俯瞰する。技術軸は fields.yaml の分野（既定）と
IPCサブクラス(4桁)の2系統。会社×技術ごとに算出:
  - count             : 出願件数
  - share_in_company  : 社内構成比（その社の全出願に占める割合）
  - cagr              : 直近N年(既定5年)の年平均成長率
  - rta               : 相対技術優位 = (自社のその技術特化度) ÷ (全対象社での当該技術の普及度)
                        = (company_count_T / company_total) / (all_count_T / all_total)
                        rta>1 = 平均より突出＝強み。

軸(tech_axis)の切替:
  - 全分野(field_id="all"): "field"(分野) と "ipc_subclass" の両方を出力。
  - 分野フィルタ配下(--field <id>): その分野内の "ipc_subclass" で細分ポートフォリオ。

★質の強み(被引用/ファミリー)は将来データ待ち。将来 citations_examiner / family_size 列が
  入ったら、rta とは別列（例 impact_rta）として掛け合わせられる設計（DATA_WISHLIST参照）。
  本指標は count/share/cagr/rta のみで構成し、量ベースの強みを表す。

出力 portfolio.csv 列:
  company_id, company_name, tech_axis(field|ipc_subclass), tech_code, tech_name,
  count, share_in_company, cagr, rta
※ 全社比較が本質。対象会社が1社のみだと rta は定義できないため null にする。
"""
from __future__ import annotations

import polars as pl

from ..config import load_fields
from .registry import AnalysisContext, register

_SCHEMA = {
    "company_id": pl.Utf8,
    "company_name": pl.Utf8,
    "tech_axis": pl.Utf8,
    "tech_code": pl.Utf8,
    "tech_name": pl.Utf8,
    "count": pl.Int64,
    "share_in_company": pl.Float64,
    "cagr": pl.Float64,
    "rta": pl.Float64,
}


def _field_axis_frame(frame: pl.DataFrame, settings) -> pl.DataFrame:
    """分野(field)軸の long フレーム。1特許が複数分野に該当すれば各分野に計上。"""
    # 循環回避のため実行時 import（パッケージ初期化後に呼ばれる）
    from . import _field_membership_expr

    fields = load_fields()
    parts = []
    for fld in fields:
        member = _field_membership_expr(fld, settings.field_match)
        sub = frame.filter(member).select(
            "company_id", "company_name", "application_year"
        )
        if sub.height == 0:
            continue
        parts.append(
            sub.with_columns(
                pl.lit(fld.field_id).alias("tech_code"),
                pl.lit(fld.name).alias("tech_name"),
            )
        )
    if not parts:
        return pl.DataFrame(
            schema={
                "company_id": pl.Utf8,
                "company_name": pl.Utf8,
                "application_year": pl.Int64,
                "tech_code": pl.Utf8,
                "tech_name": pl.Utf8,
            }
        )
    return pl.concat(parts, how="vertical_relaxed")


def _ipc_subclass_axis_frame(frame: pl.DataFrame) -> pl.DataFrame:
    """IPCサブクラス(筆頭IPCの4桁)軸の long フレーム。1特許=1サブクラス。"""
    sub = frame.filter(
        pl.col("ipc_primary").is_not_null() & (pl.col("ipc_primary").str.len_chars() >= 4)
    )
    if sub.height == 0:
        return pl.DataFrame(
            schema={
                "company_id": pl.Utf8,
                "company_name": pl.Utf8,
                "application_year": pl.Int64,
                "tech_code": pl.Utf8,
                "tech_name": pl.Utf8,
            }
        )
    return sub.select(
        "company_id",
        "company_name",
        "application_year",
        pl.col("ipc_primary").str.slice(0, 4).alias("tech_code"),
    ).with_columns(pl.col("tech_code").alias("tech_name"))


def _axis_portfolio(
    axis_frame: pl.DataFrame,
    axis_name: str,
    comp_total: pl.DataFrame,
    all_total: int,
    n_companies: int,
    cagr_years: int,
    year_min: int | None,
    year_max: int | None,
) -> pl.DataFrame:
    if axis_frame.height == 0:
        return pl.DataFrame(schema=_SCHEMA)

    # 件数
    counts = axis_frame.group_by(
        ["company_id", "company_name", "tech_code", "tech_name"]
    ).agg(pl.len().alias("count"))

    # 技術ごとの全社合算件数
    all_count_t = counts.group_by("tech_code").agg(pl.col("count").sum().alias("all_count_t"))

    out = (
        counts.join(comp_total, on="company_id", how="left")
        .join(all_count_t, on="tech_code", how="left")
        .with_columns(
            (pl.col("count") / pl.col("company_total")).alias("share_in_company"),
        )
    )
    # RTA: 1社のみだと定義不可 → null
    if n_companies >= 2 and all_total > 0:
        out = out.with_columns(
            (
                (pl.col("count") / pl.col("company_total"))
                / (pl.col("all_count_t") / all_total)
            ).alias("rta")
        )
    else:
        out = out.with_columns(pl.lit(None, dtype=pl.Float64).alias("rta"))

    # CAGR: 直近N年（year_max と、clampした year_start の2点で算出。両端>0のみ）
    cagr = _cagr(axis_frame, cagr_years, year_min, year_max)
    out = out.join(cagr, on=["company_id", "tech_code"], how="left")

    out = out.with_columns(
        pl.lit(axis_name).alias("tech_axis"),
        pl.col("share_in_company").round(4),
        pl.col("rta").round(4),
        pl.col("cagr").round(4),
    )
    return out.select(list(_SCHEMA.keys()))


def _cagr(
    axis_frame: pl.DataFrame, cagr_years: int, year_min: int | None, year_max: int | None
) -> pl.DataFrame:
    """(company_id, tech_code) ごとの CAGR。start/end 年の件数が両方>0のときのみ算出。"""
    empty = pl.DataFrame(schema={"company_id": pl.Utf8, "tech_code": pl.Utf8, "cagr": pl.Float64})
    if year_min is None or year_max is None or year_max <= year_min:
        return empty
    y_end = year_max
    y_start = max(year_min, y_end - cagr_years)
    if y_start >= y_end:
        return empty
    span = y_end - y_start

    yearly = axis_frame.group_by(["company_id", "tech_code", "application_year"]).agg(
        pl.len().alias("c")
    )
    start = yearly.filter(pl.col("application_year") == y_start).select(
        "company_id", "tech_code", pl.col("c").alias("start_c")
    )
    end = yearly.filter(pl.col("application_year") == y_end).select(
        "company_id", "tech_code", pl.col("c").alias("end_c")
    )
    j = start.join(end, on=["company_id", "tech_code"], how="inner")
    if j.height == 0:
        return empty
    return j.with_columns(
        ((pl.col("end_c") / pl.col("start_c")) ** (1.0 / span) - 1.0).alias("cagr")
    ).select("company_id", "tech_code", "cagr")


@register("portfolio")
def portfolio(ctx: AnalysisContext) -> dict[str, pl.DataFrame]:
    frame = ctx.company_frame
    settings = ctx.settings
    if frame.height == 0:
        return {"portfolio": pl.DataFrame(schema=_SCHEMA)}

    comp_total = frame.group_by("company_id").agg(pl.len().alias("company_total"))
    all_total = frame.height
    n_companies = frame.select("company_id").n_unique()
    yr = frame.select(
        pl.col("application_year").min().alias("mn"),
        pl.col("application_year").max().alias("mx"),
    ).row(0)
    year_min, year_max = yr[0], yr[1]
    cagr_years = int(getattr(settings, "portfolio_cagr_years", 5))

    # 軸の決定: 全分野なら field と ipc_subclass、分野配下なら ipc_subclass のみ（細分）
    parts: list[pl.DataFrame] = []
    if getattr(ctx, "field_id", "all") == "all":
        parts.append(
            _axis_portfolio(
                _field_axis_frame(frame, settings), "field",
                comp_total, all_total, n_companies, cagr_years, year_min, year_max,
            )
        )
    parts.append(
        _axis_portfolio(
            _ipc_subclass_axis_frame(frame), "ipc_subclass",
            comp_total, all_total, n_companies, cagr_years, year_min, year_max,
        )
    )

    non_empty = [p for p in parts if p.height > 0]
    out = pl.concat(non_empty, how="vertical_relaxed") if non_empty else pl.DataFrame(schema=_SCHEMA)
    out = out.sort(["tech_axis", "company_id", "tech_code"])
    return {"portfolio": out}
