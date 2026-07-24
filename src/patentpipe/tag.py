"""classify/tag ステージ: 正準Parquet → 企業タグ付きParquet。

【一括複数社方式】
extract は company非依存で全特許を正準Parquet化する（重いHDDスキャンは1回だけ）。
この tag ステージが、正準Parquet の applicant_names を企業レジストリ(companies.yaml)と
突合し company_id を付与する。会社を追加/変更した時は、重い extract を再実行せず
tag + analyze の軽い再実行だけで済む（正準Parquetはキャッシュ/再利用）。

出力: ssd_work/tagged/tagged.parquet
  1行 = (特許 × 該当company_id)。共同出願で複数の対象社に該当すれば複数行に展開
  （各社フルカウント）。列:
    company_id, company_name, application_number,
    application_date, application_year, publication_date, publication_year,
    ipc_codes(list), fi_codes(list), ipc_primary, fi_primary,
    applicant_count(int), is_joint(bool)
  - ipc_primary/fi_primary: 筆頭分類（リスト先頭）。実データでは主分類フラグ列があれば
    field_map 経由でそれを筆頭に採用するのが望ましい（docs 参照）。
  - is_joint: その特許の出願人が2者以上（共同出願）なら True。
    子会社は親 company_id に畳み込み済みだが、applicant_count は生の出願人数で数える。
"""
from __future__ import annotations

import shutil
from pathlib import Path

import polars as pl

from .config import Settings, load_companies
from .extract import load_canonical_lazy
from .normalize import CompanyMatcher

_TAGGED_SCHEMA = {
    "company_id": pl.Utf8,
    "company_name": pl.Utf8,
    "application_number": pl.Utf8,
    "application_date": pl.Utf8,
    "application_year": pl.Int64,
    "publication_number": pl.Utf8,
    "publication_date": pl.Utf8,
    "publication_year": pl.Int64,
    "ipc_codes": pl.List(pl.Utf8),
    "fi_codes": pl.List(pl.Utf8),
    "ipc_primary": pl.Utf8,
    "fi_primary": pl.Utf8,
    "inventor_names": pl.List(pl.Utf8),
    "inventor_count": pl.Int64,
    "applicant_count": pl.Int64,
    "is_joint": pl.Boolean,
}


def tagged_dir(settings: Settings) -> Path:
    return settings.ssd_work / "tagged"


def tagged_path(settings: Settings) -> Path:
    return tagged_dir(settings) / "tagged.parquet"


def tag(settings: Settings | None = None) -> Path:
    """正準Parquetに企業タグを付け、tagged.parquet を書き出す。"""
    settings = settings or Settings.load()
    companies = load_companies()
    matcher = CompanyMatcher(companies)
    id2name = {c.company_id: c.name for c in companies}

    lz = load_canonical_lazy(settings).select(
        [
            "application_number",
            "application_date",
            "application_year",
            "publication_number",
            "publication_date",
            "publication_year",
            "applicant_names",
            "ipc_codes",
            "fi_codes",
            "inventor_names",
        ]
    )
    # settings.streaming に応じてエンジンを切替（true=アウトオブコア寄りの streaming）
    engine = "streaming" if settings.streaming else "in-memory"
    df = lz.collect(engine=engine)

    out_dir = tagged_dir(settings)
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    if df.height == 0:
        empty = pl.DataFrame(schema=_TAGGED_SCHEMA)
        empty.write_parquet(tagged_path(settings), compression="zstd")
        return tagged_path(settings)

    # 各特許に安定ID・出願人数・共同フラグ・筆頭分類を付与
    df = df.with_row_index("_pid").with_columns(
        pl.col("applicant_names").list.len().fill_null(0).alias("applicant_count"),
        pl.col("ipc_codes").list.first().alias("ipc_primary"),
        pl.col("fi_codes").list.first().alias("fi_primary"),
        pl.col("inventor_names").list.len().fill_null(0).cast(pl.Int64).alias("inventor_count"),
    )
    df = df.with_columns((pl.col("applicant_count") > 1).alias("is_joint"))

    # 出願人名 → company_id を distinct 名で1回だけ解決（子会社は親へ畳み込み済み）
    exploded = (
        df.select(["_pid", "applicant_names"])
        .explode("applicant_names", empty_as_null=True)  # 空リストは行を残さない（対象外扱い）
        .drop_nulls("applicant_names")
        .rename({"applicant_names": "applicant_name"})
    )
    distinct_names = exploded.select("applicant_name").unique().to_series().to_list()
    name2cid = {nm: matcher.match_one(nm) for nm in distinct_names}
    name2cid = {k: v for k, v in name2cid.items() if v is not None}

    if not name2cid:
        empty = pl.DataFrame(schema=_TAGGED_SCHEMA)
        empty.write_parquet(tagged_path(settings), compression="zstd")
        print("[tag] 対象企業に該当する出願人が見つかりませんでした。")
        return tagged_path(settings)

    map_df = pl.DataFrame(
        {"applicant_name": list(name2cid.keys()), "company_id": list(name2cid.values())}
    )

    # (特許, company_id) をユニーク化 → 各社フルカウント
    pid_company = (
        exploded.join(map_df, on="applicant_name", how="inner")
        .select(["_pid", "company_id"])
        .unique()
    )

    tagged = (
        pid_company.join(df.drop("applicant_names"), on="_pid", how="inner")
        .drop("_pid")
        .with_columns(
            pl.col("company_id").replace_strict(id2name, default=None).alias("company_name")
        )
        .select(list(_TAGGED_SCHEMA.keys()))
    )

    tagged.write_parquet(tagged_path(settings), compression="zstd")
    n_companies = tagged.select("company_id").n_unique()
    print(
        f"[tag] {tagged.height} 行（特許×該当社）/ {n_companies} 社 -> {tagged_path(settings)}"
    )
    return tagged_path(settings)


def load_tagged(settings: Settings) -> pl.DataFrame:
    """tagged.parquet を読み込む。無ければ tag() を促す。"""
    p = tagged_path(settings)
    if not p.exists():
        raise FileNotFoundError(
            f"タグ付きParquetが見つかりません: {p}。先に tag を実行してください。"
        )
    return pl.read_parquet(p)
