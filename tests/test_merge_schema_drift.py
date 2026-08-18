"""スキーマに列を足しても、古い断片・古い本体と統合できること。

## なぜ要るか
追記運用では「**スキーマは新しいのに、ディスク上のファイルは古い**」が普通の状態になる。
素の `.select(cols)` はここで `ColumnNotFoundError` を投げるため、
`examination_decision` を1本足しただけで統合が全部落ちた。
列を足すたびに5.4億行を作り直すのは現実的でないので、欠けた列はNullで補う。
"""
from __future__ import annotations

import dataclasses
from pathlib import Path

import polars as pl
import pytest

from patentpipe import build_master as bm
from patentpipe import schema as sch
from patentpipe.config import Settings


@pytest.fixture()
def settings(tmp_path: Path) -> Settings:
    return dataclasses.replace(Settings.load(), ssd_work=tmp_path / "work")


def _cols_minus(table: str, drop: str) -> list[str]:
    return [c.name for c in sch.get(table).columns if c.name != drop]


def _frame(table: str, cols: list[str], values: dict) -> pl.DataFrame:
    """`cols` の列を**スキーマ宣言どおりの型**で1行だけ作る。

    Struct や List を素の None で作ると Polars が型を決められないので、
    列ごとに宣言された dtype を渡す。
    """
    types = {c.name: c.dtype for c in sch.get(table).columns}
    return pl.DataFrame(
        {c: pl.Series(c, [values.get(c)], dtype=types[c]) for c in cols}
    )


def test_fragment_missing_a_new_column_still_merges(settings: Settings):
    """★新しい列を持たない断片でも統合できること（落ちたのがこれ）。"""
    cols = _cols_minus("applications", "examination_decision")
    d = bm.staging_dir(settings) / "applications" / "year=2020"
    d.mkdir(parents=True)
    df = _frame("applications", cols, {
        "application_number": "2020000001", "application_year": 2020,
        "law_cd": "1", "ingested_at": "2021-01-01", "final_disposition": "A01",
    }).with_columns(pl.lit("img").alias(bm.COL_IMAGE))
    df.write_parquet(d / "std__law1__2020.parquet")

    n = bm.merge_table_year(settings, "applications", "2020")
    assert n == 1

    out = pl.read_parquet(
        sch.table_dir(settings.ssd_work, "applications")
        / "application_year=2020" / "data.parquet")
    assert "examination_decision" in out.columns, "新しい列が本体に無い"
    assert out.get_column("examination_decision").to_list() == [None]
    assert out.get_column("final_disposition").to_list() == ["A01"], \
        "既存の値が失われている"


def test_existing_master_missing_a_new_column_is_not_dropped(settings: Settings):
    """本体側が古い場合も、その行が統合で消えないこと。"""
    cols = _cols_minus("applications", "examination_decision")
    out_dir = (sch.table_dir(settings.ssd_work, "applications")
               / "application_year=2020")
    out_dir.mkdir(parents=True)
    _frame("applications", cols, {
        "application_number": "2020000001", "application_year": 2020,
        "law_cd": "1", "ingested_at": "2021-01-01", "final_disposition": "A09",
    }).write_parquet(out_dir / "data.parquet")

    assert bm.merge_table_year(settings, "applications", "2020") == 1
    out = pl.read_parquet(out_dir / "data.parquet")
    assert out.get_column("final_disposition").to_list() == ["A09"]
    assert "examination_decision" in out.columns
