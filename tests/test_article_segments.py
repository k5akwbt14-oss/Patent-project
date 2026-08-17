"""セグメント割り当て（`article/segments.py`）のテスト。

守りたいのは4点:
1. **1出願1セグメント**（按分しない）。記事の仕様
2. 票は**サブクラスではなくセグメントで**数える（偏光板が粘着に落ちない）
3. **壊れた対応表を通さない**（同じサブクラスが2セグメントに居たら再現しなくなる）
4. **分類が付いていない年を「その他100%」として描かせない**
"""
from __future__ import annotations

import polars as pl
import pytest

from patentpipe import views
from patentpipe.article import segments as seg

YAML = """
company: テスト社
other_name: その他
unclassified_name: 分類なし
segments:
  - id: optronics
    name: オプトロニクス
    priority: 1
    subclasses: [G02B, G02F, H05K]
  - id: tape
    name: テープ
    priority: 2
    subclasses: [C09J, B32B]
"""


@pytest.fixture()
def smap(tmp_path):
    p = tmp_path / "test_co.yaml"
    p.write_text(YAML, encoding="utf-8")
    return seg.load_segment_map(p)


def frame(rows: list[dict]) -> pl.DataFrame:
    return views._conform(pl.DataFrame(rows))


def app(num: str, codes: list[str], year: int = 2010, title: str = "x") -> dict:
    return {"company_id": "a", "company_name": "a", "application_number": num,
            "application_year": year, "ipc_codes": codes,
            "ipc_primary": codes[0] if codes else None, "invention_title": title}


# --- 割り当ての規則 ---------------------------------------------------------

def test_one_application_gets_exactly_one_segment(smap):
    got = seg.assign(frame([app("p1", ["G02B5/30", "C09J7/38"])]), smap)
    assert got.height == 1
    assert got["segment_id"].to_list() == ["optronics"]


def test_votes_are_counted_per_segment_not_per_subclass(smap):
    """偏光板の出願は G02B / G02F / C09J / B32B に散る。

    サブクラス単位で最頻を採ると4分の1ずつの同票になり、コード昇順で
    B32B（テープ側）に落ちる。**セグメントで数えれば 2対2** …ではなく、
    G02B+G02F=2票 対 C09J+B32B=2票 の同票になり priority でオプトロニクスが勝つ。
    実データで狙っているのはこの挙動（`segments.py` 冒頭の実測）。
    """
    got = seg.assign(frame([app("p1", ["G02B5/30", "G02F1/13", "C09J7/38", "B32B7/02"])]), smap)
    assert got["segment_id"].to_list() == ["optronics"]


def test_more_codes_in_one_segment_wins_regardless_of_priority(smap):
    """票数が priority より先。priority は同票のときだけ効く。"""
    got = seg.assign(frame([app("p1", ["G02B5/30", "C09J7/38", "C09J11/06", "B32B7/02"])]), smap)
    assert got["segment_id"].to_list() == ["tape"], "3票のテープが1票のオプトロニクスに負けている"


def test_unknown_subclass_falls_to_other(smap):
    got = seg.assign(frame([app("p1", ["C08L1/00", "B29C45/00"])]), smap)
    assert got["segment_name"].to_list() == ["その他"]


def test_other_never_wins_a_tie(smap):
    """未割当のサブクラスは同票でも負ける。

    生成材料のコード（C08L 等）は事業を特定できないので意図的に未割当にしている。
    それが同票で勝ってしまうと、事業コードが付いている出願まで「その他」に落ちる。
    """
    got = seg.assign(frame([app("p1", ["C09J7/38", "C08L1/00"])]), smap)
    assert got["segment_id"].to_list() == ["tape"]


def test_no_ipc_is_unclassified_not_other(smap):
    """**「分類なし」と「その他」を混ぜない。**

    2018年以降はIPCが1つも付かない。これを「その他」に入れると
    「事業が分散した」ように描けてしまう。別のIDにして構成比から外せるようにする。
    """
    got = seg.assign(frame([app("p1", [])]), smap)
    assert got["segment_id"].to_list() == [seg.UNCLASSIFIED_ID]
    assert got["segment_name"].to_list() == ["分類なし"]


def test_primary_ipc_is_ignored(smap):
    """筆頭IPCに引きずられないこと（筆頭は37%にしか付いておらず偏っている）。"""
    df = frame([app("p1", ["C09J7/38", "C09J11/06", "G02B5/30"])])
    df = df.with_columns(pl.lit("G02B5/30").alias("ipc_primary"))
    assert seg.assign(df, smap)["segment_id"].to_list() == ["tape"]


def test_assignment_is_deterministic(smap):
    """同じ入力で毎回同じ結果。順序に依存すると記事の数字が実行ごとに変わる。"""
    df = frame([app(f"p{i}", ["G02B5/30", "C09J7/38"]) for i in range(50)])
    first = seg.assign(df, smap)["segment_id"].to_list()
    for _ in range(3):
        assert seg.assign(df.sample(fraction=1.0, shuffle=True, seed=1), smap) \
            .sort("application_number")["segment_id"].to_list() == sorted(first)


# --- 対応表の検査 -----------------------------------------------------------

def test_duplicate_subclass_is_rejected(tmp_path):
    p = tmp_path / "dup.yaml"
    p.write_text(YAML.replace("subclasses: [C09J, B32B]", "subclasses: [C09J, G02B]"),
                 encoding="utf-8")
    with pytest.raises(seg.SegmentMapError, match="G02B"):
        seg.load_segment_map(p)


@pytest.mark.parametrize("bad", ["G02B5", "G", "G02", "XX99X"])
def test_only_subclasses_are_accepted(tmp_path, bad):
    """メイングループやセクションを書かせない。粒度が混ざると割り当てが壊れる。"""
    p = tmp_path / "bad.yaml"
    p.write_text(YAML.replace("[G02B, G02F, H05K]", f"[{bad}]"), encoding="utf-8")
    with pytest.raises(seg.SegmentMapError):
        seg.load_segment_map(p)


def test_reserved_ids_are_rejected(tmp_path):
    p = tmp_path / "res.yaml"
    p.write_text(YAML.replace("id: optronics", f"id: {seg.OTHER_ID}"), encoding="utf-8")
    with pytest.raises(seg.SegmentMapError, match="予約済み"):
        seg.load_segment_map(p)


def test_real_nitto_map_loads():
    """同梱の日東電工の表が読めること（重複・書式違反が入り込んでいない番人）。"""
    m = seg.load_segment_map("nitto_denko")
    assert {s.name for s in m.segments} == {
        "インダストリアルテープ", "オプトロニクス", "ヒューマンライフ"}
    assert len(m.lookup) > 60, "サブクラスの数が減っている（表が壊れた？）"


# --- 集計 -------------------------------------------------------------------

def test_composition_excludes_unclassified_years(smap):
    """分類ゼロの年が「その他100%」の帯にならないこと。"""
    rows = [app(f"c{i}", ["G02B5/30"], year=2015) for i in range(10)]
    rows += [app(f"u{i}", [], year=2022) for i in range(10)]
    comp = seg.composition(frame(rows), smap)
    assert 2022 not in comp["application_year"].to_list()
    assert comp.filter(pl.col("application_year") == 2015)["share"].to_list() == [1.0]


def test_shares_sum_to_one_each_year(smap):
    rows = ([app(f"a{i}", ["G02B5/30"], year=2010) for i in range(7)]
            + [app(f"b{i}", ["C09J7/38"], year=2010) for i in range(3)])
    comp = seg.composition(frame(rows), smap)
    assert comp["share"].sum() == pytest.approx(1.0)


def test_coverage_reports_both_rates(smap):
    rows = ([app("m1", ["G02B5/30"])]           # 表で拾えた
            + [app("o1", ["C08L1/00"])]         # 分類はあるが表に無い
            + [app("u1", [])])                  # 分類なし
    cov = seg.coverage(frame(rows), smap).to_dicts()[0]
    assert cov["n"] == 3 and cov["classified"] == 2 and cov["mapped"] == 1
    assert cov["classified_share"] == pytest.approx(2 / 3)
    assert cov["mapped_share"] == pytest.approx(0.5)


def test_unmapped_subclasses_lists_what_to_add(smap):
    rows = [app(f"o{i}", ["C08L1/00", "C08L33/00"]) for i in range(5)]
    got = seg.unmapped_subclasses(frame(rows), smap)
    assert got["subclass"].to_list() == ["C08L"]
    assert got["n"].to_list() == [5]


def test_empty_frame_is_not_an_error(smap):
    assert seg.assign(views.empty_frame(), smap).height == 0
    assert seg.composition(views.empty_frame(), smap).height == 0
    assert seg.coverage(views.empty_frame(), smap).height == 0


@pytest.mark.parametrize("code,want", [
    ("G02B 5/30", "G02B"), ("G02B5/30", "G02B"), ("g02b5/30", "G02B"),
    ("H01L", "H01L"), ("", None), (None, None), ("999", None),
])
def test_subclass_of(code, want):
    assert seg.subclass_of(code) == want
