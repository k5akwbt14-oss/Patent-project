"""全国の出願総数（G5「全国出願総数に占めるシェア推移」の分母）。

## なぜ要るのか（記事仕様の指摘そのまま）
日本の特許出願は2000年代前半をピークに減り続けている。個社の件数だけを描くと
「その会社が研究開発をやめた」に読めるが、実際は**業界全体が減っている**だけのことがある。
分母を出して初めて「相対的に増えたのか減ったのか」が言える。

## この分母の性質（実測 2026-08-17・`scripts/probe_national_coapp.py`）
`master/applications` の `law_cd=1`（特許）を出願年で数えたもの。
品質チェックは通っている: `application_year` の null 0行 / 1900未満・2027超 0行 /
出願番号の重複 全63年で0。

**ただし公表統計と完全には一致しない。** 突合比（当データ ÷ 特許庁公表の目安）は

    2001年 0.99      2010年 1.04      2020年 0.88

- **2018年出願から約12%低い。** 整理標準化データの収録が2019-09で終わり、
  以降は公報スナップショット由来しか無いため、**公開前に取下げ・みなし取下げに
  なった出願が入らない**。18ヶ月の公開ラグを考えると効き始める時期と一致する
- **2024年以降は打ち切り**（2024年は前年比0.70、2025年は8.0万件）。まだ公開されていない
- **1970→1971年に+34%の段差**がある。出願公開制度の導入(1971)前は公報ベースの
  収録が薄いためと読める。1971年より前は分母として使わない

→ シェアは分子(自社)・分母(全国)を**同じコーパスで**取るので、この下振れは
  かなりの部分が相殺される。それでも「公表統計とは2018年以降ズレる」ことは
  図の注記に必ず出す。黙って使うと、後で公表値と突き合わせた読者が混乱する。
"""
from __future__ import annotations

import time
from pathlib import Path

import polars as pl

from .. import schema as sch
from ..config import Settings, repo_root

# 分母として信用できる年の範囲（上の実測に基づく）
TRUSTED_FROM = 1971    # 出願公開制度の導入。これ以前は公報ベースで薄い
UNDERCOUNT_FROM = 2018  # ここから公表統計より約12%低い（未公開の取下げが入らない）
TRUNCATED_FROM = 2024   # まだ公開が出そろっていない

CACHE = "output/_national_totals.parquet"


def _cache_path() -> Path:
    return repo_root() / CACHE


def build_national_totals(settings: Settings) -> pl.DataFrame:
    """`master/applications` を全件走査して 年 × 四法 の件数を作る。

    出願全件（5,000万行規模）を触るので遅延スキャンで畳む。
    結果は小さい（年×法で数百行）のでParquetに残して使い回す。
    """
    d = sch.table_dir(settings.ssd_work, "applications")
    if not d.exists() or not any(d.rglob("*.parquet")):
        raise FileNotFoundError(f"applications が無い: {d}")
    t0 = time.time()
    out = (
        pl.scan_parquet(d / "**/*.parquet")
        .select("application_number", "application_year", "law_cd")
        .unique()
        .group_by("application_year", "law_cd")
        .agg(pl.len().alias("n"))
        .sort(["application_year", "law_cd"])
        .collect()
        .with_columns(pl.col("application_year").cast(pl.Int64))
    )
    print(f"[article] 全国出願総数 {out.height}行 {time.time() - t0:.0f}秒")
    p = _cache_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    out.write_parquet(p)
    return out


def load_national_totals(settings: Settings, law_cd: str = sch.LAW_PATENT,
                         rebuild: bool = False) -> pl.DataFrame:
    """年 × 出願件数（既定は特許のみ）。列: application_year / n / trusted / note

    `trusted` が False の年は、図で実線にしない・シェアを載せないなどの判断に使う。
    """
    p = _cache_path()
    if p.exists() and not rebuild:
        raw = pl.read_parquet(p)
    else:
        # 別スクリプトが先に作った観測結果があればそれを使う（同じ集計・二度手間を避ける）
        probe = repo_root() / "output" / "_probe_national.parquet"
        if probe.exists() and not rebuild:
            raw = pl.read_parquet(probe)
        else:
            raw = build_national_totals(settings)

    cols = raw.collect_schema().names()
    if "law_cd" in cols:
        raw = raw.filter(pl.col("law_cd").cast(pl.Utf8) == law_cd)
    count_col = "n" if "n" in cols else ("len" if "len" in cols else None)
    if count_col is None:
        raise ValueError(f"件数の列が見つからない: {cols}")

    return (
        raw.select(
            pl.col("application_year").cast(pl.Int64),
            pl.col(count_col).cast(pl.Int64).alias("n"))
        .group_by("application_year").agg(pl.col("n").sum())
        .sort("application_year")
        .with_columns(
            ((pl.col("application_year") >= TRUSTED_FROM)
             & (pl.col("application_year") < TRUNCATED_FROM)).alias("trusted"),
            pl.when(pl.col("application_year") < TRUSTED_FROM)
              .then(pl.lit("出願公開制度(1971)より前。公報ベースの収録が薄い"))
              .when(pl.col("application_year") >= TRUNCATED_FROM)
              .then(pl.lit("未公開ぶんが未収録。打ち切り"))
              .when(pl.col("application_year") >= UNDERCOUNT_FROM)
              .then(pl.lit("公表統計より約12%低い（公開前に取下げた出願を含まない）"))
              .otherwise(pl.lit("")).alias("note"))
    )


def share_note() -> str:
    """G5 の図に載せる但し書き（分母の性質）。"""
    return (f"分母=特許庁バルクデータの特許出願全件（出願年ベース）。"
            f"{UNDERCOUNT_FROM}年以降は公開前に取下げた出願を含まないため公表統計より約12%低い。"
            f"{TRUNCATED_FROM}年以降は未公開ぶんが未収録。")
