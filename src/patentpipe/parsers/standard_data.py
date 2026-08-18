"""特許情報標準データ（経過情報仕様）パーサ。

想定: 出願番号をキーに複数のTSVテーブル（出願情報/出願人情報/分類情報）が
更新日単位のフォルダ・zip分割で提供される。ここでは更新日フォルダ（=application
テーブルの親ディレクトリ）を1チャンクとして、フォルダ単位でJOINしながら処理する。
→ 全件を一度にメモリ展開せず、メモリ8GB以内を狙う。

実データ到着時に触るのは config/field_map.yaml の standard_data セクションのみ。
（テーブルの file_glob / join_key / columns を実ファイル仕様へ書き換える）
"""
from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from typing import Any, Iterator

import polars as pl

from .base import BaseParser, parse_date


class StandardDataParser(BaseParser):
    source = "standard_data"

    def _cfg(self) -> dict[str, Any]:
        return self.field_map.get("standard_data", {})

    def _read_opts(self) -> dict[str, Any]:
        r = self._cfg().get("read", {})
        return {
            "separator": r.get("separator", "\t"),
            "encoding": r.get("encoding", "utf-8"),
        }

    def _chunks(self) -> list[tuple[str, dict[str, list[Path]]]]:
        """チャンク（更新日フォルダ）ごとの {table_name: [files]} を組み立てる。

        application テーブルの各ファイルの親ディレクトリを chunk_key とし、
        同一ディレクトリにある applicant/classification 等を束ねる。
        """
        root = self.settings.hdd_raw
        tables = self._cfg().get("tables", {})

        # table_name -> parent_dir -> [files]
        by_table_dir: dict[str, dict[Path, list[Path]]] = {}
        for tname, tdef in tables.items():
            glob = tdef.get("file_glob", "")
            d: dict[Path, list[Path]] = defaultdict(list)
            for p in sorted(root.glob(glob)):
                if p.is_file():
                    d[p.parent].append(p)
            by_table_dir[tname] = d

        # application テーブルの親ディレクトリを基準にチャンクを作る
        base_table = "application" if "application" in tables else next(iter(tables), None)
        if base_table is None:
            return []

        chunks: list[tuple[str, dict[str, list[Path]]]] = []
        for parent in sorted(by_table_dir.get(base_table, {}).keys()):
            files_per_table: dict[str, list[Path]] = {}
            for tname in tables:
                files_per_table[tname] = by_table_dir.get(tname, {}).get(parent, [])
            chunks.append((str(parent), files_per_table))
        return chunks

    def count_chunks(self) -> int | None:
        """更新日フォルダ数＝総チャンク数（ファイル列挙のみで安く数えられる）。"""
        return len(self._chunks())

    def _read_table(self, files: list[Path]) -> pl.DataFrame | None:
        if not files:
            return None
        opts = self._read_opts()
        frames = []
        for f in files:
            frames.append(
                pl.read_csv(
                    f,
                    separator=opts["separator"],
                    encoding=opts["encoding"],
                    infer_schema_length=0,  # 全列 Utf8 で読む（型崩れ・欠損に強い）
                )
            )
        return pl.concat(frames, how="vertical_relaxed") if frames else None

    def iter_chunks(self) -> Iterator[tuple[str, pl.DataFrame]]:
        tables = self._cfg().get("tables", {})
        if not tables:
            return

        root = self.settings.hdd_raw
        for chunk_key, files_per_table in self._chunks():
            # chunk_key を hdd_raw 相対の安定キーにする
            try:
                rel = str(Path(chunk_key).resolve().relative_to(root.resolve()))
            except ValueError:
                rel = chunk_key
            key = f"{self.source}:{rel}"
            # 破損した更新日フォルダ1つで全体を止めない（記録して次へ）
            try:
                base_df = self._build_chunk(tables, files_per_table)
                out = self.finalize(base_df) if (base_df is not None and base_df.height) else None
            except Exception as e:
                self.note_failure(key, e)
                continue
            if out is not None:
                yield key, out

    def _build_chunk(
        self, tables: dict[str, Any], files_per_table: dict[str, list[Path]]
    ) -> pl.DataFrame | None:
        """1チャンク分の全テーブルを読み、出願番号で1行=1出願へJOINする。"""
        merged: pl.DataFrame | None = None

        for tname, tdef in tables.items():
            raw = self._read_table(files_per_table.get(tname, []))
            if raw is None or raw.height == 0:
                continue

            colmap: dict[str, str] = tdef.get("columns", {})
            # 存在する列だけリネーム（生データ側の欠損列に強くする）
            rename = {src: dst for src, dst in colmap.items() if src in raw.columns}
            sel = list(rename.values())
            # 主分類フラグ列（あれば）を _primary_flag として保持（筆頭分類を先頭化するため）
            pflag = tdef.get("primary_flag")
            keep_pflag = bool(pflag) and pflag in raw.columns and pflag not in rename
            if keep_pflag:
                sel.append(pflag)
            sub = raw.rename(rename).select(sel)
            if keep_pflag:
                sub = sub.rename({pflag: "_primary_flag"})

            if "application_number" not in sub.columns:
                continue

            if tdef.get("multi"):
                sub = self._collapse_multi(sub, tdef)
            else:
                # 1出願=1行想定。念のため重複は先頭を採用。
                sub = sub.unique(subset=["application_number"], keep="first")

            merged = sub if merged is None else merged.join(
                sub, on="application_number", how="full", coalesce=True
            )

        if merged is None:
            return None

        # 日付列を正準フォーマットへ
        for dcol in ("application_date", "publication_date", "registration_date"):
            if dcol in merged.columns:
                merged = merged.with_columns(
                    pl.col(dcol)
                    .map_elements(
                        lambda v: parse_date(v, self.date_formats),
                        return_dtype=pl.Utf8,
                    )
                    .alias(dcol)
                )
        return merged

    # 主分類フラグの真値とみなす表現（正規化後に照合）
    _PRIMARY_TRUE = {"1", "y", "yes", "true", "t", "主", "主分類", "筆頭", "primary"}

    def _collapse_multi(self, sub: pl.DataFrame, tdef: dict[str, Any]) -> pl.DataFrame:
        """multi テーブル（1出願=複数行）を出願番号ごとに list へ畳み込む。

        _primary_flag 列があれば、主分類の行を各出願番号内で先頭へ並べ替えてから畳み込む。
        → 後段(tag)の list.first() が「筆頭分類(主分類)」になる。フラグが無ければ記載順の先頭。
        """
        # 正準スキーマの list 列をそのまま対象にする。ここをハードコードすると
        # 新しい list 列（Fターム等）を足したとき、黙って落ちる（実際に落ちた）。
        from .. import LIST_FIELDS

        list_targets = [c for c in sub.columns if c in LIST_FIELDS]
        if not list_targets:
            return sub.unique(subset=["application_number"], keep="first")

        if "_primary_flag" in sub.columns:
            is_primary = (
                pl.col("_primary_flag").cast(pl.Utf8).fill_null("").str.strip_chars().str.to_lowercase()
                .is_in(list(self._PRIMARY_TRUE))
            )
            sub = sub.with_columns(is_primary.cast(pl.Int8).alias("_pk")).sort(
                ["application_number", "_pk"], descending=[False, True]
            )

        aggs = [
            pl.col(c).drop_nulls().unique(maintain_order=True).alias(c)
            for c in list_targets
        ]
        return sub.group_by("application_number", maintain_order=True).agg(aggs)
