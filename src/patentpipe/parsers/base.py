"""パーサ共通基底。

正準スキーマへ整形する共通ヘルパ（日付パース・年派生・スキーマ整形）を提供する。
各パーサは iter_chunks() を実装し、正準列を持つ Polars DataFrame を順に yield する。
チャンク単位で処理することで全件をメモリ展開せず、メモリ8GB以内を狙う。
"""
from __future__ import annotations

from typing import Any, Iterator

import polars as pl

from .. import (
    CANONICAL_FIELDS,
    LIST_FIELDS,
    _OPTIONAL_BOOL,
    _OPTIONAL_INT,
    _OPTIONAL_STR,
)


def parse_date(value: Any, formats: list[str]) -> str | None:
    """様々な入力フォーマットの日付を YYYY-MM-DD 文字列へ正規化する。

    実データが和暦や YYYYMMDD の場合は field_map.yaml の date_formats に候補を追加。
    """
    from datetime import datetime

    if value is None:
        return None
    s = str(value).strip()
    if not s or s.lower() in ("none", "nan", "null"):
        return None
    for fmt in formats:
        try:
            return datetime.strptime(s, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    # ISO 先頭10文字が日付として妥当ならフォールバック採用
    head = s[:10]
    try:
        datetime.strptime(head, "%Y-%m-%d")
        return head
    except ValueError:
        return None


def _year_from(date_str: str | None) -> int | None:
    if not date_str:
        return None
    try:
        return int(date_str[:4])
    except (ValueError, TypeError):
        return None


class BaseParser:
    """パーサ基底クラス。"""

    source: str = "base"

    def __init__(self, settings, field_map: dict[str, Any]):
        self.settings = settings
        self.field_map = field_map
        self.date_formats: list[str] = field_map.get(
            "date_formats", ["%Y-%m-%d", "%Y%m%d", "%Y/%m/%d"]
        )
        # 読めなかったチャンク（破損ファイル等）。extract がここを回収して
        # 台帳に「失敗」として記録し、次回実行で自動リトライさせる。
        self.failed_chunks: list[dict[str, str]] = []

    def note_failure(self, chunk_key: str, error: Exception) -> None:
        """1チャンクの読み取り失敗を記録する。**例外は投げ直さない**。

        3TBのうち1ファイルが壊れているだけで全体が止まるのは、実運用では
        単なる損失。壊れた分だけを飛ばして最後まで走り切り、後で報告する。
        """
        self.failed_chunks.append({"chunk_key": chunk_key, "error": repr(error)})

    def iter_chunks(self) -> Iterator[tuple[str, pl.DataFrame]]:
        """(chunk_key, 正準スキーマDataFrame) をチャンク単位で yield する。

        chunk_key は manifest(取込台帳)で二重取込を防ぐための一意キー
        （更新日フォルダ or XMLファイルの相対パス）。サブクラスで実装。
        """
        raise NotImplementedError

    def count_chunks(self) -> int | None:
        """総チャンク数（進捗の残り時間表示用）。数えられなければ None。

        数十時間級の処理では「あと何割か」が分からないこと自体が事故（中断判断が
        できない）なので、安く数えられるパーサは必ず返すこと。
        """
        return None

    # -- 共通整形ヘルパ ----------------------------------------------------

    def finalize(self, df: pl.DataFrame) -> pl.DataFrame:
        """欠けている正準列を補完し、型・列順を揃える。

        - 年派生列(application_year/publication_year)を日付から算出
        - list系列(applicant_names/ipc_codes/fi_codes)を list[str] に整形
        - doc_country 既定 JP / source 付与
        """
        n = df.height

        # 不足列を null で補完
        for col in CANONICAL_FIELDS:
            if col not in df.columns:
                if col in LIST_FIELDS:
                    df = df.with_columns(
                        pl.Series(col, [[] for _ in range(n)], dtype=pl.List(pl.Utf8))
                    )
                else:
                    df = df.with_columns(pl.lit(None).alias(col))

        # list系を list[str] へ確実にキャスト
        for col in LIST_FIELDS:
            df = df.with_columns(pl.col(col).cast(pl.List(pl.Utf8)))

        # 年派生
        df = df.with_columns(
            pl.col("application_date")
            .str.slice(0, 4)
            .cast(pl.Int64, strict=False)
            .alias("application_year"),
            pl.col("publication_date")
            .str.slice(0, 4)
            .cast(pl.Int64, strict=False)
            .alias("publication_year"),
        )

        # doc_country / source の既定
        df = df.with_columns(
            pl.col("doc_country").fill_null("JP").alias("doc_country"),
            pl.lit(self.source).alias("source"),
        )

        # 権利移転追跡の布石: rights_transfer は既定 False で確定
        df = df.with_columns(
            pl.col("rights_transfer").cast(pl.Boolean, strict=False).fill_null(False).alias("rights_transfer")
        )

        # 発明者人数を inventor_names から派生（個人依存度指標が使う）
        df = df.with_columns(
            pl.col("inventor_names").list.len().cast(pl.Int64).alias("inventor_count")
        )

        # 将来指標用の任意スロットの dtype を固定（未充足は null。パーティション間の型ズレ防止）
        df = df.with_columns(
            [pl.col(c).cast(pl.Utf8, strict=False) for c in _OPTIONAL_STR]
            + [pl.col(c).cast(pl.Int64, strict=False) for c in _OPTIONAL_INT]
            + [pl.col(c).cast(pl.Boolean, strict=False) for c in _OPTIONAL_BOOL]
        )

        # 文字列系のキャスト保証
        str_cols = [
            "application_number",
            "application_date",
            "publication_number",
            "publication_date",
            "registration_number",
            "registration_date",
            "invention_title",
            "doc_country",
            "doc_type",
            "source",
        ]
        df = df.with_columns([pl.col(c).cast(pl.Utf8, strict=False) for c in str_cols])

        # 正準列順に揃える
        return df.select(CANONICAL_FIELDS)
