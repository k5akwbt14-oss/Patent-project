"""マスタースキーマ（P1）のテスト。

スキーマは「書いた通りに動く」ことより、**後から気づきにくい壊れ方をしないこと**が大事。
ここで見るのはその類の性質だけにする。
"""
from __future__ import annotations

import polars as pl
import pytest

from patentpipe import schema


def test_all_tables_have_primary_key_columns():
    """主キーに挙げた列が実在すること（typoは実行時まで気づけない）。"""
    for t in schema.TABLES:
        names = {c.name for c in t.columns}
        missing = set(t.primary_key) - names
        assert not missing, f"{t.name}: 主キーに存在しない列 {missing}"


def test_partition_columns_exist():
    for t in schema.TABLES:
        names = {c.name for c in t.columns}
        missing = set(t.partition_by) - names
        assert not missing, f"{t.name}: パーティション列が無い {missing}"


def test_law_scoped_tables_carry_law_cd():
    """四法を後から足せるように、法を跨ぐテーブルは law_cd を最初から持つ。

    これが無いと意匠・商標を入れるときにスキーマ変更＝全件再変換になる
    （docs/MASTER_PLAN.md §7「後で入らない設計にしたら失敗とみなす」）。
    """
    for t in schema.TABLES:
        has = any(c.name == "law_cd" for c in t.columns)
        assert has == t.law_scoped, f"{t.name}: law_scoped={t.law_scoped} なのに law_cd の有無が {has}"


def test_empty_frame_matches_declared_schema():
    for t in schema.TABLES:
        df = t.empty_frame()
        assert df.height == 0
        assert list(df.columns) == [c.name for c in t.columns]
        assert df.schema == t.polars_schema()


def test_every_table_declares_coverage():
    """有効期間が無いと、指標が「データ無し」と「実績ゼロ」を区別できない。"""
    for t in schema.TABLES:
        assert t.coverage, f"{t.name}: coverage が空"


def test_fulltext_coverage_is_only_four_years():
    """本文は2016-05〜2020-04しかない。ここが緩むと空白期間をゼロと描いてしまう。"""
    ft = schema.get("fulltext")
    assert ft.covers(2017)
    assert not ft.covers(2015)
    assert not ft.covers(2021)
    gaps = ft.coverage_gap(range(2010, 2026))
    assert 2010 in gaps and 2025 in gaps
    assert 2018 not in gaps


def test_appeals_are_covered_beyond_2019_by_standard_data():
    """審判はSGML(〜2019-09)だけだと穴が空く。標準データ17で埋まっていること。"""
    ap = schema.get("appeals")
    assert ap.covers(2019)
    assert ap.covers(2023), "2019年以降が空くなら 17 の coverage が抜けている"


def test_applicant_master_is_not_partitioned_by_application_year():
    """申請人マスタは出願年に紐づかない（1申請人=1行の台帳）。"""
    am = schema.get("applicant_master")
    assert am.partition_by == ()
    assert not am.law_scoped


def test_get_unknown_table_names_the_valid_ones():
    with pytest.raises(KeyError) as e:
        schema.get("no_such_table")
    assert "applications" in str(e.value)


def test_describe_mentions_every_table():
    text = schema.describe()
    for t in schema.TABLES:
        assert f"## {t.name}" in text


def test_date_columns_are_typed_as_date():
    """日付を文字列のまま持つと、期間フィルタが辞書順比較になって静かに壊れる。"""
    for t in schema.TABLES:
        for c in t.columns:
            if c.name.endswith("_date") or c.name in ("published_at",):
                assert c.dtype == pl.Date, f"{t.name}.{c.name} が Date でない"
