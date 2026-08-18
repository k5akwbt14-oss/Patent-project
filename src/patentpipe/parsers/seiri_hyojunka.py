"""整理標準化データ（SGML/XML）パーサ。

想定: 1ファイルに複数の <patent-document> レコードが含まれる（過去分 2002〜2019/9）。
lxml の iterparse でレコード境界ごとに処理し、要素をクリアしてメモリを解放する
（大きなファイルでも全体をDOM展開しない）。ファイル単位＝チャンク。

実データ到着時に触るのは config/field_map.yaml の seiri_hyojunka セクションのみ。
（record_tag / fields(XPath) / list_fields(XPath) / namespaces を書き換える）
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Iterator

import polars as pl
from lxml import etree

from .base import BaseParser, parse_date


class SeiriHyojunkaParser(BaseParser):
    source = "seiri_hyojunka"

    def _cfg(self) -> dict[str, Any]:
        return self.field_map.get("seiri_hyojunka", {})

    def _files(self) -> list[Path]:
        glob = self._cfg().get("file_glob", "seiri_hyojunka/**/*.xml")
        return [p for p in sorted(self.settings.hdd_raw.glob(glob)) if p.is_file()]

    def count_chunks(self) -> int | None:
        """1ファイル=1チャンクなので、対象ファイル数がそのまま総数。"""
        return len(self._files())

    def iter_chunks(self) -> Iterator[tuple[str, pl.DataFrame]]:
        cfg = self._cfg()
        record_tag = cfg.get("record_tag", "patent-document")
        fields: dict[str, str] = cfg.get("fields", {})
        list_fields: dict[str, str] = cfg.get("list_fields", {})
        namespaces: dict[str, str] = cfg.get("namespaces", {}) or {}

        root = self.settings.hdd_raw
        # 1ファイル=1チャンク（chunk_key＝相対パス）。iterparse で逐次解放。
        for f in self._files():
            try:
                rel = str(f.resolve().relative_to(root.resolve()))
            except ValueError:
                rel = str(f)
            key = f"{self.source}:{rel}"
            # 壊れたXML1本で全件処理を落とさない（記録して次のファイルへ）
            try:
                buffer: list[dict[str, Any]] = list(
                    self._parse_file(f, record_tag, fields, list_fields, namespaces)
                )
                out = self._to_frame(buffer) if buffer else None
            except Exception as e:
                self.note_failure(key, e)
                continue
            if out is not None:
                yield key, out

    def _parse_file(
        self,
        path: Path,
        record_tag: str,
        fields: dict[str, str],
        list_fields: dict[str, str],
        namespaces: dict[str, str],
    ) -> Iterator[dict[str, Any]]:
        """iterparse でレコードごとに正準フィールドを抽出。要素は逐次解放。"""
        # 名前空間付きタグにも一致するよう末尾一致で判定する。
        context = etree.iterparse(str(path), events=("end",), recover=True)
        for _event, elem in context:
            tag = etree.QName(elem).localname if elem.tag is not None else ""
            if tag != record_tag:
                continue
            rec: dict[str, Any] = {}
            for canon, xpath in fields.items():
                vals = self._xpath_texts(elem, xpath, namespaces)
                rec[canon] = vals[0] if vals else None
            for canon, xpath in list_fields.items():
                rec[canon] = self._xpath_texts(elem, xpath, namespaces)

            # 日付を正準フォーマットへ
            for dcol in ("application_date", "publication_date", "registration_date"):
                if dcol in rec:
                    rec[dcol] = parse_date(rec[dcol], self.date_formats)

            yield rec

            # メモリ解放: 処理済み要素と先行兄弟をクリア
            elem.clear()
            parent = elem.getparent()
            if parent is not None:
                while elem.getprevious() is not None:
                    del parent[0]
        del context

    @staticmethod
    def _xpath_texts(elem, xpath: str, namespaces: dict[str, str]) -> list[str]:
        try:
            res = elem.xpath(xpath, namespaces=namespaces) if namespaces else elem.xpath(xpath)
        except etree.XPathEvalError:
            return []
        out: list[str] = []
        for r in res:
            s = (str(r)).strip()
            if s:
                out.append(s)
        return out

    def _to_frame(self, records: list[dict[str, Any]]) -> pl.DataFrame:
        # list系は必ずリストに、スカラは None 許容で DataFrame 化
        list_cols = set(self._cfg().get("list_fields", {}).keys())
        norm: list[dict[str, Any]] = []
        for r in records:
            row = dict(r)
            for lc in list_cols:
                v = row.get(lc)
                row[lc] = v if isinstance(v, list) else ([] if v is None else [v])
            norm.append(row)
        df = pl.DataFrame(norm, infer_schema_length=None)
        return self.finalize(df)
