"""07 サーチマスタ / 06 送付済IPC → classifications 追記のテスト。

本番の相手は 07 が展開約20GB・495M行、06 が61.9M行で、
**流し終えてから気づく壊れ方**しかしない。合成tar.gzで確かめるのは:

- 版コードの剥がし方（'4C22B   9/18' → version '4' / code 'C22B9/18'。
  英字始まりは版無しとみなして剥がさない）
- isn → 出願番号（四法1桁+10桁）の橋渡しと、削除済み・キー欠けの除外
- 06 の doc_key_num は 11桁数字だけを採る（公報番号キーの行は出願に届かない）
- first_class_flg F/L → is_primary（F と L の重複は「どこかで筆頭なら筆頭」）
- ★マスターへの追記は**新ファイル**で、既存 data.parquet を1バイトも変えない。
  同じ主キーの行は anti-join で落ちる

ヘッダは実データそのまま（`data/inventory/standard_data_map.csv` 実測）。
"""
from __future__ import annotations

import dataclasses
import io
import tarfile
from pathlib import Path

import polars as pl
import pytest

from patentpipe import build_standard as bs
from patentpipe import schema as sch
from patentpipe.config import Settings

# 実データの列名（standard_data_map.csv 実測）
MSTR_HEADER = ["del_flg", "isn", "app_num", "rep_doc_num_pub_exam_pub_num",
               "doc_num", "doc_typ", "app_dt", "well_known_dt", "invent_title"]
IPC_HEADER = ["isn", "rep_doc_num_pub_exam_pub_num", "repeat_num", "ipc",
              "id_sign", "separate_vol_class_sign"]
FTERM_HEADER = ["isn", "rep_doc_num_pub_exam_pub_num", "repeat_num", "f_term"]
DSPTCH_HEADER = ["del_flg", "doc_key_num", "ipc_pub_dt", "class_class", "ipc",
                 "first_class_flg", "invent_add_flg", "class_assgn_dt",
                 "class_assgn_office", "assgn_cause", "assgn_method",
                 "updt_dt", "dsptch_dt", "del_dt"]


def _tsv(header: list[str], rows: list[dict]) -> bytes:
    lines = ["\t".join(header)]
    for r in rows:
        unknown = set(r) - set(header)
        assert not unknown, f"実データに無い列名: {unknown}"
        lines.append("\t".join(r.get(c, "") for c in header))
    return ("\n".join(lines) + "\n").encode("utf-8")


def _make_archive(path: Path, members: dict[str, bytes]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(path, "w:gz") as t:
        for name, data in members.items():
            info = tarfile.TarInfo(name=name)
            info.size = len(data)
            t.addfile(info, io.BytesIO(data))


@pytest.fixture()
def settings(tmp_path: Path) -> Settings:
    base = Settings.load()
    return dataclasses.replace(base, ssd_work=tmp_path / "work", output=tmp_path / "out")


def _master_dir(settings: Settings, year: str) -> Path:
    return sch.table_dir(settings.ssd_work, "classifications") / f"application_year={year}"


def _write_existing_master(settings: Settings, year: str, rows: list[dict]) -> Path:
    """既存の本体パーティション（触ってはいけないファイル）を用意する。"""
    tbl = sch.get("classifications")
    want = {c.name: c.dtype for c in tbl.columns}
    df = pl.DataFrame(rows, infer_schema_length=None)
    for col, dtype in want.items():
        if col not in df.columns:
            df = df.with_columns(pl.lit(None, dtype=dtype).alias(col))
        else:
            df = df.with_columns(pl.col(col).cast(dtype, strict=False))
    d = _master_dir(settings, year)
    d.mkdir(parents=True, exist_ok=True)
    p = d / "data.parquet"
    df.select(list(want)).write_parquet(p)
    return p


# --- 07 サーチマスタ ---------------------------------------------------------

@pytest.fixture()
def built07(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Settings:
    monkeypatch.setattr(bs, "PART_ROWS", 3)
    monkeypatch.setattr(bs, "CHUNK_PARTS", 1)

    mstr = _tsv(MSTR_HEADER, [
        {"del_flg": "0", "isn": "0000000005", "app_num": "12021000001"},   # 特許 2021年
        {"del_flg": "0", "isn": "0000000006", "app_num": "22005000002"},   # 実用新案
        {"del_flg": "1", "isn": "0000000007", "app_num": "12021000003"},   # 削除済み
        {"del_flg": "0", "isn": "0000000008", "app_num": ""},              # 出願番号なし
    ])
    ipc = _tsv(IPC_HEADER, [
        # 版コード'4' + 空白詰め。剥がして 'C22B9/18' になる
        {"isn": "0000000005", "repeat_num": "1", "ipc": "4C22B   9/18"},
        # 同じコードの分冊識別記号違い（剥がすと同一 → 1行に潰れる）
        {"isn": "0000000005", "repeat_num": "2", "ipc": "4C22B   9/18",
         "separate_vol_class_sign": "B"},
        # ★既存 data.parquet と同じ主キーになる行（anti-join で落ちる）
        {"isn": "0000000005", "repeat_num": "3", "ipc": "5H05B   7/20"},
        # 英字始まり＝版コード無し。そのまま空白だけ剥がす
        {"isn": "0000000006", "repeat_num": "1", "ipc": "G02B  5/30"},
        {"isn": "0000000005", "repeat_num": "4", "ipc": ""},               # 分類欄が空
        {"isn": "0000000007", "repeat_num": "1", "ipc": "4A01B   1/00"},   # 削除済みisn
        {"isn": "9999999999", "repeat_num": "1", "ipc": "4A01B   1/00"},   # 対応するisnなし
    ])
    fterm = _tsv(FTERM_HEADER, [
        {"isn": "0000000005", "repeat_num": "1", "f_term": "5G064CA01"},
    ])
    _make_archive(settings.ssd_work / "raw" / "standard_data" / "07.tar.gz", {
        bs.SEARCH_MEMBERS["mstr"]: mstr,
        bs.SEARCH_MEMBERS["search_ipc"]: ipc,
        bs.SEARCH_MEMBERS["f_term"]: fterm,
    })
    _write_existing_master(settings, "2021", [{
        "application_number": "2021000001", "application_year": 2021, "law_cd": "1",
        "scheme": "ipc", "code": "H05B7/20", "kind": "search",
        "is_primary": False, "source": "seiri:searchm", "ingested_at": "2019-09-01",
    }])
    return settings


def test_search_ipc_version_code_is_stripped(built07: Settings):
    """★本題。版コード1桁と空白詰めを剥がし、既存マスターの形式に揃える。"""
    bs.build_search_classifications(built07)
    got = pl.read_parquet(_master_dir(built07, "2021") / "std07_search.parquet")
    ipc = got.filter(pl.col("scheme") == "ipc")
    # 'H05B7/20' は既存 data.parquet に居る（anti-join で落ちる）
    assert ipc["code"].to_list() == ["C22B9/18"]
    assert ipc["version"].to_list() == ["4"]
    assert ipc["kind"].to_list() == ["search"]
    assert ipc["source"].to_list() == ["std:07"]


def test_search_ipc_without_version_digit_is_kept_as_is(built07: Settings):
    """英字始まりは版無しとみなして剥がさない（空白だけ剥がす）。"""
    bs.build_search_classifications(built07)
    got = pl.read_parquet(_master_dir(built07, "2005") / "std07_search.parquet")
    assert got["code"].to_list() == ["G02B5/30"]
    assert got["version"].to_list() == [None]
    assert got["law_cd"].to_list() == ["2"]      # 実用新案。app_num 先頭1桁が四法


def test_fterm_goes_in_with_its_own_scheme(built07: Settings):
    bs.build_search_classifications(built07)
    got = pl.read_parquet(_master_dir(built07, "2021") / "std07_search.parquet")
    ft = got.filter(pl.col("scheme") == "fterm")
    assert ft["code"].to_list() == ["5G064CA01"]
    assert ft["kind"].to_list() == ["search"]
    assert ft["is_primary"].to_list() == [False]


def test_existing_master_files_are_not_touched(built07: Settings):
    """★絶対条件。既存 data.parquet は読むだけ（1バイトも変えない）。"""
    p = _master_dir(built07, "2021") / "data.parquet"
    before = p.read_bytes()
    bs.build_search_classifications(built07)
    assert p.read_bytes() == before
    # 追記は別ファイル。data.parquet と std07_search.parquet が並ぶ
    names = sorted(f.name for f in _master_dir(built07, "2021").glob("*.parquet"))
    assert names == ["data.parquet", "std07_search.parquet"]


def test_rerun_is_idempotent(built07: Settings):
    """再実行しても行が増えない（自分のファイルを作り直すだけ）。"""
    bs.build_search_classifications(built07)
    first = pl.read_parquet(_master_dir(built07, "2021") / "std07_search.parquet")
    n = bs.build_search_classifications(built07, reuse_staged=True)
    again = pl.read_parquet(_master_dir(built07, "2021") / "std07_search.parquet")
    assert n > 0
    assert again.sort(["scheme", "code"]).equals(first.sort(["scheme", "code"]))


def test_years_filter_limits_the_written_partitions(built07: Settings):
    """trial は1パーティションだけ書く（マスターへの最初の書き込みを小さく確かめる）。"""
    bs.build_search_classifications(built07, years={"2021"})
    assert (_master_dir(built07, "2021") / "std07_search.parquet").exists()
    assert not (_master_dir(built07, "2005") / "std07_search.parquet").exists()


def test_schema_matches_the_master_partition(built07: Settings):
    """列名・順序・型が本体と一致しないと `views._scan` の一括読みが落ちる。"""
    bs.build_search_classifications(built07)
    tbl = sch.get("classifications")
    got = pl.read_parquet(_master_dir(built07, "2021") / "std07_search.parquet")
    assert got.columns == [c.name for c in tbl.columns]
    assert got.schema == pl.Schema(tbl.polars_schema())


# --- 06 送付済IPC -------------------------------------------------------------

@pytest.fixture()
def built06(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Settings:
    monkeypatch.setattr(bs, "PART_ROWS", 3)
    dsptch = _tsv(DSPTCH_HEADER, [
        # 同じコードが F と L の両方で来る → 1行に潰れ、is_primary は True が勝つ
        {"del_flg": "0", "doc_key_num": "12020000001", "ipc_pub_dt": "20060101",
         "ipc": "C09K  11/08", "first_class_flg": "L"},
        {"del_flg": "0", "doc_key_num": "12020000001", "ipc_pub_dt": "20060101",
         "ipc": "C09K  11/08", "first_class_flg": "F"},
        {"del_flg": "0", "doc_key_num": "12020000001", "ipc_pub_dt": "20060101",
         "ipc": "B29B   9/00", "first_class_flg": "L"},
        # 公報番号キー（出願番号が空の案件）。出願に紐づけられないので捨てる
        {"del_flg": "0", "doc_key_num": "JPB355025493", "ipc_pub_dt": "20060101",
         "ipc": "C12N   9/98", "first_class_flg": "F"},
        {"del_flg": "1", "doc_key_num": "12020000009", "ipc_pub_dt": "20060101",
         "ipc": "A01B   1/00", "first_class_flg": "F"},     # 削除済み
    ])
    _make_archive(settings.ssd_work / "raw" / "standard_data" / "06.tar.gz",
                  {bs.DSPTCH_IPC[1]: dsptch})
    return settings


def test_dispatched_ipc_first_class_flag_becomes_is_primary(built06: Settings):
    bs.build_dispatched_ipc(built06)
    got = (pl.read_parquet(_master_dir(built06, "2020") / "std06_dsptch.parquet")
             .sort("code"))
    assert got["code"].to_list() == ["B29B9/00", "C09K11/08"]
    assert got["is_primary"].to_list() == [False, True]     # F/L 重複は F が勝つ
    assert got["kind"].to_list() == ["dispatched", "dispatched"]
    assert got["source"].to_list() == ["std:06", "std:06"]
    assert got["version"].to_list() == ["20060101", "20060101"]
    assert got["application_number"].to_list() == ["2020000001", "2020000001"]


def test_dispatched_ipc_drops_publication_keyed_and_deleted_rows(built06: Settings):
    bs.build_dispatched_ipc(built06)
    all_files = list(sch.table_dir(built06.ssd_work, "classifications").rglob("*.parquet"))
    got = pl.concat([pl.read_parquet(f) for f in all_files], how="vertical_relaxed")
    assert "C12N9/98" not in got["code"].to_list()   # 公報番号キー
    assert "A01B1/00" not in got["code"].to_list()   # 削除済み
