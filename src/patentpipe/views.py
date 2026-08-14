"""派生ビュー層（マスター → 既存17指標が読む横持ちフレーム）。

## 三層のまん中
    マスター(正規化Parquet, schema.py)  →  **派生ビュー(ここ)**  →  指標(analyze/*)

既存17指標は「1行 = 特許 × 該当company_id」の横持ちフレームを前提に書かれている。
マスターを正規化した後も指標側を無改修で通すため、**この層が形を合わせる**。

## 2つの約束（`docs/MASTER_PLAN.md` §5 の条件）
1. **列構成が寸分違わないこと。** ここで定義する `COMPANY_FRAME_SCHEMA` が唯一の正で、
   `tag.py` もこれを import する。ズレたらテストで落ちる
2. **全件をメモリに展開しないこと。** 旧 `load_tagged()` は `pl.read_parquet()` で
   丸ごと読んでいた。全日本・全期間では8GB機が即死するので、
   **会社で絞ってから読む遅延スキャン**にする（先に会社を決め、その出願だけ触る）

## なぜ `analyze` から `tag` への import を切るのか
`analyze/__init__.py` がモジュール読み込み時に `from ..tag import load_tagged` していた。
`tag.py` は事前タグ付け方式ごと廃止する予定なので、そのままだと**廃止した瞬間に
17指標が全部 import エラーで起動不能**になる。この層を挟んで参照先を1箇所に集める。
"""
from __future__ import annotations

from pathlib import Path

import polars as pl

from . import schema as sch
from .config import Settings, load_companies
from .normalize import CompanyMatcher

# 指標が読む横持ちフレームの列構成。**ここが唯一の正**。
COMPANY_FRAME_SCHEMA: dict[str, pl.DataType] = {
    "company_id": pl.Utf8,
    "company_name": pl.Utf8,
    "application_number": pl.Utf8,
    "application_date": pl.Utf8,
    "application_year": pl.Int64,
    "publication_number": pl.Utf8,
    "publication_date": pl.Utf8,
    "publication_year": pl.Int64,
    "registration_date": pl.Utf8,
    "ipc_codes": pl.List(pl.Utf8),
    "fi_codes": pl.List(pl.Utf8),
    "fterm_codes": pl.List(pl.Utf8),
    "ipc_primary": pl.Utf8,
    "fi_primary": pl.Utf8,
    "inventor_names": pl.List(pl.Utf8),
    "inventor_count": pl.Int64,
    "applicant_count": pl.Int64,
    "is_joint": pl.Boolean,
}

COMPANY_FRAME_COLUMNS = list(COMPANY_FRAME_SCHEMA)


class MasterNotBuilt(FileNotFoundError):
    """マスターがまだ無い（P4未実施）。"""


def master_available(settings: Settings) -> bool:
    """マスターの本体が存在するか。"""
    d = sch.table_dir(settings.ssd_work, "applications")
    return d.exists() and any(d.rglob("*.parquet"))


def empty_frame() -> pl.DataFrame:
    return pl.DataFrame(schema=COMPANY_FRAME_SCHEMA)


# ---------------------------------------------------------------------------
# マスターから組み立てる
# ---------------------------------------------------------------------------

def _scan(settings: Settings, table: str) -> pl.LazyFrame:
    d = sch.table_dir(settings.ssd_work, table)
    if not d.exists() or not any(d.rglob("*.parquet")):
        raise MasterNotBuilt(f"マスターが未構築: {d}")
    return pl.scan_parquet(d / "**/*.parquet")


def _target_application_numbers(
    settings: Settings, company_ids: list[str] | None
) -> tuple[pl.LazyFrame, dict[str, str]]:
    """対象会社に紐づく出願だけを先に決める（＝全件を触らないための入口）。

    名寄せはPython側の `CompanyMatcher` が持っているので、
    **出願人名の異なり値だけ**を取り出して判定し、結果を join で戻す。
    出願全件に対して1行ずつ照合するより桁違いに軽い。
    """
    companies = load_companies()
    if company_ids:
        companies = [c for c in companies if c.company_id in company_ids]
    matcher = CompanyMatcher(companies)
    id2name = {c.company_id: c.name for c in companies}

    applicants = _scan(settings, "applicants")
    names = (
        applicants.select("applicant_name")
        .drop_nulls()
        .unique()
        .collect()
        .get_column("applicant_name")
        .to_list()
    )
    pairs = [(n, matcher.match_one(n)) for n in names]
    hit = [(n, cid) for n, cid in pairs if cid]
    if not hit:
        # 1社も当たらない場合も**列は揃えて**返す。ここで company_id を落とすと
        # 下流の with_columns が ColumnNotFound で落ち、「該当なし」が例外になる
        empty = applicants.filter(pl.lit(False)).select(
            "application_number", "law_cd",
            pl.lit(None, dtype=pl.Utf8).alias("company_id"),
        )
        return empty, id2name

    lookup = pl.LazyFrame(
        {"applicant_name": [n for n, _ in hit], "company_id": [c for _, c in hit]},
        schema={"applicant_name": pl.Utf8, "company_id": pl.Utf8},
    )
    matched = applicants.join(lookup, on="applicant_name", how="inner")
    return matched.select("application_number", "law_cd", "company_id").unique(), id2name


def _codes(settings: Settings, scheme: str, out_list: str, out_primary: str) -> pl.LazyFrame:
    """分類テーブルを (出願 → コード配列, 筆頭コード) に畳む。"""
    cls = _scan(settings, "classifications").filter(pl.col("scheme") == scheme)
    agg = cls.group_by("application_number").agg(
        pl.col("code").unique().alias(out_list),
        pl.col("code").filter(pl.col("is_primary")).first().alias(out_primary),
    )
    return agg


def build_company_frame_from_master(
    settings: Settings, company_ids: list[str] | None = None
) -> pl.DataFrame:
    """マスターから横持ちフレームを作る。会社で絞ってから読む。"""
    targets, id2name = _target_application_numbers(settings, company_ids)

    apps = _scan(settings, "applications").select(
        "application_number", "law_cd", "application_date", "application_year",
        "publication_number", "publication_date", "registration_date",
    )
    frame = targets.join(apps, on=["application_number", "law_cd"], how="left")

    # 出願人の人数と共同出願フラグ（会社で絞る前の全出願人が必要なので別集計）
    appl_stats = (
        _scan(settings, "applicants")
        .group_by("application_number")
        .agg(pl.col("applicant_name").n_unique().alias("applicant_count"))
    )
    frame = frame.join(appl_stats, on="application_number", how="left")

    for scheme, lst, prim in (("ipc", "ipc_codes", "ipc_primary"),
                              ("fi", "fi_codes", "fi_primary")):
        frame = frame.join(_codes(settings, scheme, lst, prim),
                           on="application_number", how="left")
    fterm = (
        _scan(settings, "classifications")
        .filter(pl.col("scheme") == "fterm")
        .group_by("application_number")
        .agg(pl.col("code").unique().alias("fterm_codes"))
    )
    frame = frame.join(fterm, on="application_number", how="left")

    inv = (
        _scan(settings, "inventors")
        .group_by("application_number")
        .agg(pl.col("inventor_name").drop_nulls().alias("inventor_names"))
    )
    frame = frame.join(inv, on="application_number", how="left")

    out = frame.with_columns(
        pl.col("company_id").replace_strict(id2name, default=None).alias("company_name"),
        # 指標側は日付を文字列で受ける契約（既存の横持ちがそうなっている）
        pl.col("application_date").cast(pl.Utf8),
        pl.col("publication_date").cast(pl.Utf8),
        pl.col("registration_date").cast(pl.Utf8),
        pl.col("application_year").cast(pl.Int64),
        pl.col("publication_date").cast(pl.Utf8).str.slice(0, 4)
          .cast(pl.Int64, strict=False).alias("publication_year"),
        pl.col("applicant_count").fill_null(0).cast(pl.Int64),
        (pl.col("applicant_count").fill_null(0) > 1).alias("is_joint"),
    ).with_columns(
        pl.col("inventor_names").list.len().fill_null(0).cast(pl.Int64).alias("inventor_count"),
    )
    return _conform(out.collect())


def _conform(df: pl.DataFrame) -> pl.DataFrame:
    """列を契約どおりに揃える（欠けは補い、順序と型を固定する）。

    list列のnullは**空リストにする**。指標側は `.list.len()` などを直接呼ぶので、
    nullのままだと「分類が付いていない出願」で静かに壊れる。
    """
    n = df.height
    for name, dtype in COMPANY_FRAME_SCHEMA.items():
        is_list = isinstance(dtype, pl.List)
        if name not in df.columns:
            filler = (pl.Series(name, [[] for _ in range(n)], dtype=dtype) if is_list
                      else pl.lit(None, dtype=dtype).alias(name))
            df = df.with_columns(filler)
            continue
        df = df.with_columns(pl.col(name).cast(dtype, strict=False))
        if is_list:
            df = df.with_columns(
                pl.col(name).fill_null(pl.Series([[]], dtype=dtype).first()))
    return df.select(COMPANY_FRAME_COLUMNS)


# ---------------------------------------------------------------------------
# 入口（指標はここだけを見る）
# ---------------------------------------------------------------------------

def company_frame(settings: Settings, company_ids: list[str] | None = None) -> pl.DataFrame:
    """指標が読む横持ちフレームを返す。

    マスターがあればマスターから、無ければ従来の `tagged.parquet` から。
    移行期間中は両方が動く（`tag.py` を消すまでの繋ぎ）。
    """
    if master_available(settings):
        return build_company_frame_from_master(settings, company_ids)

    # 遅延 import。ここで循環参照を避けつつ、tag.py 廃止時に壊れる箇所を1点に閉じる
    from .tag import load_tagged

    df = load_tagged(settings)
    if company_ids:
        df = df.filter(pl.col("company_id").is_in(company_ids))
    return df


def company_frame_path(settings: Settings) -> Path | None:
    """DuckDB経路が直接読めるParquetのパス。無ければ None。

    マスター運用に移ったら、この経路は派生ビューの実体化に置き換える
    （いまは従来の tagged.parquet を指す）。
    """
    if master_available(settings):
        return None
    from .tag import tagged_path

    p = tagged_path(settings)
    return p if p.exists() else None
