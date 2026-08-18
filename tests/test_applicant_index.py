"""出願人名インデックスと、検索式→横持ちフレームの経路のテスト。

守りたいのは3点:
1. 索引が**別名でも引ける**こと（申請人マスタの英語名・カナを取り込む）
2. `id:` が**旧社名をまたいで**まとまること（名寄せの根幹）
3. 検索式で作った横持ちが、`companies.yaml` 経路と**同じ列構成**であること
   （ここがズレると既存17指標がアプリでだけ落ちる）
"""
from __future__ import annotations

import dataclasses
from datetime import date
from pathlib import Path

import polars as pl
import pytest

from patentpipe import applicant_index as ai
from patentpipe import schema as sch
from patentpipe import views
from patentpipe.config import Settings


@pytest.fixture()
def settings(tmp_path: Path) -> Settings:
    base = Settings.load()
    return dataclasses.replace(base, ssd_work=tmp_path / "work", output=tmp_path / "out")


def _write(settings: Settings, table: str, df: pl.DataFrame, part: str = "2020") -> None:
    d = sch.table_dir(settings.ssd_work, table) / f"application_year={part}"
    d.mkdir(parents=True, exist_ok=True)
    df.write_parquet(d / "data.parquet")


@pytest.fixture()
def master(settings: Settings) -> Settings:
    """3社・4出願の最小マスター。うち1社は旧社名と新社名で識別番号が同じ。"""
    _write(settings, "applications", pl.DataFrame(
        {
            "application_number": ["A1", "A2", "A3", "A4"],
            "application_year": [2020, 2020, 2020, 2020],
            "law_cd": ["1", "1", "1", "1"],
            "application_date": [date(2020, 1, 1)] * 4,
            "publication_number": ["P1", "P2", "P3", "P4"],
            "publication_date": [date(2021, 1, 1)] * 4,
            "registration_date": [date(2023, 1, 1), None, None, None],
        },
        schema={"application_number": pl.Utf8, "application_year": pl.Int32,
                "law_cd": pl.Utf8, "application_date": pl.Date,
                "publication_number": pl.Utf8, "publication_date": pl.Date,
                "registration_date": pl.Date},
    ))
    _write(settings, "applicants", pl.DataFrame({
        "application_number": ["A1", "A2", "A3", "A3", "A4"],
        "application_year": [2020] * 5,
        "law_cd": ["1"] * 5,
        "seq": [1, 1, 1, 2, 1],
        "applicant_id": ["000000001", "000000001", "000000002", "000000003", None],
        "applicant_name": [
            "日東電工株式会社",          # 現社名
            "日東電気工業株式会社",      # 旧社名（識別番号は同じ）
            "住友化学株式会社",
            "住友化学園芸株式会社",
            "無関係株式会社",
        ],
    }))
    _write(settings, "classifications", pl.DataFrame({
        "application_number": ["A1", "A2"],
        "application_year": [2020, 2020],
        "law_cd": ["1", "1"],
        "scheme": ["ipc", "ipc"],
        "code": ["C09J7/00", "C09J7/00"],
        "kind": ["unexamined", "unexamined"],
        "is_primary": [True, True],
    }))
    _write(settings, "inventors", pl.DataFrame({
        "application_number": ["A1"],
        "application_year": [2020],
        "law_cd": ["1"],
        "seq": [1],
        "inventor_name": ["発明 太郎"],
    }))
    d = sch.table_dir(settings.ssd_work, "applicant_master")
    d.mkdir(parents=True, exist_ok=True)
    pl.DataFrame({
        "applicant_id": ["000000001", "000000002"],
        "applicant_name": ["日東電工株式会社", "住友化学株式会社"],
        "applicant_name_en": ["NITTO DENKO CORPORATION", "SUMITOMO CHEMICAL CO LTD"],
        "applicant_kana": ["ニットウデンコウ", "スミトモカガク"],
        "integrated_applicant_id": [None, None],
        "corporate_number": [None, None],
    }, schema={"applicant_id": pl.Utf8, "applicant_name": pl.Utf8,
               "applicant_name_en": pl.Utf8, "applicant_kana": pl.Utf8,
               "integrated_applicant_id": pl.Utf8, "corporate_number": pl.Utf8},
    ).write_parquet(d / "data.parquet")
    return settings


def test_index_counts_applications_per_name(master: Settings):
    idx = ai.load(master, verbose=False)
    row = idx.df.filter(pl.col("applicant_name") == "日東電工株式会社").to_dicts()[0]
    assert row["n_apps"] == 1
    assert row["applicant_id"] == "000000001"


def test_english_name_matches_via_applicant_master(master: Settings):
    """索引に別名が入っていないと `nitto denko` で1件も当たらない。

    旧社名（日東電気工業）も当たるのが**正しい**。識別番号が同じなので、
    申請人マスタの英語名がその名前の別名としても効いている。
    """
    idx = ai.load(master, verbose=False)
    assert sorted(idx.names("「nitto denko」")) == \
        sorted(["日東電工株式会社", "日東電気工業株式会社"])


def test_kana_matches(master: Settings):
    idx = ai.load(master, verbose=False)
    assert "住友化学株式会社" in idx.names("スミトモカガク")


def test_id_gathers_old_and_new_company_names(master: Settings):
    """識別番号は社名変更をまたぐ。`id:` が名寄せの一番確かな手段。"""
    idx = ai.load(master, verbose=False)
    assert sorted(idx.names("id:000000001")) == \
        sorted(["日東電工株式会社", "日東電気工業株式会社"])


def test_exact_excludes_subsidiary(master: Settings):
    idx = ai.load(master, verbose=False)
    assert sorted(idx.names("住友化学")) == \
        sorted(["住友化学株式会社", "住友化学園芸株式会社"])
    assert idx.names("=住友化学") == ["住友化学株式会社"]
    assert idx.names("住友化学 -園芸") == ["住友化学株式会社"]


def test_index_is_rebuilt_when_master_is_newer(master: Settings):
    """週次データを足したのに古い索引を使う、が一番こわい。"""
    ai.load(master, verbose=False)
    cached = ai.index_dir(master) / ai.INDEX_NAME
    assert cached.exists()
    before = ai.load(master, verbose=False).height

    _write(master, "applicants", pl.DataFrame({
        "application_number": ["B1"], "application_year": [2021], "law_cd": ["1"],
        "seq": [1], "applicant_id": ["000000009"], "applicant_name": ["新入り株式会社"],
    }), part="2021")
    after = ai.load(master, verbose=False)
    assert after.height == before + 1, "マスターを足したのに索引が更新されていない"
    assert after.names("新入り") == ["新入り株式会社"]


# --- グループ会社の提案 -----------------------------------------------------

def test_group_candidates_finds_the_subsidiary_by_name_prefix(master: Settings):
    idx = ai.load(master, verbose=False)
    cand = idx.group_candidates(idx.names("=住友化学"))
    got = dict(zip(cand.get_column("applicant_name"), cand.get_column("reason")))
    assert "住友化学園芸株式会社" in got
    assert "住友化学" in got["住友化学園芸株式会社"]


def test_group_candidates_finds_the_old_name_by_id(master: Settings):
    """`=日東電工` で引くと旧社名（日東電気工業）は当たらない。候補として出す。"""
    idx = ai.load(master, verbose=False)
    cand = idx.group_candidates(["日東電工株式会社"])
    got = dict(zip(cand.get_column("applicant_name"), cand.get_column("reason")))
    assert got.get("日東電気工業株式会社") == "同じ識別番号"


def test_group_candidates_never_repeats_what_is_already_matched(master: Settings):
    idx = ai.load(master, verbose=False)
    names = idx.names("住友化学")
    cand = idx.group_candidates(names)
    assert not set(cand.get_column("applicant_name")) & set(names)


def test_group_candidates_is_empty_for_an_unmatched_seed(master: Settings):
    idx = ai.load(master, verbose=False)
    assert idx.group_candidates([]).height == 0
    assert idx.group_candidates(["どこにも無い株式会社"]).height == 0


@pytest.mark.parametrize("norm,stems", [
    ("トヨタ自動車", ["トヨタ自動車", "トヨタ"]),      # 先頭カタカナは短い方も試す
    ("パナソニックホールディングス", ["パナソニック"]),  # 持株会社語は落とす
    ("ソニーグループ", ["ソニー"]),
    ("富士フイルム", ["富士フイルム"]),               # 漢字は削らない（富士通を巻き込む）
    ("東レ", ["東レ"]),
])
def test_stems(norm: str, stems: list[str]):
    assert ai._stems(norm) == stems


def test_a_too_broad_prefix_is_not_used(master: Settings, monkeypatch):
    """『日本』のような接頭辞で数千名を候補に出さない。"""
    idx = ai.load(master, verbose=False)
    monkeypatch.setattr(ai, "_STEM_MAX_HITS", 1)
    cand = idx.group_candidates(["住友化学株式会社"])
    assert "住友化学園芸株式会社" not in list(cand.get_column("applicant_name"))


# --- 検索式 → 横持ちフレーム ------------------------------------------------

def test_frame_from_search_matches_the_contract(master: Settings):
    idx = ai.load(master, verbose=False)
    pairs = [(n, "q1") for n in idx.names("id:000000001")]
    pairs += [(n, "q2") for n in idx.names("=住友化学")]
    frame = views.build_company_frame_for_names(
        master, pairs, {"q1": "日東電工", "q2": "住友化学"})

    assert list(frame.columns) == views.COMPANY_FRAME_COLUMNS, "列構成が契約とズレている"
    assert frame.schema == views.COMPANY_FRAME_SCHEMA, "型が契約とズレている"
    assert sorted(frame.get_column("company_id").to_list()) == ["q1", "q1", "q2"]
    nitto = frame.filter(pl.col("application_number") == "A1").to_dicts()[0]
    assert nitto["company_name"] == "日東電工"
    assert nitto["ipc_primary"] == "C09J7/00"
    assert nitto["applicant_count"] == 1
    assert nitto["inventor_count"] == 1
    # 共同出願（住友化学＋住友化学園芸）は2者
    sumitomo = frame.filter(pl.col("application_number") == "A3").to_dicts()[0]
    assert sumitomo["applicant_count"] == 2 and sumitomo["is_joint"] is True


def test_one_name_can_belong_to_two_series(master: Settings):
    """式が重なったら、その出願は系列ごとに1行ずつ出る（グラフの系列として正しい）。"""
    frame = views.build_company_frame_for_names(
        master, [("日東電工株式会社", "q1"), ("日東電工株式会社", "q2")],
        {"q1": "A", "q2": "B"})
    assert sorted(frame.get_column("company_id").to_list()) == ["q1", "q2"]


def test_no_match_returns_empty_frame_not_an_error(master: Settings):
    frame = views.build_company_frame_for_names(master, [], {"q1": "空"})
    assert frame.height == 0
    assert list(frame.columns) == views.COMPANY_FRAME_COLUMNS
