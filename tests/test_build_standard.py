"""標準データ取り込み（`build_standard`）のテスト。

本番の相手は 377,038,283行・展開30.5GB の
`01/upd_pmab_gr_appl_case_biblog.tsv` で、**流し終えてから気づく壊れ方**しかしない。
合成tar.gzで確かめるのは、実データでは検証コストが高すぎるもの:

- 同一出願の行が**離れて置かれていても**結合できる（実測: 出願の8.71%が分断、
  最大2,260,636行の間隔。逐次グループ化だとここで静かに欠ける）
- 名前の解決経路が2つある（識別番号→03マスタ / 識別番号なし→ae行）
- ae行は**出願番号ごと**に引く（対応番号 '0001' は全出願に存在する）
- 実列の無い記事（at/ga）を捨てる
- law_cd・app_num の欠けた行を入れない

ヘッダは実データの55列そのまま（`data/inventory/pmab_gr_probe.json` 実測）。
列名を1つ書き間違えると本番で静かに全部 null になるので、ここで固定する。
"""
from __future__ import annotations

import dataclasses
import io
import tarfile
from datetime import date
from pathlib import Path

import polars as pl
import pytest

from patentpipe import build_standard as bs
from patentpipe import schema as sch
from patentpipe.build_master import _year_from_app_number
from patentpipe.config import Settings

# 実データの55列（先頭4列がキー）
HEADER = [
    "law_cd", "app_num", "article_id", "repeat_num",
    "abpp_pri_app_num", "abpp_pri_claim_dt", "abpp_pri_cntry_cd",
    "abip_intnl_pri_law_cd", "abip_intnl_pri_app_num", "abip_intl_app_num",
    "abip_claim_dt",
    "abna_newapp_app_typ", "abna_newapp_law_cd", "abna_newapp_app_num",
    "abaa_appl_atty_class", "abaa_appl_atty_id", "abaa_change_num", "abaa_req_typ",
    "abaa_nationality_cd", "abaa_pref_cd", "abaa_rep_appl_id", "abaa_above_appl_cnt",
    "abaa_atty_other_cnt", "abaa_atty_typ_cd", "abaa_atty_qualify_cd",
    "abaa_crrspnd_num",
    "abii_inventor_name", "abii_inventor_addr",
    "abti_trust_typ", "abti_nationality_cd", "abti_name", "abti_addr",
    "abds_design_state_cd", "abds_regional_patent_mk",
    "abli_later_pri_law_cd", "abli_later_pri_app_num", "abli_later_pri_app_dt",
    "abdp_mcrb_dpst_instt_id", "abdp_mcrb_dpst_num",
    "abnl_novelty_lack_art_cd", "abnl_novelty_lack_content",
    "abae_crrspnd_num", "abae_appl_atty_addr", "abae_appl_atty_name",
    "abct_clmt_atty_class", "abct_clmt_atty_id", "abct_change_num", "abct_req_typ",
    "abct_pref_cd", "abct_rep_clmt_id", "abct_atty_typ_cd", "abct_crrspnd_num",
    "aban_crrspnd_num", "aban_clmt_atty_addr", "aban_clmt_atty_name",
]

MEMBER = bs.BIBLOG[1]


def _row(**values: str) -> str:
    unknown = set(values) - set(HEADER)
    assert not unknown, f"実データに無い列名: {unknown}"
    return "\t".join(values.get(c, "") for c in HEADER)


def _make_archive(path: Path, rows: list[str]) -> None:
    text = "\t".join(HEADER) + "\n" + "\n".join(rows) + "\n"
    data = text.encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(path, "w:gz") as t:
        info = tarfile.TarInfo(name=MEMBER)
        info.size = len(data)
        t.addfile(info, io.BytesIO(data))


@pytest.fixture()
def settings(tmp_path: Path) -> Settings:
    base = Settings.load()
    return dataclasses.replace(base, ssd_work=tmp_path / "work", output=tmp_path / "out")


def _write_applicant_master(settings: Settings, rows: list[dict]) -> None:
    """03 申請人登録マスタ（名前の主経路）を用意する。"""
    tbl = sch.get("applicant_master")
    want = {c.name: c.dtype for c in tbl.columns}
    df = pl.DataFrame(rows, infer_schema_length=None)
    for col, dtype in want.items():
        if col not in df.columns:
            df = df.with_columns(pl.lit(None, dtype=dtype).alias(col))
        else:
            df = df.with_columns(pl.col(col).cast(dtype, strict=False))
    d = sch.table_dir(settings.ssd_work, "applicant_master")
    d.mkdir(parents=True, exist_ok=True)
    df.select(list(want)).write_parquet(d / "data.parquet")


def _staged(settings: Settings, table: str) -> pl.DataFrame:
    d = bs.staging_dir(settings) / table
    files = sorted(d.rglob("*.parquet")) if d.exists() else []
    if not files:
        return pl.DataFrame()
    return pl.concat([pl.read_parquet(f) for f in files], how="vertical_relaxed")


# --- 合成データ -------------------------------------------------------------
# 出願 2001000001: aa（識別番号あり=A社 / 識別番号なし=対応番号0001）と
#                  ae・ii・pp・ds・na を**ファイルの端と端に分けて**置く。
#                  途中に無関係な出願・記事を大量に挟み、`PART_ROWS` を小さくして
#                  「別のParquet断片に落ちる」状況を作る（＝実データの分断の再現）。
SPLIT_APP = "2001000001"
OTHER_APP = "2005000002"


def _rows_for_split_case() -> list[str]:
    head = [
        # 識別番号あり → 03マスタから名前を引く（対応番号は 0000＝ae参照なし）
        _row(law_cd="1", app_num=SPLIT_APP, article_id="aa", repeat_num="1",
             abaa_appl_atty_class="1", abaa_appl_atty_id="000000601",
             # 01610 代表出願人識別: 1=代表出願人 / 0=代表出願人以外
             abaa_crrspnd_num="0000", abaa_rep_appl_id="1"),
        # 識別番号なし → 同じ出願の ae(0001) から名前を引く
        _row(law_cd="1", app_num=SPLIT_APP, article_id="aa", repeat_num="2",
             abaa_appl_atty_class="1", abaa_crrspnd_num="0001",
             abaa_rep_appl_id="0"),
        # 代理人（識別番号あり）
        _row(law_cd="1", app_num=SPLIT_APP, article_id="aa", repeat_num="3",
             abaa_appl_atty_class="2", abaa_appl_atty_id="000006552",
             abaa_crrspnd_num="0000", abaa_rep_appl_id="0"),
        # 実列の無い記事。捨てられること
        _row(law_cd="1", app_num=SPLIT_APP, article_id="at", repeat_num="1"),
        _row(law_cd="1", app_num=SPLIT_APP, article_id="ga", repeat_num="1"),
    ]

    # ★別の出願の ae。対応番号は同じ '0001'。出願番号を見ないで結合すると
    #   こちらの名前が 2001000001 の出願人に付いてしまう
    decoy = [
        _row(law_cd="1", app_num=OTHER_APP, article_id="ae", repeat_num="1",
             abae_crrspnd_num="0001", abae_appl_atty_name="ニセ 名前",
             abae_appl_atty_addr="（省略）"),
        _row(law_cd="1", app_num=OTHER_APP, article_id="aa", repeat_num="1",
             abaa_appl_atty_class="1", abaa_crrspnd_num="0001",
             abaa_rep_appl_id="0"),
    ]

    # 間に挟む無関係な行（別出願の発明者）。断片を跨がせるための「距離」
    filler = [
        _row(law_cd="1", app_num=f"20030{i:05d}", article_id="ii", repeat_num="1",
             abii_inventor_name=f"詰め物 {i}", abii_inventor_addr="（省略）")
        for i in range(40)
    ]

    tail = [
        # ★ここが本題。同じ出願の続きが、ずっと後ろに再登場する
        _row(law_cd="1", app_num=SPLIT_APP, article_id="ae", repeat_num="1",
             abae_crrspnd_num="0001", abae_appl_atty_name="個人 太郎",
             abae_appl_atty_addr="東京都千代田区"),
        _row(law_cd="1", app_num=SPLIT_APP, article_id="ii", repeat_num="1",
             abii_inventor_name="発明 一郎", abii_inventor_addr="大阪府"),
        _row(law_cd="1", app_num=SPLIT_APP, article_id="ii", repeat_num="2",
             abii_inventor_name="発明 二郎", abii_inventor_addr="（省略）"),
        _row(law_cd="1", app_num=SPLIT_APP, article_id="pp", repeat_num="1",
             abpp_pri_cntry_cd="US", abpp_pri_app_num="60/123456",
             abpp_pri_claim_dt="20000401"),
        _row(law_cd="1", app_num=SPLIT_APP, article_id="ds", repeat_num="2",
             abds_design_state_cd="GB"),
        _row(law_cd="1", app_num=SPLIT_APP, article_id="ds", repeat_num="1",
             abds_design_state_cd="JP"),
        _row(law_cd="1", app_num=SPLIT_APP, article_id="na", repeat_num="1",
             abna_newapp_app_typ="04", abna_newapp_law_cd="1",
             abna_newapp_app_num="2008121950"),
        # 実用新案。law_cd を既定値で埋めると特許を上書きする
        _row(law_cd="2", app_num="2001000001", article_id="ii", repeat_num="1",
             abii_inventor_name="実案 三郎"),
        # キーが欠けた行（捨てられること）
        _row(law_cd="", app_num="2009000009", article_id="ii", repeat_num="1",
             abii_inventor_name="法コード無し"),
        _row(law_cd="1", app_num="", article_id="ii", repeat_num="1",
             abii_inventor_name="出願番号無し"),
    ]
    return [*head, *decoy, *filler, *tail]


@pytest.fixture()
def built(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Settings:
    """合成tar.gzを作って取り込みを通す（断片が跨るよう小さく刻む）。"""
    # ★1ファイル3行・1チャンク1ファイル。同一出願の aa と ae が別断片・別チャンクに
    #   落ちる状態を強制する（本番の「8.71%の分断」に相当）
    monkeypatch.setattr(bs, "PART_ROWS", 3)
    monkeypatch.setattr(bs, "CHUNK_PARTS", 1)

    _make_archive(settings.ssd_work / "raw" / "standard_data" / "01.tar.gz",
                  _rows_for_split_case())
    _write_applicant_master(settings, [
        {"applicant_id": "000000601", "applicant_name": "三菱電機株式会社"},
        {"applicant_id": "000006552", "applicant_name": "特許事務所いろは"},
    ])
    bs.build_biblog(settings)
    return settings


# --- テスト -----------------------------------------------------------------

def test_split_application_is_joined_across_fragments(built: Settings):
    """★本題。離れて置かれた aa と ae・ii が同じ出願として揃うこと。

    逐次グループ化だと ae が別セグメントに居る出願（実測5%）で名前が落ちる。
    """
    aa_parts = sorted((bs.std_root(built) / "aa").glob("*.parquet"))
    ae_parts = sorted((bs.std_root(built) / "ae").glob("*.parquet"))
    assert len(aa_parts) >= 2, "断片が1本では分断のテストにならない"
    assert aa_parts and ae_parts

    appl = _staged(built, "applicants").filter(
        pl.col("application_number") == SPLIT_APP)
    assert sorted(appl["seq"].to_list()) == [1, 2]
    assert appl.filter(pl.col("seq") == 2)["applicant_name"].item() == "個人 太郎"

    inv = _staged(built, "inventors").filter(
        (pl.col("application_number") == SPLIT_APP) & (pl.col("law_cd") == "1"))
    assert sorted(inv["inventor_name"].to_list()) == ["発明 一郎", "発明 二郎"]


def test_applicant_with_id_gets_its_name_from_applicant_master(built: Settings):
    """識別番号ありは 03 申請人登録マスタが名前の供給元（aa行の93-97%）。"""
    appl = _staged(built, "applicants").filter(
        (pl.col("application_number") == SPLIT_APP) & (pl.col("seq") == 1))
    assert appl["applicant_id"].item() == "000000601"
    assert appl["applicant_name"].item() == "三菱電機株式会社"
    # 代表フラグ（コード表01610）。'1' だけが代表、'0' は代表以外
    assert appl["is_representative"].item() is True
    assert _staged(built, "applicants").filter(
        pl.col("seq") == 2)["is_representative"].to_list() == [False]

    # 代理人側も同じ経路で名前が付く
    agent = _staged(built, "agents").filter(
        pl.col("application_number") == SPLIT_APP)
    assert agent["agent_id"].to_list() == ["000006552"]
    assert agent["agent_name"].to_list() == ["特許事務所いろは"]
    assert agent["seq"].to_list() == [3]


def test_applicant_without_id_uses_the_ae_row_of_the_same_application(built: Settings):
    """★対応番号は出願内の連番。出願番号を見ないと他人の名前が付く。"""
    appl = _staged(built, "applicants")
    mine = appl.filter((pl.col("application_number") == SPLIT_APP)
                       & (pl.col("seq") == 2))
    assert mine["applicant_id"].item() is None
    assert mine["applicant_name"].item() == "個人 太郎"

    # 同じ対応番号 '0001' を持つ別出願の ae を拾っていないこと。
    # 出願番号を落として結合すると、この2出願は互いの名前を取り合う（2行×2名に増える）
    assert appl.height == 3
    other = appl.filter(pl.col("application_number") == OTHER_APP)
    assert other["applicant_name"].to_list() == ["ニセ 名前"]


def test_articles_without_real_columns_are_skipped(built: Settings):
    """`at`・`ga` は実列が空。振り分けの時点で捨てる（全行の13.5%）。"""
    for article in ("at", "ga"):
        assert not (bs.std_root(built) / article).exists()
    for article in ("aa", "ae", "ii", "pp", "ds", "na"):
        assert list((bs.std_root(built) / article).glob("*.parquet"))


def test_rows_without_law_or_application_number_are_dropped(built: Settings):
    """law_cd を既定値で埋めない・出願番号の無い行を入れない。"""
    inv = _staged(built, "inventors")
    names = inv["inventor_name"].to_list()
    assert "法コード無し" not in names
    assert "出願番号無し" not in names

    # 同じ出願番号でも四法が違えば別行として残る（"1" で潰さない）
    laws = inv.filter(pl.col("application_number") == SPLIT_APP)["law_cd"].to_list()
    assert sorted(set(laws)) == ["1", "2"]


def test_priorities_and_dates(built: Settings):
    pri = _staged(built, "priorities").filter(
        pl.col("application_number") == SPLIT_APP)
    assert pri.height == 1
    assert pri["priority_kind"].item() == "paris"
    assert pri["priority_country"].item() == "US"
    assert pri["priority_number"].item() == "60/123456"
    assert pri["priority_date"].item() == date(2000, 4, 1)


def test_designated_states_and_parent_application_go_to_their_own_files(built: Settings):
    """`applications` は1出願1行。ここで書くと背骨を上書きするので別ファイルに出す。"""
    assert not (bs.staging_dir(built) / "applications").exists()

    ds = pl.read_parquet(bs.std_root(built) / "designated_states.parquet")
    row = ds.filter(pl.col("application_number") == SPLIT_APP)
    # repeat_num の順（1=JP, 2=GB）。ファイル上の並びとは逆になっている
    assert row["designated_states"].to_list() == [["JP", "GB"]]
    assert row["application_year"].item() == 2001

    na = pl.read_parquet(bs.std_root(built) / "parent_application.parquet")
    assert na["application_number"].to_list() == [SPLIT_APP]
    assert na["newapp_application_number"].to_list() == ["2008121950"]


def test_staged_rows_carry_the_snapshot_and_source(built: Settings):
    """`ingested_at` が統合の勝ち負けを決める。欠けると整理標準化に負ける。"""
    from patentpipe.build_master import COL_IMAGE

    for table in ("applicants", "agents", "inventors", "priorities"):
        df = _staged(built, table)
        assert df.height, table
        cols = [c.name for c in sch.get(table).columns]
        assert df.columns == [*cols, COL_IMAGE], table
        assert df["ingested_at"].unique().to_list() == [bs.SNAPSHOT_DATE]
        assert df["source"].unique().to_list() == ["std:01"]
        assert df[COL_IMAGE].unique().to_list() == ["std"]
        assert df["application_year"].to_list() == [
            _year_from_app_number(a) for a in df["application_number"]]


def test_omitted_address_literal_becomes_null(built: Settings):
    """住所欄の「（省略）」をそのまま入れると、その住所の発明者が大量に出来る。"""
    inv = _staged(built, "inventors").filter(
        pl.col("inventor_name") == "発明 二郎")
    assert inv["inventor_addr"].item() is None
    assert _staged(built, "inventors").filter(
        pl.col("inventor_name") == "発明 一郎")["inventor_addr"].item() == "大阪府"


def test_year_expression_matches_the_shared_helper():
    """出願年はベクトル式で出している。本家 `_year_from_app_number` と意味を揃える。"""
    samples = ["1973032882", "1980500121", "2026123456", "0001000001",
               "9999000001", " 2001000001 ", "20010000011", "123", "", None]
    got = (pl.DataFrame({"application_number": samples}, schema={"application_number": pl.Utf8})
             .with_columns(bs._year_expr())["application_year"].to_list())
    assert got == [_year_from_app_number(s) for s in samples]


def test_applicant_master_is_required_before_the_30gb_pass(settings: Settings):
    """台帳が無いまま数時間流すと、名前の9割が null の断片が出来上がる。"""
    _make_archive(settings.ssd_work / "raw" / "standard_data" / "01.tar.gz",
                  _rows_for_split_case())
    with pytest.raises(FileNotFoundError, match="applicant_master"):
        bs.build_biblog(settings)
    # 台帳が無いなら第1段（解凍30.5GB）にも入らないこと
    assert not bs.std_root(settings).exists()


def test_unknown_applicant_id_is_treated_as_missing(settings: Settings,
                                                    monkeypatch: pytest.MonkeyPatch):
    """'FFFFFFFFF' は「ID不明」の特記値（コード表01520）。IDとして残さない。"""
    monkeypatch.setattr(bs, "PART_ROWS", 3)
    monkeypatch.setattr(bs, "CHUNK_PARTS", 1)
    _make_archive(settings.ssd_work / "raw" / "standard_data" / "01.tar.gz", [
        _row(law_cd="1", app_num="2010000001", article_id="aa", repeat_num="1",
             abaa_appl_atty_class="1", abaa_appl_atty_id="FFFFFFFFF",
             abaa_crrspnd_num="0000", abaa_rep_appl_id="0"),
    ])
    _write_applicant_master(settings, [
        {"applicant_id": "FFFFFFFFF", "applicant_name": "不明"},
    ])
    bs.build_biblog(settings)
    appl = _staged(settings, "applicants")
    assert appl["applicant_id"].to_list() == [None]
    assert appl["applicant_name"].to_list() == [None]


def test_duplicate_ae_rows_do_not_multiply_applicants(settings: Settings,
                                                      monkeypatch: pytest.MonkeyPatch):
    """同じ対応番号の ae が2行あっても出願人を増やさない。

    結合で行が増えると共同出願者数が水増しされ、指標が静かに狂う。
    """
    monkeypatch.setattr(bs, "PART_ROWS", 3)
    monkeypatch.setattr(bs, "CHUNK_PARTS", 1)
    _make_archive(settings.ssd_work / "raw" / "standard_data" / "01.tar.gz", [
        _row(law_cd="1", app_num="2011000001", article_id="aa", repeat_num="1",
             abaa_appl_atty_class="1", abaa_crrspnd_num="0001",
             abaa_rep_appl_id="0"),
        _row(law_cd="1", app_num="2011000001", article_id="ae", repeat_num="1",
             abae_crrspnd_num="0001", abae_appl_atty_name="先 に来た"),
        _row(law_cd="1", app_num="2011000001", article_id="ae", repeat_num="2",
             abae_crrspnd_num="0001", abae_appl_atty_name="後 に来た"),
    ])
    _write_applicant_master(settings, [{"applicant_id": "000000601",
                                        "applicant_name": "三菱電機株式会社"}])
    bs.build_biblog(settings)
    appl = _staged(settings, "applicants")
    assert appl.height == 1
    # 採用は repeat_num の小さい方（実行ごとに変わらない）
    assert appl["applicant_name"].item() == "先 に来た"


def test_reuse_routed_skips_the_decompression_pass(built: Settings,
                                                   monkeypatch: pytest.MonkeyPatch):
    """第1段は本番で数時間。結合だけやり直せること（やり直しのたびに解凍しない）。"""
    def _boom(*a, **k):
        raise AssertionError("再解凍してはいけない")

    monkeypatch.setattr(bs, "_route_articles", _boom)
    monkeypatch.setattr(bs, "CHUNK_PARTS", 1)
    n = bs.build_biblog(built, reuse_routed=True)
    assert n > 0
    assert _staged(built, "applicants").height == 3
