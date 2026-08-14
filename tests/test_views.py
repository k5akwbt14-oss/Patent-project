"""派生ビュー層のテスト。

見るのは2点だけ:
1. **指標が `tag.py` に依存していないこと**（廃止時に全指標が落ちるのを防ぐ）
2. **マスターから作った横持ちが契約どおりの列構成であること**（指標が無改修で通る条件）
"""
from __future__ import annotations

import dataclasses
import subprocess
import sys
from datetime import date
from pathlib import Path

import polars as pl
import pytest

from patentpipe import schema as sch
from patentpipe import views
from patentpipe.config import Settings


def test_analyze_does_not_import_tag_at_module_load():
    """`import patentpipe.analyze` で `patentpipe.tag` が引きずり込まれないこと。

    ここが崩れると、tag.py を消した瞬間に17指標が全部 import エラーで起動不能になる
    （docs/MASTER_PLAN.md §5）。別プロセスで確かめる（同一プロセスだと
    他のテストが既に tag を読み込んでいて判定にならない）。
    """
    code = (
        "import sys; import patentpipe.analyze; "
        "sys.exit(1 if 'patentpipe.tag' in sys.modules else 0)"
    )
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert proc.returncode == 0, (
        "analyze が読み込み時に tag を import している。"
        f"\nstdout={proc.stdout}\nstderr={proc.stderr}"
    )


def test_tag_schema_is_the_same_object_as_the_contract():
    """tag.py の列定義が派生ビューの契約と一致すること。"""
    from patentpipe import tag

    assert tag._TAGGED_SCHEMA == views.COMPANY_FRAME_SCHEMA


def test_empty_frame_matches_contract():
    df = views.empty_frame()
    assert list(df.columns) == views.COMPANY_FRAME_COLUMNS
    assert df.schema == views.COMPANY_FRAME_SCHEMA


@pytest.fixture()
def settings(tmp_path: Path) -> Settings:
    base = Settings.load()
    return dataclasses.replace(base, ssd_work=tmp_path / "work", output=tmp_path / "out")


def _write(settings: Settings, table: str, df: pl.DataFrame) -> None:
    d = sch.table_dir(settings.ssd_work, table) / "application_year=2020"
    d.mkdir(parents=True, exist_ok=True)
    df.write_parquet(d / "data.parquet")


def _make_master(settings: Settings, applicant_name: str) -> None:
    """最小のマスターを置く（列は schema.py の定義に合わせる）。"""
    apps = pl.DataFrame(
        {
            "application_number": ["JP2020-000001", "JP2020-000002"],
            "application_year": [2020, 2020],
            "law_cd": ["1", "1"],
            "application_date": [date(2020, 1, 10), date(2020, 2, 20)],
            "publication_number": ["JP2021-A1", "JP2021-A2"],
            "publication_date": [date(2021, 7, 10), date(2021, 8, 10)],
            "registration_number": ["JP2023-B1", None],
            "registration_date": [date(2023, 3, 1), None],
        },
        schema={
            "application_number": pl.Utf8,
            "application_year": pl.Int32,
            "law_cd": pl.Utf8,
            "application_date": pl.Date,
            "publication_number": pl.Utf8,
            "publication_date": pl.Date,
            "registration_number": pl.Utf8,
            "registration_date": pl.Date,
        },
    )
    _write(settings, "applications", apps)

    _write(settings, "applicants", pl.DataFrame({
        "application_number": ["JP2020-000001", "JP2020-000001", "JP2020-000002"],
        "application_year": [2020, 2020, 2020],
        "law_cd": ["1", "1", "1"],
        "seq": [1, 2, 1],
        "applicant_name": [applicant_name, "無関係株式会社", applicant_name],
    }))

    _write(settings, "classifications", pl.DataFrame({
        "application_number": ["JP2020-000001", "JP2020-000001", "JP2020-000002"],
        "application_year": [2020, 2020, 2020],
        "law_cd": ["1", "1", "1"],
        "scheme": ["ipc", "ipc", "ipc"],
        "code": ["C08J7/04", "C08L1/00", "G02B5/30"],
        "kind": ["unexamined", "unexamined", "unexamined"],
        "is_primary": [True, False, True],
    }))

    _write(settings, "inventors", pl.DataFrame({
        "application_number": ["JP2020-000001", "JP2020-000002"],
        "application_year": [2020, 2020],
        "law_cd": ["1", "1"],
        "seq": [1, 1],
        "inventor_name": ["発明 太郎", "発明 花子"],
    }))


def test_master_available_is_false_without_master(settings: Settings):
    assert not views.master_available(settings)


def test_build_from_master_conforms_to_contract(settings: Settings):
    from patentpipe.config import load_companies

    companies = load_companies()
    if not companies:
        pytest.skip("companies.yaml に対象社が無い")
    target = companies[0]

    _make_master(settings, target.name)
    assert views.master_available(settings)

    df = views.build_company_frame_from_master(settings)
    assert list(df.columns) == views.COMPANY_FRAME_COLUMNS, "列構成が契約とズレている"
    assert df.schema == views.COMPANY_FRAME_SCHEMA, "型が契約とズレている"
    assert df.height >= 1, "対象社の出願が拾えていない"

    row = df.filter(pl.col("application_number") == "JP2020-000001").to_dicts()[0]
    assert row["company_id"] == target.company_id
    assert row["company_name"] == target.name
    # 共同出願（対象社＋無関係株式会社）なので2者・is_joint=True
    assert row["applicant_count"] == 2
    assert row["is_joint"] is True
    assert row["ipc_primary"] == "C08J7/04"
    assert sorted(row["ipc_codes"]) == ["C08J7/04", "C08L1/00"]
    assert row["inventor_count"] == 1
    # 指標側は日付を文字列で受ける契約
    assert isinstance(row["application_date"], str)
    assert row["publication_year"] == 2021


def test_build_from_master_returns_empty_when_no_company_matches(settings: Settings):
    _make_master(settings, "どこにも登録されていない株式会社")
    df = views.build_company_frame_from_master(settings)
    assert list(df.columns) == views.COMPANY_FRAME_COLUMNS
    assert df.height == 0
