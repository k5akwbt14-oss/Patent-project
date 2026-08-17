"""全国出願総数（`article/national.py`）のテスト。

これは G5 の**分母**なので、静かに間違うと「シェアが伸びた／落ちた」が丸ごと嘘になる。
守りたいのは「信用できない年に `trusted` が立たないこと」と
「四法が混ざらないこと（実用新案を足すと1980年代が倍になる）」。
"""
from __future__ import annotations

import polars as pl
import pytest

from patentpipe.article import national


@pytest.fixture()
def fake(tmp_path, monkeypatch):
    """`output/_national_totals.parquet` を差し替える。"""
    p = tmp_path / "nat.parquet"
    pl.DataFrame({
        "application_year": [1965, 1971, 2001, 2010, 2018, 2020, 2024,
                             1965, 2001],
        "law_cd": ["1"] * 7 + ["2", "2"],
        "n": [35430, 103212, 434670, 356926, 277744, 253398, 214238,
              37503, 8210],
    }).write_parquet(p)
    monkeypatch.setattr(national, "_cache_path", lambda: p)
    return p


def test_patent_only_by_default(fake):
    got = national.load_national_totals(None)
    assert got["application_year"].to_list() == [1965, 1971, 2001, 2010, 2018, 2020, 2024]
    assert got.filter(pl.col("application_year") == 2001)["n"].to_list() == [434670]


def test_utility_model_is_not_mixed_in(fake):
    """1965年は実用新案が特許より多い。混ぜると分母が倍近くなる。"""
    got = national.load_national_totals(None)
    assert got.filter(pl.col("application_year") == 1965)["n"].to_list() == [35430]


def test_years_before_publication_system_are_untrusted(fake):
    """1971年の出願公開制度より前は公報ベースで薄い（1970→1971で+34%の段差）。"""
    got = national.load_national_totals(None)
    d = dict(zip(got["application_year"].to_list(), got["trusted"].to_list()))
    assert d[1965] is False and d[1971] is True


def test_recent_years_are_untrusted(fake):
    """2024年以降は未公開ぶんが未収録。分母にすると直近のシェアが跳ね上がる。"""
    got = national.load_national_totals(None)
    d = dict(zip(got["application_year"].to_list(), got["trusted"].to_list()))
    assert d[2024] is False and d[2020] is True


def test_undercount_years_carry_a_note(fake):
    """2018年以降は公表統計より約12%低い。trusted のままだが**注記は出す**。"""
    got = national.load_national_totals(None)
    row = got.filter(pl.col("application_year") == 2018).to_dicts()[0]
    assert row["trusted"] is True
    assert "12%" in row["note"]
    assert got.filter(pl.col("application_year") == 2010)["note"].to_list() == [""]


def test_share_note_mentions_both_caveats():
    s = national.share_note()
    assert str(national.UNDERCOUNT_FROM) in s and str(national.TRUNCATED_FROM) in s
