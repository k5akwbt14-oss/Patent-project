"""指標②: IPC/FI構成比の変化。

企業×年ごとに、分類コードの構成比（比率）を集計する。3軸で切り出す:
  scheme    : ipc_section(1桁) / ipc_subclass(4桁) / fi_subclass(4桁)
  ipc_basis : primary(筆頭分類=主分類のみ) / all(付与された全分類)
  basis     : application(出願年基準) / publication(公開年基準)
示唆: 構成比のシフト＝技術ポートフォリオの重心移動。
      筆頭分類は「その特許の主戦場」、全分類は「関連技術の広がり」を表す。

出力CSV列: basis, ipc_basis, scheme, company_id, company_name, year, code, count, ratio
ratio は (basis, ipc_basis, scheme, company_id, year) 内で合計≈1.0 になる。
"""
from __future__ import annotations

import polars as pl

from .registry import AnalysisContext, register

_OUT_SCHEMA = {
    "basis": pl.Utf8,
    "ipc_basis": pl.Utf8,
    "scheme": pl.Utf8,
    "company_id": pl.Utf8,
    "company_name": pl.Utf8,
    "year": pl.Int64,
    "code": pl.Utf8,
    "count": pl.Int64,
    "ratio": pl.Float64,
}


def _composition(
    frame: pl.DataFrame,
    basis: str,
    year_col: str,
    ipc_basis: str,
    scheme: str,
    list_col: str,
    primary_col: str,
    slice_len: int,
) -> pl.DataFrame:
    """1つの (basis, ipc_basis, scheme) について構成比を算出。

    ipc_basis=primary は筆頭分類スカラを、all はリスト全体を対象にする。
    先頭 slice_len 文字で粒度化 → (企業,年,コード)件数 →(企業,年)合計で比率化。
    """
    sel = frame.filter(pl.col(year_col).is_not_null()).select(
        ["company_id", "company_name", year_col, list_col, primary_col]
    )

    if ipc_basis == "primary":
        codes = sel.select(
            "company_id", "company_name", year_col,
            pl.col(primary_col).alias("_code"),
        ).drop_nulls("_code")
    else:  # all
        codes = (
            sel.select("company_id", "company_name", year_col, list_col)
            .explode(list_col, empty_as_null=True)
            .drop_nulls(list_col)
            .rename({list_col: "_code"})
        )

    codes = (
        codes.filter(pl.col("_code").str.len_chars() >= slice_len)
        .with_columns(pl.col("_code").str.slice(0, slice_len).alias("code"))
        .rename({year_col: "year"})
    )
    if codes.height == 0:
        return pl.DataFrame(schema=_OUT_SCHEMA)

    counts = codes.group_by(["company_id", "company_name", "year", "code"]).agg(
        pl.len().alias("count")
    )
    totals = counts.group_by(["company_id", "year"]).agg(pl.col("count").sum().alias("_total"))
    out = (
        counts.join(totals, on=["company_id", "year"], how="left")
        .with_columns((pl.col("count") / pl.col("_total")).alias("ratio"))
        .drop("_total")
        .with_columns(
            pl.lit(basis).alias("basis"),
            pl.lit(ipc_basis).alias("ipc_basis"),
            pl.lit(scheme).alias("scheme"),
        )
    )
    return out.select(list(_OUT_SCHEMA.keys()))


@register("ipc_composition")
def ipc_composition(ctx: AnalysisContext) -> dict[str, pl.DataFrame]:
    frame = ctx.company_frame
    parts: list[pl.DataFrame] = []

    # (scheme, listカラム, primaryカラム, 粒度文字数)
    schemes = [
        ("ipc_section", "ipc_codes", "ipc_primary", 1),
        ("ipc_subclass", "ipc_codes", "ipc_primary", 4),
        ("fi_subclass", "fi_codes", "fi_primary", 4),
    ]
    for basis, year_col in (("application", "application_year"), ("publication", "publication_year")):
        for ipc_basis in ("primary", "all"):
            for scheme, list_col, primary_col, slen in schemes:
                parts.append(
                    _composition(
                        frame, basis, year_col, ipc_basis, scheme, list_col, primary_col, slen
                    )
                )

    non_empty = [p for p in parts if p.height > 0]
    out = pl.concat(non_empty, how="vertical_relaxed") if non_empty else pl.DataFrame(schema=_OUT_SCHEMA)
    out = out.sort(["basis", "ipc_basis", "scheme", "company_id", "year", "code"])
    return {"ipc_composition": out}
