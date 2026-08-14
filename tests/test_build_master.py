"""マスター構築（P4）のテスト。

実データ（1,691GB・十数時間）では試せない性質を、合成データで確かめる。
見るのは「後から気づけない壊れ方」だけ:
- 重複解決で**古い方が勝つ**（同じ出願が複数の週次イメージに出る）
- 内部列がマスターに漏れる
- 出願番号の無い行が混ざる
- 再開時に取込済みを読み直す
"""
from __future__ import annotations

import dataclasses
from datetime import date
from pathlib import Path

import polars as pl
import pytest

from patentpipe import build_master as bm
from patentpipe import schema as sch
from patentpipe.config import Settings
from patentpipe.parsers.seiri_iso import SeiriRecord


@pytest.fixture()
def settings(tmp_path: Path) -> Settings:
    base = Settings.load()
    return dataclasses.replace(base, ssd_work=tmp_path / "work", output=tmp_path / "out")


def _rec(app: str = "1973032882", **fields) -> SeiriRecord:
    base = {
        "application_number": app,
        "application_date": date(1973, 3, 22),
        "invention_title": "放電加工装置",
        "law": "1",
    }
    base.update(fields)
    return SeiriRecord(
        fields=base,
        applicants=[{"seq": "1", "name": "三菱電機株式会社", "id": "000000601"}],
        inventors=[{"seq": "1", "name": "発明 太郎"}],
        ipc=[("B23P1/08", "unexamined", True)],
        profile="sgml", master="appm", source="/patent/appm/contents/data0001/0001.sgm",
    )


def test_image_date_is_taken_from_the_filename():
    """イメージ発行日は重複解決の勝ち負けを決める。取り違えると古い内容が残る。"""
    assert bm.image_date_of(Path("P2003-25(01-01)20040317-XML.ISO")) == "20040317"
    assert bm.image_date_of(Path("P2001-25(01-01)20020327.ISO")) == "20020327"
    assert bm.image_date_of(Path("P2005-99(01-05)20051220.BIN")) == "20051220"
    # 読めない名前でも落とさない（0埋めで最古扱い＝新しい方に負ける）
    assert bm.image_date_of(Path("weird.ISO")) == "00000000"


def test_records_without_application_number_are_dropped():
    """出願番号は全テーブル共通のキー。無い行を入れても誰にも紐づけられない。"""
    assert bm.seiri_to_rows(_rec(app=""), "20020327", "img") == {}
    assert bm.seiri_to_rows(_rec(app=None), "20020327", "img") == {}


def test_one_record_fans_out_to_the_right_tables():
    out = bm.seiri_to_rows(_rec(), "20020327", "img")
    assert set(out) == {"applications", "applicants", "inventors", "classifications"}
    assert len(out["applications"]) == 1
    assert out["applications"][0]["application_year"] == 1973
    assert out["applicants"][0]["applicant_id"] == "000000601"
    assert out["classifications"][0]["code"] == "B23P1/08"
    assert out["classifications"][0]["is_primary"] is True


def _stage(settings: Settings, table: str, year: str, name: str, rows: list[dict]) -> None:
    tbl = sch.get(table)
    want = {c.name: c.dtype for c in tbl.columns}
    df = pl.DataFrame(rows, infer_schema_length=None)
    for col, dtype in want.items():
        if col not in df.columns:
            df = df.with_columns(pl.lit(None, dtype=dtype).alias(col))
        else:
            df = df.with_columns(pl.col(col).cast(dtype, strict=False))
    df = df.select([*want, bm.COL_IMAGE])
    d = bm.staging_dir(settings) / table / f"year={year}"
    d.mkdir(parents=True, exist_ok=True)
    df.write_parquet(d / f"{name}.parquet")


def test_merge_keeps_the_newest_image(settings: Settings):
    """同じ出願が複数の週次イメージに現れる。**新しいイメージの内容が正**。"""
    common = {"application_number": "1973032882", "application_year": 1973, "law_cd": "1"}
    _stage(settings, "applications", "1973", "old", [{
        **common, "invention_title": "古い名称",
        "ingested_at": "2002-03-27", bm.COL_IMAGE: "P2001-25",
    }])
    _stage(settings, "applications", "1973", "new", [{
        **common, "invention_title": "新しい名称",
        "ingested_at": "2004-03-17", bm.COL_IMAGE: "P2003-25",
    }])

    n = bm.merge_table_year(settings, "applications", "1973")
    assert n == 1, "重複解決されていない"
    df = pl.read_parquet(
        sch.table_dir(settings.ssd_work, "applications") / "application_year=1973" / "data.parquet")
    assert df["invention_title"][0] == "新しい名称"


def test_merge_does_not_leak_internal_columns(settings: Settings):
    """`_image_date` などはマスターに残さない（統合の都合であってデータではない）。"""
    _stage(settings, "applications", "1973", "a", [{
        "application_number": "1", "application_year": 1973, "law_cd": "1",
        "ingested_at": "2002-03-27", bm.COL_IMAGE: "P2001-25",
    }])
    bm.merge_table_year(settings, "applications", "1973")
    df = pl.read_parquet(
        sch.table_dir(settings.ssd_work, "applications") / "application_year=1973" / "data.parquet")
    assert bm.COL_IMAGE not in df.columns
    assert list(df.columns) == [c.name for c in sch.get("applications").columns]


def test_merge_dedupes_multi_row_tables_by_full_key(settings: Settings):
    """出願人のような1出願×N行のテーブルは、seq まで含めて一意にする。"""
    base = {"application_number": "1", "application_year": 1973, "law_cd": "1",
            bm.COL_IMAGE: "img"}
    _stage(settings, "applicants", "1973", "a", [
        {**base, "seq": 1, "applicant_name": "A社", "ingested_at": "2002-03-27"},
        {**base, "seq": 2, "applicant_name": "B社", "ingested_at": "2002-03-27"},
    ])
    _stage(settings, "applicants", "1973", "b", [
        {**base, "seq": 1, "applicant_name": "A社（改称後）", "ingested_at": "2004-03-17"},
    ])
    n = bm.merge_table_year(settings, "applicants", "1973")
    assert n == 2, "seq違いが潰れている／重複が残っている"
    df = pl.read_parquet(
        sch.table_dir(settings.ssd_work, "applicants") / "application_year=1973" / "data.parquet"
    ).sort("seq")
    assert df["applicant_name"].to_list() == ["A社（改称後）", "B社"]


def test_merge_returns_zero_when_nothing_staged(settings: Settings):
    assert bm.merge_table_year(settings, "applications", "1999") == 0


def test_second_run_does_not_destroy_previously_merged_rows(settings: Settings):
    """★2回目の統合で前回ぶんが消えないこと。

    失敗イメージの再挑戦や、後からイメージを足したときに走る経路。
    既存の本体パーティションを入力に含めないと、新しい断片の内容だけで
    上書きしてしまい、**前回取り込んだ出願が丸ごと消える**。
    """
    base = {"application_year": 1973, "law_cd": "1", bm.COL_IMAGE: "img1"}
    _stage(settings, "applications", "1973", "run1", [
        {**base, "application_number": "A", "ingested_at": "2002-03-27"},
        {**base, "application_number": "B", "ingested_at": "2002-03-27"},
    ])
    assert bm.merge_table_year(settings, "applications", "1973") == 2

    # 1回目の断片は統合後に消える運用なので、2回目は別の出願だけが staging にある
    import shutil
    shutil.rmtree(bm.staging_dir(settings))
    _stage(settings, "applications", "1973", "run2", [
        {**base, "application_number": "C", "ingested_at": "2004-03-17",
         bm.COL_IMAGE: "img2"},
    ])
    n = bm.merge_table_year(settings, "applications", "1973")

    assert n == 3, f"前回ぶんが消えている（{n}行しか残っていない）"
    df = pl.read_parquet(
        sch.table_dir(settings.ssd_work, "applications") / "application_year=1973" / "data.parquet")
    assert sorted(df["application_number"].to_list()) == ["A", "B", "C"]


def test_second_run_lets_the_newer_image_win_over_the_master(settings: Settings):
    """再取込したイメージの方が新しければ、本体の古い内容を上書きすること。"""
    base = {"application_year": 1973, "law_cd": "1", "application_number": "A"}
    _stage(settings, "applications", "1973", "old", [
        {**base, "invention_title": "古い名称", "ingested_at": "2002-03-27",
         bm.COL_IMAGE: "img1"}])
    bm.merge_table_year(settings, "applications", "1973")

    import shutil
    shutil.rmtree(bm.staging_dir(settings))
    _stage(settings, "applications", "1973", "new", [
        {**base, "invention_title": "新しい名称", "ingested_at": "2004-03-17",
         bm.COL_IMAGE: "img2"}])
    assert bm.merge_table_year(settings, "applications", "1973") == 1

    df = pl.read_parquet(
        sch.table_dir(settings.ssd_work, "applications") / "application_year=1973" / "data.parquet")
    assert df["invention_title"][0] == "新しい名称"


def test_manifest_roundtrip_and_resume_marking(settings: Settings):
    m = bm.load_manifest(settings)
    assert m == {"images": {}, "merged": {}}
    m["images"]["P2001-25"] = {"status": "ok", "rows": 10}
    bm.save_manifest(settings, m)
    again = bm.load_manifest(settings)
    assert again["images"]["P2001-25"]["status"] == "ok"


def test_manifest_survives_a_corrupted_file(settings: Settings):
    """電源断で台帳が壊れても、全件やり直しにならず空から再開できること。"""
    p = bm.manifest_path(settings)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("{壊れたJSON", encoding="utf-8")
    assert bm.load_manifest(settings) == {"images": {}, "merged": {}}


def test_buffer_flushes_by_year(settings: Settings):
    """断片は年ごとに分けて置く（統合が年単位なので読む量が減る）。"""
    buf = bm.Buffer(settings=settings, image="P2001-25")
    buf.add({"applications": [
        {"application_number": "1", "application_year": 1973, "law_cd": "1",
         "ingested_at": "2002-03-27", bm.COL_IMAGE: "P2001-25"},
        {"application_number": "2", "application_year": 1990, "law_cd": "1",
         "ingested_at": "2002-03-27", bm.COL_IMAGE: "P2001-25"},
    ]})
    written = buf.flush_all()
    assert written["applications"] == 2
    years = sorted(p.name for p in (bm.staging_dir(settings) / "applications").iterdir())
    assert years == ["year=1973", "year=1990"]
