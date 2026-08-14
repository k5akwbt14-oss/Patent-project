"""doctor（データ健診）のテスト。

診断は「汚いデータを見つけられること」が本体なので、
わざと壊したデータを食わせて検出できるかを見る。
"""
from __future__ import annotations

import dataclasses
import json
from datetime import date, timedelta
from pathlib import Path

import polars as pl
import pytest

from patentpipe.config import Settings
from patentpipe.extract import canonical_dir
from patentpipe.quality import FAIL, OK, WARN, run_doctor, write_report


def _write_canonical(settings: Settings, rows: list[dict]) -> None:
    """正準Parquetを直接置く（extract を通さず、診断だけを対象にする）。"""
    d = canonical_dir(settings) / "application_year=2020"
    d.mkdir(parents=True, exist_ok=True)
    pl.DataFrame(
        rows,
        schema={
            "application_number": pl.Utf8,
            "application_date": pl.Utf8,
            "application_year": pl.Int64,
            "publication_number": pl.Utf8,
            "publication_date": pl.Utf8,
            "registration_number": pl.Utf8,
            "registration_date": pl.Utf8,
            "applicant_names": pl.List(pl.Utf8),
            "ipc_codes": pl.List(pl.Utf8),
            "inventor_names": pl.List(pl.Utf8),
            "source": pl.Utf8,
        },
    ).write_parquet(d / "data.parquet")


def _row(**kw) -> dict:
    base = {
        "application_number": "JP2020-000001",
        "application_date": "2020-01-10",
        "application_year": 2020,
        "publication_number": "JP2021-A000001",
        "publication_date": "2021-07-10",
        "registration_number": "JP2023-B000001",
        "registration_date": "2023-03-01",
        "applicant_names": ["日東電工株式会社"],
        "ipc_codes": ["C08J7/04"],
        "inventor_names": ["匿名"],
        "source": "standard_data",
    }
    base.update(kw)
    return base


@pytest.fixture()
def settings(tmp_path: Path) -> Settings:
    base = Settings.load()
    return dataclasses.replace(base, ssd_work=tmp_path / "work", output=tmp_path / "output")


def _check(rep, key):
    for _title, checks in rep.sections:
        for c in checks:
            if c.key == key:
                return c
    raise AssertionError(f"チェック項目が見つかりません: {key}")


def test_clean_data_passes(settings: Settings):
    _write_canonical(settings, [
        _row(application_number=f"JP2020-{i:06d}") for i in range(1, 21)
    ])
    rep = run_doctor(settings)

    assert _check(rep, "duplicate").status == OK
    assert _check(rep, "date_order").status == OK
    assert _check(rep, "future_date").status == OK
    assert _check(rep, "missing_application_date").status == OK
    # companies.yaml の対象社に紐づく（＝名寄せが生きている）
    assert _check(rep, "company_hit").value.endswith("社")


def test_detects_duplicates_and_bad_dates(settings: Settings):
    future = (date.today() + timedelta(days=30)).isoformat()
    rows = [_row(application_number=f"JP2020-{i:06d}") for i in range(1, 11)]
    rows += [
        _row(application_number="JP2020-000001"),                    # 重複
        _row(application_number="JP2020-000900", application_date="2022-01-01",
             publication_date="2021-07-10"),                          # 出願>公開
        _row(application_number="JP2020-000901", application_date=future),  # 未来日
        _row(application_number="JP2020-000902", application_year=1990),    # 期間外
    ]
    _write_canonical(settings, rows)
    rep = run_doctor(settings)

    assert _check(rep, "duplicate").status == FAIL
    assert _check(rep, "date_order").status in (WARN, FAIL)
    assert _check(rep, "future_date").status == FAIL
    # 期間制限は撤廃済み（既定＝全期間）なので、1990年出願は「期間外」ではない
    assert _check(rep, "out_of_period").status == OK
    assert rep.worst == FAIL


def test_detects_out_of_period_when_limited(settings: Settings):
    """期間を明示指定したときだけ「期間外」を拾うこと。"""
    limited = dataclasses.replace(settings, start_year=2011, end_year=2025)
    rows = [_row(application_number=f"JP2020-{i:06d}") for i in range(1, 11)]
    rows += [_row(application_number="JP2020-000902", application_year=1990)]
    _write_canonical(limited, rows)
    rep = run_doctor(limited)

    assert _check(rep, "out_of_period").status in (WARN, FAIL)


def test_detects_missing_columns(settings: Settings):
    rows = [_row(application_number=f"JP2020-{i:06d}") for i in range(1, 6)]
    rows += [
        _row(application_number="JP2020-000800", applicant_names=[]),   # 出願人なし
        _row(application_number="JP2020-000801", ipc_codes=[]),         # IPCなし
        _row(application_number="JP2020-000802", application_date=""),  # 出願日なし
    ]
    _write_canonical(settings, rows)
    rep = run_doctor(settings)

    assert _check(rep, "missing_application_date").status == FAIL
    assert _check(rep, "missing_applicant_names").status == FAIL
    assert _check(rep, "missing_ipc_codes").status in (WARN, FAIL)


def test_suggests_aliases_and_flags_unmatched(settings: Settings):
    """惜しい未マッチは alias 候補に、無関係な大口は未マッチ上位に出る。"""
    rows = [_row(application_number=f"JP2020-{i:06d}") for i in range(1, 6)]
    rows += [
        _row(application_number=f"JP2020-0007{i:02d}",
             applicant_names=["日立製作所"]) for i in range(10)
    ]
    _write_canonical(settings, rows)
    rep = run_doctor(settings)

    unmatched = {r["name"] for r in rep.tables["unmatched_top"]}
    assert "日立製作所" in unmatched
    # 対象社（日東電工）はヒットしている
    hit = {r["company_id"]: r["mentions"] for r in rep.tables["company_coverage"]}
    assert hit.get("nitto_denko", 0) >= 5


def test_report_json_stamps_data_source(settings: Settings, tmp_path: Path):
    """合成データの数字が公開物へ流れないよう、出所が必ず刻まれること。"""
    _write_canonical(settings, [_row()])
    rep = run_doctor(settings)
    out = write_report(rep, settings)

    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["data_source"] in ("synthetic", "jpo_bulk")
    assert payload["generated_at"]
    assert payload["overall"] in (OK, WARN, FAIL, "INFO")
    assert payload["meta"]["rows"] == 1
    assert any(c["key"] == "duplicate" for c in payload["checks"])


def test_match_detail_exposes_score():
    """誤マッチ診断の土台: どの経路で当たったかが取れること。"""
    from patentpipe.config import load_companies
    from patentpipe.normalize import CompanyMatcher

    m = CompanyMatcher(load_companies())
    cid, score, key = m.match_detail("日東電工株式会社")
    assert cid == "nitto_denko"
    assert score == CompanyMatcher.SCORE_EXACT
    assert key
    assert m.match_detail("まったく無関係な会社") is None
