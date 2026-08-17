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
    # 発明の名称。分野の提案（`fields_suggest.py`）が「この分類は実際どんな出願か」を
    # 出すのに使い、注目特許の一覧にも載る。★SGML期の古い案件はカタカナで入る
    "invention_title": pl.Utf8,
    # `ipc_codes` の中身がIPCそのものか、FIで代用したものか（"ipc" / "fi" / null）。
    # IPCは公開時に付くのでFIより遅い。理由と実測は `_fill_ipc_from_fi()` に。
    # **図はこの列を見て「FIで補った件数」を注記に出すこと。黙って混ぜない。**
    "class_source": pl.Utf8,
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


def _collect_by_partition(
    settings: Settings, table: str, cols: list[str], nums: pl.Series
) -> pl.DataFrame:
    """巨大テーブルを**年パーティション1つずつ**読んで、対象出願の行だけ集める。

    ## なぜ普通に scan して filter しないのか（2026-08-17 実測）

    `classifications` は 5.67億行・328ファイル・4.78GB(圧縮)。これを1本の
    `scan_parquet("**/*.parquet")` で読むと、polarsは**全ファイルを同時に開いて
    スレッド数ぶん並列にデコードする**。フィルタが効くのはデコードの後なので、
    メモリはスレッド数に比例して膨らみ、絞り込みでは減らない。

        全件グロブ + streaming, 12スレッド →  6GB超で死亡
        全件グロブ + streaming,  6スレッド →  6GB超で死亡
        全件グロブ + streaming,  3スレッド →  ピーク 5.98GB / 37秒（ギリギリ通る）
        パーティション逐次,      12スレッド →  ピーク 0.93GB   ← これ
                                                （結果はどれも同じ 7,855,063 行）

    3スレッドまで絞れば「一応通る」が、上限6GBに対してピーク5.98GBでは対策にならない。
    出願件数が増えれば即座に越える。**同時に開くファイルを1年分に限る**方が、
    データが増えても効き続ける。

    ## この関数が無かったときに起きたこと

    2026-08-17、同じ日にOSごと3回落ちた（イベントログ System/2004 に
    `python.exe consumed 55407710208 bytes` = 55.4GB）。実機のコミット上限は
    メモリ15.4GB + ページファイル18GB = 33GB しかないので、Windowsがページングで
    固まり、電源断と同じ落ち方をした。`scripts/runcap.py` を必ず通すこと。
    """
    d = sch.table_dir(settings.ssd_work, table)
    if not d.exists():
        raise MasterNotBuilt(f"マスターが未構築: {d}")
    parts = sorted(p for p in d.iterdir() if p.is_dir())
    if not parts:                      # パーティションを切っていないテーブル
        parts = [d]
    out: list[pl.DataFrame] = []
    empty: pl.DataFrame | None = None
    for p in parts:
        files = list(p.glob("*.parquet"))
        if not files:
            continue
        lf = _select_available(pl.scan_parquet(p / "*.parquet"), cols)
        # 1件も当たらないときに返す空フレームは、**実ファイルの型**で作る。
        # `{列: Utf8}` で作ると `is_primary` が文字列になり、後段の
        # `pl.col("code").filter(pl.col("is_primary"))` が SchemaError で落ちる。
        # 「該当なし」が例外になるのは避けたい（`_targets_from_lookup` と同じ理由）。
        if empty is None:
            empty = lf.head(0).collect()
        # `is_in` には **implode したSeries** を渡す。素のSeriesを渡すと polars 1.43 は
        # 「同じ型のコレクションは曖昧」と警告したうえで要素ごとの比較に落ち、
        # 1年分(700万行)でも4GBを使い切る。ここは黙って壊れる書き方なので固定する。
        hit = lf.filter(pl.col("application_number").is_in(nums.implode())).collect()
        if hit.height:
            # `.rechunk()` を外すと**ここだけで7.86GB**になる（2026-08-17 実測、下記）。
            # polarsの文字列は「元バッファへのビュー」なので、700万行を読んで7万行に
            # 絞っても、残った7万行が**元の700万行ぶんのバッファを掴んだまま**になる。
            # 1パーティションずつ捨てるなら見えないが、114個ぶん持ち続けると効いてくる。
            #     そのまま持つ → 7.86GB / rechunk() → 1.13GB（結果は同一の7,855,063行）
            # 「絞ったのだから軽いはず」が成り立たない箇所。消すときは実測してから。
            out.append(hit.rechunk())
    if not out:
        return empty if empty is not None else pl.DataFrame(
            schema={c: pl.Utf8 for c in cols})
    return pl.concat(out, how="diagonal_relaxed")


def _select_available(lf: pl.LazyFrame, cols: list[str]) -> pl.LazyFrame:
    """ディスク上に**在る列だけ**を選ぶ。欠けた列は後段の `_conform()` がNullで補う。

    追記運用では「スキーマは新しい／ファイルは古い」が常態になる。素の `.select()` は
    `ColumnNotFoundError` を投げるので、列を1本足しただけで5.4億行の作り直しになりかける
    （`docs/HANDOVER.md` §1 の3件目と同じ罠）。
    """
    have = set(lf.collect_schema().names())
    return lf.select([c for c in cols if c in have])


def _targets_from_lookup(
    settings: Settings, pairs: list[tuple[str, str]]
) -> pl.LazyFrame:
    """`(出願人名, 系列ID)` の対応表 → 対象出願（＝全件を触らないための入口）。

    1つの名前が複数の系列に属してよい（検索式が重なった場合）。
    その出願は系列ごとに1行ずつ出る。グラフの系列はそれで正しい。
    """
    applicants = _scan(settings, "applicants")
    if not pairs:
        # 1社も当たらない場合も**列は揃えて**返す。ここで company_id を落とすと
        # 下流の with_columns が ColumnNotFound で落ち、「該当なし」が例外になる
        return applicants.filter(pl.lit(False)).select(
            "application_number", "law_cd",
            pl.lit(None, dtype=pl.Utf8).alias("company_id"),
        )
    lookup = pl.LazyFrame(
        {"applicant_name": [n for n, _ in pairs], "company_id": [c for _, c in pairs]},
        schema={"applicant_name": pl.Utf8, "company_id": pl.Utf8},
    )
    matched = applicants.join(lookup, on="applicant_name", how="inner")
    return matched.select("application_number", "law_cd", "company_id").unique()


def _target_application_numbers(
    settings: Settings, company_ids: list[str] | None
) -> tuple[pl.LazyFrame, dict[str, str]]:
    """`companies.yaml` の会社で対象出願を決める（従来経路）。

    名寄せはPython側の `CompanyMatcher` が持っているので、
    **出願人名の異なり値だけ**を取り出して判定し、結果を join で戻す。
    出願全件に対して1行ずつ照合するより桁違いに軽い。

    ※アプリ（検索式）はこちらを通らない。`build_company_frame_for_names()` を使う。
    """
    companies = load_companies()
    if company_ids:
        companies = [c for c in companies if c.company_id in company_ids]
    matcher = CompanyMatcher(companies)
    id2name = {c.company_id: c.name for c in companies}

    names = (
        _scan(settings, "applicants")
        .select("applicant_name")
        .drop_nulls()
        .unique()
        .collect()
        .get_column("applicant_name")
        .to_list()
    )
    pairs = [(n, cid) for n, cid in ((n, matcher.match_one(n)) for n in names) if cid]
    return _targets_from_lookup(settings, pairs), id2name


def _codes(cls: pl.LazyFrame, scheme: str, out_list: str, out_primary: str) -> pl.LazyFrame:
    """分類テーブルを (出願 → コード配列, 筆頭コード) に畳む。"""
    agg = cls.filter(pl.col("scheme") == scheme).group_by("application_number").agg(
        pl.col("code").unique().alias(out_list),
        pl.col("code").filter(pl.col("is_primary")).first().alias(out_primary),
    )
    return agg


def build_company_frame_from_master(
    settings: Settings, company_ids: list[str] | None = None
) -> pl.DataFrame:
    """マスターから横持ちフレームを作る。会社で絞ってから読む（`companies.yaml` 経路）。"""
    targets, id2name = _target_application_numbers(settings, company_ids)
    return _assemble(settings, targets, id2name)


def build_company_frame_for_names(
    settings: Settings,
    pairs: list[tuple[str, str]],
    series_names: dict[str, str],
) -> pl.DataFrame:
    """**任意の出願人名**から横持ちフレームを作る（検索式アプリの入口）。

    `companies.yaml` を一切見ない。分析対象は5社ではなく実データにある全社なので、
    「どの名前を1系列にまとめるか」は呼び出し側（＝検索式）が決める。

    Args:
        pairs: `(出願人名(原文), 系列ID)` の対応。同じ名前が複数系列に出てよい
        series_names: 系列ID → 表示名（凡例・CSVに出る名前）
    """
    return _assemble(settings, _targets_from_lookup(settings, pairs), series_names)


def _assemble(
    settings: Settings, targets: pl.LazyFrame, id2name: dict[str, str]
) -> pl.DataFrame:
    """対象出願 → 指標が読む横持ちフレーム。

    ここから下は**対象の決め方に依存しない**。`companies.yaml` 経路と検索式経路が
    同じ組み立てを通ることで、「アプリでだけ列が違う」という事故を防ぐ。
    """
    # 対象出願を先に確定させる。以降は**この出願番号に当たる行しかディスクから読まない**。
    # 絞らずに group_by すると分類5.7億行を毎回まとめることになり、
    # 検索式を打ち直すたびに数分待つアプリになる。
    target_df = targets.collect()
    nums = target_df.get_column("application_number").unique()

    def only_targets(table: str, cols: list[str]) -> pl.LazyFrame:
        return _collect_by_partition(settings, table, cols, nums).lazy()

    apps = only_targets(
        "applications",
        ["application_number", "law_cd", "application_date", "application_year",
         "publication_number", "publication_date", "registration_date",
         "invention_title"],
    )
    frame = target_df.lazy().join(apps, on=["application_number", "law_cd"], how="left")

    # 出願人の人数と共同出願フラグ（会社で絞る前の全出願人が必要なので別集計）
    appl_stats = (
        only_targets("applicants", ["application_number", "applicant_name"])
        .group_by("application_number")
        .agg(pl.col("applicant_name").n_unique().alias("applicant_count"))
    )
    frame = frame.join(appl_stats, on="application_number", how="left")

    # 分類は5.7億行ある。ここは一度だけ読み、ipc / fi / Fターム の3つに畳み直す。
    # 同じ scan を3回書くと、1つの遅延プランの中にフルスキャンが3本同時に立つ。
    # 読み方そのものについては `_collect_by_partition()` の説明を見ること。
    cls = only_targets(
        "classifications",
        ["application_number", "scheme", "code", "is_primary"],
    )
    for scheme, lst, prim in (("ipc", "ipc_codes", "ipc_primary"),
                              ("fi", "fi_codes", "fi_primary")):
        frame = frame.join(_codes(cls, scheme, lst, prim),
                           on="application_number", how="left")
    fterm = (
        cls.filter(pl.col("scheme") == "fterm")
        .group_by("application_number")
        .agg(pl.col("code").unique().alias("fterm_codes"))
    )
    frame = frame.join(fterm, on="application_number", how="left")

    inv = (
        only_targets("inventors", ["application_number", "inventor_name"])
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
    return _conform(_fill_ipc_from_fi(out.collect()))


def _fill_ipc_from_fi(df: pl.DataFrame) -> pl.DataFrame:
    """IPCが無い出願は、FI（日本独自の細分類）で埋める。

    ## なぜ必要か（2026-08-17 実測）

    IPCは国際分類で、特許庁が**公開のタイミング**で付与する。FIは審査のために
    それより早く振られる。そのため直近の出願は「FIはあるがIPCはまだ無い」状態になる。
    分野が分からない出願は事業に振り分けられないので、直近年の集計だけが痩せる。

        出願年        2021    2022    2023    2024    2025
        IPCあり      97.6%   89.6%   78.1%   71.6%   74.6%
        FIで補完後  100.0%  100.0%  100.0%  100.0%  100.0%

    これは取り込みの穴ではない（整理標準化データは2019年で終わっているが、
    特許情報標準データが2025年まで入っており、全国の年間IPC付与は25万件前後で安定）。
    **まだ存在しない分類**なので、待つか、FIで代用するかの二択になる。

    ## FIで代用してよい根拠（実測）

    FIは「IPC記号＋特許庁独自の細展開」という作りなので、記号の先頭はIPCそのもの。
    日東電工のデータで確かめた:
      - IPCが無い出願のFIコード1,863本は、**100%がIPCサブクラスの形**
      - IPCとFIを両方持つ出願239件で、FI由来のサブクラスがIPCのサブクラスと**100%一致**

    ## 効き方

    全期間ではほとんど動かない（1991-2023年でオプトロニクス31.8%→31.8%）。
    動くのは直近だけで、そこが本来の目的。★ただし直近年の順位は変わる。
    2023年の日東電工は「テープ240 / オプト242」が「テープ312 / オプト284」になり、
    **見かけの逆転が消える**。埋めずに直近を語ると読み違える。

    どちらを使ったかは `class_source` 列に残す（"ipc" / "fi" / null）。
    図の注記に「FIで補った件数」を出せるようにするため。**黙って混ぜない。**
    """
    if df.height == 0:
        return df.with_columns(pl.lit(None, dtype=pl.Utf8).alias("class_source"))
    has_ipc = pl.col("ipc_codes").list.len().fill_null(0) > 0
    has_fi = pl.col("fi_codes").list.len().fill_null(0) > 0
    return df.with_columns(
        pl.when(has_ipc).then(pl.lit("ipc"))
          .when(has_fi).then(pl.lit("fi"))
          .otherwise(pl.lit(None, dtype=pl.Utf8)).alias("class_source"),
    ).with_columns(
        pl.when(has_ipc).then(pl.col("ipc_codes"))
          .otherwise(pl.col("fi_codes")).alias("ipc_codes"),
        # 筆頭も同じ扱いに揃える。片方だけ埋めると「配列はFI・筆頭はIPC」が混ざる
        pl.when(has_ipc).then(pl.col("ipc_primary"))
          .otherwise(pl.col("fi_primary")).alias("ipc_primary"),
    )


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
