"""staging 断片のファイル名が衝突しないことを確かめる。

## なぜ要るか
断片の名前に**入力を一意に表す情報が入っていない**と、後から書いたものが
前のものを黙って上書きする。実害:

- `std__{year}.parquet` に法コードが無く、実用新案(law=2)の書き出しが
  特許(law=1)を上書き。**特許1,600万件が消えた**。
  気づいたのは「5社とも2019年で切れている」という**分析結果の異常**からで、
  取り込みログにもテストにも何も出ていなかった

同じ形の事故を防ぐため、断片を書く経路それぞれについて
「入力が違えば名前も違う」ことを見る。
"""
from __future__ import annotations

import dataclasses
import re
from pathlib import Path

import polars as pl
import pytest

from patentpipe import build_master as bm
from patentpipe import schema as sch
from patentpipe.config import Settings


@pytest.fixture()
def settings(tmp_path: Path) -> Settings:
    return dataclasses.replace(Settings.load(), ssd_work=tmp_path / "work")


def _write_applications(settings: Settings, law: str, year: int) -> None:
    from patentpipe.build_standard import _write_applications

    lf = pl.LazyFrame({
        "application_number": [f"{year}00000{law}"],
        "law_cd": [law],
        "application_date": [None],
        "publication_number": [None],
        "publication_date": [None],
        "registration_number": [None],
        "registration_date": [None],
        "final_disposition": [None],
        "final_disposition_date": [None],
        "kind_of_application": [None],
        "invention_title": [f"law{law}の発明"],
        "claim_count": [None],
        "claim_count_registered": [None],
        "parent_application_number": [None],
    })
    _write_applications(settings, lf)


def test_patent_and_utility_model_fragments_do_not_collide(settings: Settings):
    """★特許と実用新案を同じ年に書いても、片方が消えないこと。

    これが壊れていたため、特許1,600万件が実用新案に上書きされた。
    """
    _write_applications(settings, "1", 2020)
    _write_applications(settings, "2", 2020)

    d = bm.staging_dir(settings) / "applications" / "year=2020"
    files = sorted(p.name for p in d.glob("*.parquet"))
    assert len(files) == 2, f"断片が上書きされている: {files}"

    got = pl.read_parquet(d / "*.parquet")
    assert sorted(got.get_column("law_cd").to_list()) == ["1", "2"], \
        "片方の法が消えている"


def test_fragment_name_carries_the_law(settings: Settings):
    """名前だけ見て、どの入力から来た断片か分かること。"""
    _write_applications(settings, "1", 2020)
    d = bm.staging_dir(settings) / "applications" / "year=2020"
    name = next(iter(d.glob("*.parquet"))).name
    assert re.search(r"law1", name), f"法コードが名前に無い: {name}"


def test_master_fragments_carry_the_image_name(settings: Settings):
    """整理標準化側は既にイメージ名で一意になっている（退行させない）。"""
    buf = bm.Buffer(settings=settings, image="P2001-25")
    buf.add({"applications": [{
        "application_number": "1", "application_year": 2020, "law_cd": "1",
        "ingested_at": "2002-03-27", bm.COL_IMAGE: "P2001-25",
    }]})
    buf.flush_all()
    d = bm.staging_dir(settings) / "applications" / "year=2020"
    name = next(iter(d.glob("*.parquet"))).name
    assert name.startswith("P2001-25__"), f"イメージ名が入っていない: {name}"
