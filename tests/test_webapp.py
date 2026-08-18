"""アプリ（`webapp.py`）のテスト。会社の指定が**検索式**であることを固定する。

画面まわりは薄いが、次の3つはコードの約束なので守る:
1. `[ラベル] 式` の切り出し（`:` や `=` を区切りに使わない。`id:` と完全一致に食われる）
2. ラベル未指定のときの既定名（`id:000003207` を凡例に出さない）
3. 会社の選択肢を `companies.yaml` から作らないこと（対象は5社ではない）
"""
from __future__ import annotations

import dataclasses
from pathlib import Path

import polars as pl
import pytest

from patentpipe import applicant_index as ai
from patentpipe import query as q
from patentpipe import schema as sch
from patentpipe import webapp
from patentpipe.config import Settings


# --- ラベルの切り出し -------------------------------------------------------

@pytest.mark.parametrize("line,label,expr", [
    ("日東電工", "", "日東電工"),
    ("[パナソニック] id:000005821", "パナソニック", "id:000005821"),
    ("［全角］ 東レ", "全角", "東レ"),
    ("【隅付き】 帝人", "隅付き", "帝人"),
    ("id:000005821", "", "id:000005821"),          # `:` を区切りにしていない証拠
    ("=住友化学", "", "=住友化学"),                  # `=` も同じ
])
def test_split_label(line: str, label: str, expr: str):
    assert webapp._split_label(line) == (label, expr)


def test_default_label_uses_the_first_word():
    node = q.parse("富士フイルム -ビジネスイノベーション")
    assert webapp._default_label(node, []) == "富士フイルム"


def test_default_label_for_id_uses_the_biggest_applicant_name():
    """`id:` の凡例が識別番号のままだと、図を見ても会社が分からない。"""
    node = q.parse("id:000003207")
    top = [{"name": "トヨタ自動車株式会社", "n": 185059}]
    assert webapp._default_label(node, top) == "トヨタ自動車"


def test_default_label_for_id_falls_back_when_nothing_matched():
    assert webapp._default_label(q.parse("id:999"), []) == "id:999"


@pytest.mark.parametrize("name,short", [
    ("トヨタ自動車株式会社", "トヨタ自動車"),
    ("株式会社デンソー", "デンソー"),
    ("NITTO DENKO CORPORATION", "NITTO DENKO"),
])
def test_short_name_drops_only_the_legal_form(name: str, short: str):
    assert webapp._short_name(name) == short


# --- 実データを使わない最小マスターでの通し ---------------------------------

@pytest.fixture()
def app(tmp_path: Path) -> Settings:
    base = Settings.load()
    st = dataclasses.replace(base, ssd_work=tmp_path / "work", output=tmp_path / "out")
    d = sch.table_dir(st.ssd_work, "applicants") / "application_year=2020"
    d.mkdir(parents=True, exist_ok=True)
    pl.DataFrame({
        "application_number": ["A1", "A2"],
        "application_year": [2020, 2020],
        "law_cd": ["1", "1"],
        "seq": [1, 1],
        "applicant_id": ["000000001", "000000002"],
        "applicant_name": ["日東電工株式会社", "住友化学株式会社"],
    }).write_parquet(d / "data.parquet")

    webapp._STATE.clear()
    webapp._CACHE.clear()
    webapp._STATE.update({
        "settings": st, "index": ai.load(st, verbose=False),
        "years": [2020, 2020], "out": st.output / "app",
    })
    return st


def test_resolve_reports_names_and_counts(app: Settings):
    series = webapp.resolve(["[粘着] 日東電工", "住友化学"])
    assert [s.sid for s in series] == ["q1", "q2"]
    assert series[0].label == "粘着"
    assert series[0].names == ["日東電工株式会社"]
    assert series[0].n_apps == 1
    assert series[1].label == "住友化学"


def test_resolve_reports_a_broken_expression_without_raising(app: Settings):
    """式は打ちかけの状態で毎回評価される。途中の式で500を返してはいけない。"""
    series = webapp.resolve(["富士フイルム ("])
    assert series[0].error and series[0].names == []


def test_resolve_reports_a_miss_as_an_error(app: Settings):
    series = webapp.resolve(["存在しない会社"])
    assert series[0].error == "当たる出願人名がありません"


def test_blank_lines_are_skipped(app: Settings):
    series = webapp.resolve(["", "  ", "日東電工"])
    assert len(series) == 1 and series[0].names


def test_series_ids_follow_the_written_order(app: Settings):
    """色は書いた順に固定する（`sid` が並び順の担い手）。"""
    series = webapp.resolve(["住友化学", "日東電工"])
    assert [s.sid for s in series] == ["q1", "q2"]
    assert series[0].label == "住友化学"


def test_render_refuses_more_than_the_palette(app: Settings, monkeypatch):
    series = [webapp.Series(sid=f"q{i}", line="x", line_index=i, label="x", expr="x",
                            names=["日東電工株式会社"], n_apps=1)
              for i in range(webapp.MAX_SERIES + 1)]
    res = webapp._render(series, 2020, 2020, [])
    assert "系列は" in res["message"]


def test_render_refuses_an_oversized_target(app: Settings):
    series = [webapp.Series(sid="q1", line="x", line_index=0, label="x", expr="x",
                            names=["日東電工株式会社"], n_apps=webapp.HARD_LIMIT + 1)]
    res = webapp._render(series, 2020, 2020, [])
    assert "大きすぎます" in res["message"]


def test_the_app_does_not_read_companies_yaml(app: Settings):
    """会社の選択肢が5社に戻っていないこと（`_metrics` 以外に会社の一覧は無い）。"""
    import inspect

    src = inspect.getsource(webapp)
    assert "load_companies" not in src, "アプリが companies.yaml を読み直している"
