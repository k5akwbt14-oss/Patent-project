"""出力レイヤ。

分析結果の DataFrame を UTF-8 BOM付きCSV（Excel文字化け防止）で output/ に書き出す。
Googleスプレッドシート出力は口だけのスタブ（既定は無効）。
"""
from __future__ import annotations

from pathlib import Path

import polars as pl

from .config import Settings


def field_output_dir(settings: Settings, field_id: str | None) -> Path:
    """分野別の出力ディレクトリを返す。

    全分野(None/"all")は従来どおり output/ 直下（後方互換）。
    特定分野は output/fields/<field_id>/ 配下に隔離する。
    """
    if field_id and field_id != "all":
        return settings.output / "fields" / field_id
    return settings.output


def write_csv(table: pl.DataFrame, name: str, settings: Settings, out_dir: Path | None = None) -> Path:
    """1つの表を <out_dir>/<name>.csv として書き出す（UTF-8 BOM付き）。"""
    out_dir = out_dir or settings.output
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{name}.csv"
    # Polars は BOM を付けないため、utf-8-sig 相当を得るために手動でBOMを付与する。
    csv_str = table.write_csv(None)
    encoding = settings.encoding  # 既定 utf-8-sig
    with path.open("w", encoding=encoding, newline="") as f:
        f.write(csv_str)
    return path


def write_all(
    results: dict[str, pl.DataFrame], settings: Settings, out_dir: Path | None = None
) -> list[Path]:
    """{ベース名: DataFrame} をまとめて書き出し、パス一覧を返す。"""
    paths: list[Path] = []
    for name, table in results.items():
        p = write_csv(table, name, settings, out_dir=out_dir)
        paths.append(p)
        print(f"[output] {name}: {table.height} 行 -> {p}")

    if settings.gsheet_enabled:
        export_to_gsheet(results, settings)
    return paths


def export_to_gsheet(results: dict[str, pl.DataFrame], settings: Settings) -> None:
    """Googleスプレッドシート出力（スタブ）。

    実装時は gspread + サービスアカウント等でアップロードする。
    今回は未実装（settings.output_format.gsheet_enabled=false のため呼ばれない）。
    """
    raise NotImplementedError(
        "Googleスプレッドシート出力は未実装のスタブです（settings で無効化されています）。"
    )
