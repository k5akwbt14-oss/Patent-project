"""課題×解決手段マップ（Fターム由来）の指標テスト。

守りたい性質:
  1. 1出願に課題2×解決手段2が付いていれば 4セルに1件ずつ（参考図と同じ数え方）
  2. 同じ(出願,項目)が重複しても水増ししない（企業帰属フレームは重複行が出る）
  3. count は延べ数、patents は実出願数。取り違えない
  4. Fタームが無いデータでも落ちない（空の表を返す）
"""
from __future__ import annotations

import dataclasses

import polars as pl
import pytest

from patentpipe.analyze.problem_solution import problem_solution
from patentpipe.analyze.registry import AnalysisContext
from patentpipe.config import Settings


def _frame(rows: list[dict]) -> pl.DataFrame:
    return pl.DataFrame(rows, schema={
        "company_id": pl.Utf8,
        "company_name": pl.Utf8,
        "application_number": pl.Utf8,
        "fterm_codes": pl.List(pl.Utf8),
    })


def _run(frame: pl.DataFrame) -> pl.DataFrame:
    ctx = AnalysisContext(company_frame=frame, settings=Settings.load())
    return problem_solution(ctx)["problem_solution"]


def test_one_patent_fills_the_cross_product():
    """課題2 × 解決手段2 → 4セル。各セル1件。"""
    out = _run(_frame([{
        "company_id": "toray", "company_name": "東レ", "application_number": "JP1",
        "fterm_codes": ["5H050AA01", "5H050AA02", "5H050BB01", "5H050BB03"],
    }]))
    allrows = out.filter(pl.col("company_id") == "all")
    assert allrows.height == 4
    assert set(allrows.get_column("count").to_list()) == {1}
    assert set(allrows.get_column("problem_code").to_list()) == {"AA01", "AA02"}
    assert set(allrows.get_column("solution_code").to_list()) == {"BB01", "BB03"}
    # ラベルが config から解決される（コードのままにしない）
    assert "エネルギー密度向上" in allrows.get_column("problem_label").to_list()


def test_duplicate_rows_do_not_inflate_counts():
    """同じ出願が企業帰属フレームに2行あっても件数は増えない（実際に膨らんだ）。"""
    row = {
        "company_id": "toray", "company_name": "東レ", "application_number": "JP1",
        "fterm_codes": ["5H050AA01", "5H050BB01"],
    }
    once = _run(_frame([row]))
    twice = _run(_frame([row, dict(row)]))
    a = once.filter(pl.col("company_id") == "all").row(0, named=True)
    b = twice.filter(pl.col("company_id") == "all").row(0, named=True)
    assert a["count"] == b["count"] == 1
    assert a["patents"] == b["patents"] == 1


def test_count_is_cumulative_and_patents_is_distinct():
    """2出願が同じセルに入れば count=2 / patents=2。異なる課題は別セル。"""
    out = _run(_frame([
        {"company_id": "toray", "company_name": "東レ", "application_number": "JP1",
         "fterm_codes": ["5H050AA01", "5H050BB01"]},
        {"company_id": "toray", "company_name": "東レ", "application_number": "JP2",
         "fterm_codes": ["5H050AA01", "5H050BB01"]},
        {"company_id": "toray", "company_name": "東レ", "application_number": "JP3",
         "fterm_codes": ["5H050AA02", "5H050BB01"]},
    ]))
    allrows = out.filter(pl.col("company_id") == "all")
    cell = allrows.filter((pl.col("problem_code") == "AA01") & (pl.col("solution_code") == "BB01"))
    assert cell.get_column("count")[0] == 2
    assert cell.get_column("patents")[0] == 2
    assert allrows.height == 2
    # 構成比はテーマ内で合計1.0
    assert abs(allrows.get_column("share").sum() - 1.0) < 1e-9


def test_company_rows_and_pooled_row_coexist():
    """企業別と全社計が同じ表に同居する（1CSVで両方引ける）。"""
    out = _run(_frame([
        {"company_id": "toray", "company_name": "東レ", "application_number": "JP1",
         "fterm_codes": ["5H050AA01", "5H050BB01"]},
        {"company_id": "nitto_denko", "company_name": "日東電工", "application_number": "JP2",
         "fterm_codes": ["5H050AA01", "5H050BB01"]},
    ]))
    ids = set(out.get_column("company_id").to_list())
    assert {"all", "toray", "nitto_denko"} == ids
    pooled = out.filter(pl.col("company_id") == "all").row(0, named=True)
    assert pooled["count"] == 2      # 全社計は各社の合計
    per = out.filter(pl.col("company_id") == "toray").row(0, named=True)
    assert per["count"] == 1


def test_missing_fterms_returns_empty_table_not_error():
    """Fターム未取得のデータ（HDD到着前の一部ソース）でも落ちない。"""
    out = _run(_frame([{
        "company_id": "toray", "company_name": "東レ", "application_number": "JP1",
        "fterm_codes": [],
    }]))
    assert out.height == 0
    assert "problem_code" in out.columns


def test_fterm_survives_the_tag_stage():
    """tag が Fターム列を落とさないこと（registration_date で同じ事故があった）。"""
    from patentpipe.tag import _TAGGED_SCHEMA, _SOURCE_COLUMNS

    assert "fterm_codes" in _TAGGED_SCHEMA
    assert "fterm_codes" in _SOURCE_COLUMNS
