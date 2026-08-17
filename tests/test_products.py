"""製品群レイヤ（article/products.py）。

守りたいのは3つ:
  1. コードの粒度が書き方どおりに効くこと（`C12N1` が `C12N15/11` を巻き込まない）
  2. 表が壊れていたら**読み込み時に落ちる**こと（静かに割り当てがブレるのを防ぐ）
  3. 票と priority で1出願1製品群に決まること
"""
from __future__ import annotations

import polars as pl
import pytest

from patentpipe.article import products as pr


def _map(tmp_path, body: str) -> pr.ProductMap:
    p = tmp_path / "m.yaml"
    p.write_text(body, encoding="utf-8")
    return pr.load_product_map(p)


BASIC = """
company: テスト社
groups:
  - id: a
    name: 光学
    priority: 1
    codes: [G02B5/3]
  - id: b
    name: 膜
    priority: 2
    codes: [B01D71, C02F]
  - id: c
    name: テープ
    priority: 3
    codes: [C09J]
"""


def test_粒度_サブグループ接頭辞は下位に当たるが兄弟には当たらない(tmp_path):
    m = _map(tmp_path, BASIC)
    assert m.assign_code("G02B5/30") == "a"
    assert m.assign_code("G02B5/3033") == "a"
    assert m.assign_code("G02B5/22") is None      # 兄弟のサブグループ
    assert m.assign_code("G02B1/10") is None      # 別メイングループ


def test_粒度_メイングループは境界まで見る(tmp_path):
    """`B01D71` が `B01D7` や `B01D710` を巻き込まない。素の接頭辞照合だと壊れる。"""
    m = _map(tmp_path, BASIC)
    assert m.assign_code("B01D71/02") == "b"
    assert m.assign_code("B01D7/00") is None
    assert m.assign_code("B01D710/00") is None
    assert m.assign_code("B01D61/00") is None


def test_粒度_サブクラスは配下すべてに当たる(tmp_path):
    m = _map(tmp_path, BASIC)
    assert m.assign_code("C02F1/44") == "b"
    assert m.assign_code("C09J7/38") == "c"


def test_表記ゆれを吸収する(tmp_path):
    m = _map(tmp_path, BASIC)
    assert m.assign_code("g02b 5/30") == "a"
    assert m.assign_code("　C09J　7/38") == "c"


def test_同じコードが2群に居たら読み込みで落ちる(tmp_path):
    with pytest.raises(pr.ProductMapError, match="両方に居る"):
        _map(tmp_path, """
company: X
groups:
  - {id: a, name: A, priority: 1, codes: [C09J]}
  - {id: b, name: B, priority: 2, codes: [C09J]}
""")


def test_codesが空の群は落ちる(tmp_path):
    with pytest.raises(pr.ProductMapError, match="codes が無い"):
        _map(tmp_path, "company: X\ngroups:\n  - {id: a, name: A, priority: 1}\n")


def test_読めないコードは落ちる(tmp_path):
    with pytest.raises(pr.ProductMapError, match="読めない"):
        _map(tmp_path, "company: X\ngroups:\n  - {id: a, name: A, codes: [zzz]}\n")


def _frame(rows: list[tuple[str, int, list[str]]]) -> pl.DataFrame:
    return pl.DataFrame(
        {"application_number": [r[0] for r in rows],
         "application_year": [r[1] for r in rows],
         "ipc_codes": [r[2] for r in rows]},
        schema={"application_number": pl.Utf8, "application_year": pl.Int64,
                "ipc_codes": pl.List(pl.Utf8)})


def test_票が多い群が勝つ(tmp_path):
    m = _map(tmp_path, BASIC)
    # 光学2票 vs テープ1票 → 光学
    f = _frame([("1", 2020, ["G02B5/30", "G02B5/3033", "C09J7/38"])])
    assert pr.assign(f, m)["product_name"][0] == "光学"


def test_同票なら優先順位が小さい方が勝つ(tmp_path):
    m = _map(tmp_path, BASIC)
    f = _frame([("1", 2020, ["G02B5/30", "C09J7/38"])])
    assert pr.assign(f, m)["product_name"][0] == "光学"


def test_1つも当たらなければ以外に落ちる(tmp_path):
    m = _map(tmp_path, BASIC)
    f = _frame([("1", 2020, ["H01L21/00"]), ("2", 2020, [])])
    got = pr.assign(f, m)
    assert got["product_id"].to_list() == [pr.UNMATCHED_ID, pr.UNMATCHED_ID]
    assert got["product_name"][0] == m.unmatched_name


def test_空フレームでも列は揃う(tmp_path):
    m = _map(tmp_path, BASIC)
    got = pr.assign(_frame([]), m)
    assert {"product_id", "product_name", "product_segment"} <= set(got.columns)


def test_構成比は年ごとに100になる(tmp_path):
    m = _map(tmp_path, BASIC)
    f = _frame([("1", 2020, ["G02B5/30"]), ("2", 2020, ["C09J7/38"]),
                ("3", 2020, ["H01L21/00"]), ("4", 2021, ["B01D71/02"])])
    c = pr.composition(f, m)
    for y in (2020, 2021):
        s = c.filter(pl.col("application_year") == y).get_column("share").sum()
        assert s == pytest.approx(100.0)


def test_実データの表が読める():
    """`config/products/nitto_denko.yaml` が壊れていないこと。"""
    m = pr.load_product_map("nitto_denko")
    assert m.company == "日東電工"
    assert len(m.groups) >= 4
    # 代表コードが意図どおりの群に入っているか
    assert m.name_of(m.assign_code("C09J7/38")) == "インダストリアルテープ"
    assert m.name_of(m.assign_code("G02B5/30")) == "光学・ディスプレイ材料"
    assert m.name_of(m.assign_code("B01D71/02")) == "高分子多孔質膜"
    assert m.name_of(m.assign_code("C12N15/11")) == "ライフサイエンス"
