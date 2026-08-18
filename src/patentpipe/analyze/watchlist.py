"""指標: ウォッチリスト出力（本文オンデマンド取得の入口）。

条件(企業・IPC・年など)で絞った「気になる特許」の公開番号リストをCSVに出す。
将来 `fetch-text` コマンドがこの公開番号リストを DocumentStore に渡し、
本文取得 → cache_dir にキャッシュする流れになる（本文は本番索引に混ぜない）。

フィルタは settings.yaml に watchlist セクションがあれば適用（無ければ全件）:
  watchlist:
    company_ids: [nitto_denko, toray]   # 対象企業（省略で全対象社）
    ipc_prefix: "G02"                    # 筆頭IPCの前方一致
    year_from: 2018
    year_to: 2025

出力CSV列: company_id, company_name, application_year, publication_year,
          publication_number, application_number, invention_title, ipc_primary, is_joint

※ 発明の名称を入れているのは、**番号だけの一覧では人が読めない**ため。
  記事を書くときにここから当たりを付ける。
"""
from __future__ import annotations

import polars as pl

from .registry import AnalysisContext, register

_SCHEMA = {
    "company_id": pl.Utf8,
    "company_name": pl.Utf8,
    "application_year": pl.Int64,
    "publication_year": pl.Int64,
    "publication_number": pl.Utf8,
    "application_number": pl.Utf8,
    "invention_title": pl.Utf8,
    "ipc_primary": pl.Utf8,
    "is_joint": pl.Boolean,
}


@register("watchlist")
def watchlist(ctx: AnalysisContext) -> dict[str, pl.DataFrame]:
    frame = ctx.company_frame
    cfg = {}
    raw = getattr(ctx.settings, "raw", {}) or {}
    cfg = raw.get("watchlist", {}) or {}

    f = frame
    company_ids = cfg.get("company_ids")
    if company_ids:
        f = f.filter(pl.col("company_id").is_in(list(company_ids)))
    ipc_prefix = cfg.get("ipc_prefix")
    if ipc_prefix:
        f = f.filter(pl.col("ipc_primary").fill_null("").str.starts_with(str(ipc_prefix)))
    if cfg.get("year_from") is not None:
        f = f.filter(pl.col("application_year") >= int(cfg["year_from"]))
    if cfg.get("year_to") is not None:
        f = f.filter(pl.col("application_year") <= int(cfg["year_to"]))

    if f.height == 0:
        return {"watchlist": pl.DataFrame(schema=_SCHEMA)}

    out = (
        f.filter(pl.col("publication_number").is_not_null())
        .select(list(_SCHEMA.keys()))
        .unique(subset=["publication_number", "company_id"])
        .sort(["company_id", "application_year", "publication_number"])
    )
    return {"watchlist": out}
