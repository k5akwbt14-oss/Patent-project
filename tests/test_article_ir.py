"""IRセグメント業績の読み込み（`article/ir.py`）のテスト。

守りたいのは3点:
1. **空欄を0にしない**（「利益0」と「不明」は違う。0にすると構成比が嘘になる）
2. 会計表記（桁区切りカンマ・△▲の負記号）を落とさない
3. **赤字セグメントで100%積み上げを壊さない**（外した事実は返す）
"""
from __future__ import annotations

import polars as pl
import pytest

from patentpipe.article import ir as ir_mod

HEAD = ("fiscal_year,segment,revenue_million_jpy,operating_profit_million_jpy,"
        "source_url,note\n")


def write(tmp_path, body: str):
    p = tmp_path / "seg.csv"
    p.write_text(HEAD + body, encoding="utf-8")
    return p


def test_reads_the_required_columns(tmp_path):
    p = write(tmp_path, "2016,オプトロニクス,400000,60000,http://x,\n")
    got = ir_mod.load_ir_segments(p).to_dicts()[0]
    assert got["fiscal_year"] == 2016
    assert got["operating_profit_million_jpy"] == 60000.0


def test_thousand_separators_and_accounting_minus(tmp_path):
    """有報から写すとカンマや △ が混ざる。数字として読めないと静かにnullになる。"""
    p = write(tmp_path, "2016,A,\"1,234,567\",\"△12,300\",,\n2017,B,100,▲500,,\n")
    got = ir_mod.load_ir_segments(p).sort("fiscal_year")
    assert got["revenue_million_jpy"].to_list() == [1234567.0, 100.0]
    assert got["operating_profit_million_jpy"].to_list() == [-12300.0, -500.0]


def test_blank_stays_null_not_zero(tmp_path):
    p = write(tmp_path, "2016,A,400000,,,取れなかった\n")
    got = ir_mod.load_ir_segments(p)
    assert got["operating_profit_million_jpy"].to_list() == [None]


def test_missing_column_is_an_error(tmp_path):
    p = tmp_path / "bad.csv"
    p.write_text("fiscal_year,segment\n2016,A\n", encoding="utf-8")
    with pytest.raises(ir_mod.IRDataError, match="列が足りない"):
        ir_mod.load_ir_segments(p)


def test_missing_file_says_what_to_make(tmp_path):
    with pytest.raises(ir_mod.IRDataError, match="fiscal_year"):
        ir_mod.load_ir_segments(tmp_path / "nope.csv")


# --- 構成比 -----------------------------------------------------------------

def frame(rows):
    return pl.DataFrame(rows, schema={
        "fiscal_year": pl.Int64, "segment": pl.Utf8,
        "revenue_million_jpy": pl.Float64, "operating_profit_million_jpy": pl.Float64})


def test_profit_shares_sum_to_one(tmp_path):
    ir = frame([{"fiscal_year": 2016, "segment": "A", "revenue_million_jpy": 1.0,
                 "operating_profit_million_jpy": 70.0},
                {"fiscal_year": 2016, "segment": "B", "revenue_million_jpy": 1.0,
                 "operating_profit_million_jpy": 30.0}])
    got = ir_mod.profit_composition(ir)
    assert got["share"].sum() == pytest.approx(1.0)


def test_adjustment_row_is_excluded(tmp_path):
    ir = frame([{"fiscal_year": 2016, "segment": "A", "revenue_million_jpy": 1.0,
                 "operating_profit_million_jpy": 100.0},
                {"fiscal_year": 2016, "segment": "調整額", "revenue_million_jpy": 1.0,
                 "operating_profit_million_jpy": -20.0}])
    got = ir_mod.profit_composition(ir)
    assert got["segment"].to_list() == ["A"]
    assert got["share"].to_list() == [1.0]


def test_negative_segment_is_dropped_but_reported():
    """赤字を混ぜると他セグメントの合計が100%を超えて棒が壊れる。

    外すのは版面の都合なので、**外した事実と金額を必ず返す**。
    黙って消すと「その年は全部黒字だった」と読まれる。
    """
    ir = frame([{"fiscal_year": 2016, "segment": "A", "revenue_million_jpy": 1.0,
                 "operating_profit_million_jpy": 100.0},
                {"fiscal_year": 2016, "segment": "B", "revenue_million_jpy": 1.0,
                 "operating_profit_million_jpy": -40.0}])
    got = ir_mod.profit_composition(ir)
    assert got["segment"].to_list() == ["A"]
    assert got["share"].to_list() == [1.0]
    assert got["excluded_negative"].to_list() == [-40.0]


def test_unknown_ir_segment_names_are_surfaced():
    """区分が変わった年は、寄せずに「寄らなかった名前」として返す。"""
    from patentpipe.article import segments as seg

    smap = seg.load_segment_map("nitto_denko")
    ir = frame([{"fiscal_year": 2005, "segment": "エレクトロニクス", "revenue_million_jpy": 1.0,
                 "operating_profit_million_jpy": 1.0},
                {"fiscal_year": 2016, "segment": "オプトロニクス", "revenue_million_jpy": 1.0,
                 "operating_profit_million_jpy": 1.0}])
    _, unknown = ir_mod.align_to_segment_map(ir, smap)
    assert unknown == ["エレクトロニクス"]


def test_empty_ir_gives_empty_composition():
    assert ir_mod.profit_composition(frame([])).height == 0
