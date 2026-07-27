"""法人番号マスタの取り込み・突合テスト（国税庁の全件データを模したCSVで検証）。

実データは約500万法人・数百MB。ここでは同じ構造の小さなCSVで、
列位置の解釈・正規化キー・曖昧な候補の扱いを担保する。
"""
from __future__ import annotations

import csv
import dataclasses
import zipfile
from pathlib import Path

import pytest

from patentpipe.config import Settings
from patentpipe.houjin import (
    import_master,
    load_master,
    lookup_corporate_number,
    master_path,
    match_companies,
    to_yaml_snippet,
)

# 全件CSVの並びに合わせたダミー行（ヘッダ無し・位置で列が決まる）
_COLS = 22


def _row(number: str, name: str, pref: str = "大阪府", city: str = "大阪市",
         close_date: str = "") -> list[str]:
    r = [""] * _COLS
    r[1] = number
    r[2] = "01"
    r[4] = "2026-07-01"
    r[6] = name
    r[8] = "301"
    r[9] = pref
    r[10] = city
    r[11] = "1-1-1"
    r[20] = close_date
    return r


def _write_csv(path: Path, rows: list[list[str]], encoding: str = "cp932") -> Path:
    with path.open("w", encoding=encoding, newline="") as f:
        csv.writer(f).writerows(rows)
    return path


@pytest.fixture()
def settings(tmp_path: Path) -> Settings:
    base = Settings.load()
    return dataclasses.replace(base, ssd_work=tmp_path / "work", output=tmp_path / "output")


def test_import_and_lookup(settings: Settings, tmp_path: Path):
    src = _write_csv(tmp_path / "master.csv", [
        _row("1234567890123", "日東電工株式会社"),
        _row("2234567890123", "東レ株式会社", "東京都", "中央区"),
        _row("3234567890123", "無関係株式会社"),
    ])
    import_master(settings, src)
    assert master_path(settings).exists()

    m = load_master(settings).collect()
    assert m.height == 3
    # 法人格を落とした正規化キーが入っている（名寄せと同じ関数を使うこと）
    assert "日東電工" in m.get_column("norm_key").to_list()

    # 完全一致1件 → 番号が引ける（法人格の有無は問わない）
    assert lookup_corporate_number("日東電工株式会社", settings) == "1234567890123"
    assert lookup_corporate_number("日東電工", settings) == "1234567890123"
    assert lookup_corporate_number("存在しない会社", settings) is None


def test_ambiguous_names_return_none(settings: Settings, tmp_path: Path):
    """同名法人が複数あるときに勝手に1つ選ばない（URLに焼き付くと直せない）。"""
    src = _write_csv(tmp_path / "master.csv", [
        _row("1111111111111", "東レ株式会社", "東京都"),
        _row("2222222222222", "東レ", "大阪府"),
    ])
    import_master(settings, src)
    assert lookup_corporate_number("東レ株式会社", settings) is None


def test_closed_corporations_are_deprioritised(settings: Settings, tmp_path: Path):
    """閉鎖済みと現存が同名なら、現存の1件を採る。"""
    src = _write_csv(tmp_path / "master.csv", [
        _row("1111111111111", "東レ株式会社", close_date="2015-04-01"),
        _row("2222222222222", "東レ株式会社"),
    ])
    import_master(settings, src)
    assert lookup_corporate_number("東レ株式会社", settings) == "2222222222222"


def test_zip_source_is_supported(settings: Settings, tmp_path: Path):
    csv_path = _write_csv(tmp_path / "inner.csv", [_row("1234567890123", "日東電工株式会社")])
    zip_path = tmp_path / "master.zip"
    with zipfile.ZipFile(zip_path, "w") as z:
        z.write(csv_path, arcname="inner.csv")
    import_master(settings, zip_path)
    assert lookup_corporate_number("日東電工株式会社", settings) == "1234567890123"


def test_match_companies_lists_candidates(settings: Settings, tmp_path: Path):
    src = _write_csv(tmp_path / "master.csv", [
        _row("1234567890123", "日東電工株式会社"),
        _row("9234567890123", "日東電工販売株式会社"),  # 紛らわしい関連会社
        _row("2234567890123", "東レ株式会社"),
    ])
    import_master(settings, src)
    cands = match_companies(settings)

    ids = {c.company_id for c in cands}
    assert "nitto_denko" in ids and "toray" in ids
    nitto = [c for c in cands if c.company_id == "nitto_denko"]
    # 完全一致(score=3)が採れている＝関連会社に流れていない
    assert any(c.corporate_number == "1234567890123" and c.score == 3 for c in nitto)

    snippet = to_yaml_snippet(cands)
    assert "corporate_number" in snippet
    assert "1234567890123" in snippet


def test_missing_master_gives_actionable_error(settings: Settings, tmp_path: Path):
    with pytest.raises(FileNotFoundError) as e:
        import_master(settings, tmp_path / "nope.csv")
    assert "全件データダウンロード" in str(e.value)

    # 索引が無い状態の lookup は例外ではなく None（呼び出し側を壊さない）
    assert lookup_corporate_number("日東電工株式会社", settings) is None


def test_bad_column_mapping_is_reported(settings: Settings, tmp_path: Path):
    """列位置がズレていたら「取り込めた行が0」と分かるように落ちること。"""
    bad = dataclasses.replace(settings)
    bad.raw["houjin"] = {"columns": {"corporate_number": 0, "name": 3}}
    src = _write_csv(tmp_path / "master.csv", [_row("1234567890123", "日東電工株式会社")])
    with pytest.raises(ValueError) as e:
        import_master(bad, src)
    assert "列位置" in str(e.value)
