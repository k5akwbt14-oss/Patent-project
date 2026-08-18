"""整理標準化パーサ（ISO直読み・マスタ別×2プロファイル）のテスト。

実イメージ（HDD必須・1本1.5GB）では回せないので、レコードの断片を直接パーサに
食わせて確かめる。実データとの突合は `scripts/verify_seiri_parser.py` が
`.ctg` カタログとの件数一致で見る（そちらがP3の受入テスト）。
"""
from __future__ import annotations

from datetime import date

import pytest

from patentpipe.config import load_field_map
from patentpipe.iso_reader import IsoMember
from patentpipe.parsers.seiri_iso import (
    SeiriIsoParser,
    SeiriRecordTagMismatch,
    parse_yyyymmdd,
    wrap_records,
)

# 実データから抜いた形。EUC-JPで渡す（原本と同じ条件にする）
SGML_RECORD = """
<fundamental-article-info>
  <filing-info><application-number>1973032882</application-number>
    <filing-date>19730322</filing-date><law>1</law>
    <kind-of-application>0002</kind-of-application></filing-info>
  <unexamined-publication-info>
    <unexamined-publication-number>1974120296</unexamined-publication-number>
    <unexamined-publication-date>19741116</unexamined-publication-date>
  </unexamined-publication-info>
  <registration-info><registration-number>0001120049</registration-number>
    <registration-date>19821028</registration-date></registration-info>
  <title-of-the-invention-info>放電加工装置</title-of-the-invention-info>
  <number-of-claim-info><number-of-claim-in-application>2</number-of-claim-in-application>
  </number-of-claim-info>
  <applicant-or-attorney-info>
    <applicant-info><name>三菱電機株式会社</name>
      <identification-number>000000601</identification-number></applicant-info>
    <applicant-info><name>識別番号なし株式会社</name></applicant-info>
  </applicant-or-attorney-info>
  <unexamined-publication-IPC-info><IPC>
    <IPC-section>B</IPC-section><IPC-class>23</IPC-class><IPC-subclass>P</IPC-subclass>
    <IPC-main-group>1</IPC-main-group><IPC-separator>/</IPC-separator>
    <IPC-sub-group>08</IPC-sub-group><IPC-classification>*</IPC-classification>
  </IPC></unexamined-publication-IPC-info>
</fundamental-article-info>
"""

XML_RECORD = """
<jp:infdoc xmlns:jp="http://www.jpo.go.jp" lang="ja">
 <jp:fundamental-article-info>
  <jp:law>1</jp:law>
  <application-reference appl-type="0000"><document-id lang="ja">
    <country>JP</country><doc-number>1980127438</doc-number><date>19800911</date>
  </document-id></application-reference>
  <publication-reference jp:kind-of-jp="A"><document-id lang="ja">
    <doc-number>1982050375</doc-number><date>19820324</date></document-id>
  </publication-reference>
  <publication-reference jp:kind-of-jp="NA"><document-id lang="ja">
    <doc-number>1780318</doc-number><date>19930813</date></document-id>
  </publication-reference>
  <invention-title>円板状記録担体</invention-title>
  <jp:number-of-claim-info>
    <jp:number-of-claim-in-application>1</jp:number-of-claim-in-application>
  </jp:number-of-claim-info>
  <jp:applicants-agents-article><jp:applicants-agents>
    <applicant sequence="1"><addressbook lang="ja">
      <name>松下電器産業株式会社</name>
      <registered-number>000000582</registered-number></addressbook>
      <addressbook lang="en"><name>MATSUSHITA ELECTRIC</name></addressbook>
    </applicant>
  </jp:applicants-agents></jp:applicants-agents-article>
 </jp:fundamental-article-info>
</jp:infdoc>
"""


@pytest.fixture()
def parser() -> SeiriIsoParser:
    return SeiriIsoParser(load_field_map())


def _member(ext: str, master: str = "appm") -> IsoMember:
    return IsoMember(path=f"/patent/{master}/contents/data0001/0001.{ext}",
                     size=1, master=master)


def _parse(parser: SeiriIsoParser, text: str, ext: str, master: str = "appm"):
    profile = {"sgm": "sgml", "xml": "xml"}[ext]
    pcfg = parser.profiles_for(master)[profile]
    return list(parser._parse_bytes(
        text.encode("euc-jp"), pcfg, profile, _member(ext, master)))


def test_parse_yyyymmdd_rejects_malformed_dates():
    """実データに 00000000 や月日欠けが混ざる。例外で止めず None にする。"""
    assert parse_yyyymmdd("19730322") == date(1973, 3, 22)
    assert parse_yyyymmdd("00000000") is None
    assert parse_yyyymmdd("19730000") is None
    assert parse_yyyymmdd("1973032") is None
    assert parse_yyyymmdd("") is None
    assert parse_yyyymmdd(None) is None


def test_wrap_declares_the_namespace_for_sgml_era():
    out = wrap_records(b"<x/>")
    assert b'xmlns:jp="http://www.jpo.go.jp"' in out
    assert out.startswith(b'<?xml version="1.0" encoding="EUC-JP"?>')


def test_sgml_profile_extracts_core_fields(parser: SeiriIsoParser):
    recs = _parse(parser, SGML_RECORD, "sgm")
    assert len(recs) == 1
    r = recs[0]
    assert r.profile == "sgml"
    assert r.fields["application_number"] == "1973032882"
    assert r.fields["application_date"] == date(1973, 3, 22)
    assert r.fields["publication_number"] == "1974120296"
    assert r.fields["registration_number"] == "0001120049"
    assert r.fields["invention_title"] == "放電加工装置"
    assert r.fields["claim_count"] == "2"


def test_sgml_applicants_keep_missing_identification_numbers(parser: SeiriIsoParser):
    """識別番号は古い出願ほど欠ける（実測5割）。欠けを理由に出願人ごと落とさないこと。"""
    r = _parse(parser, SGML_RECORD, "sgm")[0]
    names = [a["name"] for a in r.applicants]
    assert names == ["三菱電機株式会社", "識別番号なし株式会社"]
    assert r.applicants[0]["id"] == "000000601"
    assert "id" not in r.applicants[1]


def test_ipc_is_assembled_from_decomposed_parts(parser: SeiriIsoParser):
    """IPCは6要素に分解されている。text() では組み立てられない。"""
    r = _parse(parser, SGML_RECORD, "sgm")[0]
    assert r.ipc == [("B23P1/08", "unexamined", True)]


def test_xml_profile_picks_publication_and_registration_apart(parser: SeiriIsoParser):
    """公開(A)と登録(NA/B9)が同じ要素名で混在する。取り違えないこと。"""
    r = _parse(parser, XML_RECORD, "xml")[0]
    assert r.profile == "xml"
    assert r.fields["application_number"] == "1980127438"
    assert r.fields["publication_number"] == "1982050375"
    assert r.fields["publication_date"] == date(1982, 3, 24)
    assert r.fields["registration_number"] == "1780318"
    assert r.fields["registration_date"] == date(1993, 8, 13)
    assert r.fields["invention_title"] == "円板状記録担体"


def test_xml_applicants_are_not_double_counted_by_language(parser: SeiriIsoParser):
    """addressbook は lang=ja/en の2組。両方拾うと出願人が1.46倍に水増しされる。"""
    r = _parse(parser, XML_RECORD, "xml")[0]
    assert [a["name"] for a in r.applicants] == ["松下電器産業株式会社"]
    assert r.applicants[0]["id"] == "000000582"


def test_zero_records_raises_instead_of_returning_empty(parser: SeiriIsoParser):
    """★静かな取りこぼしを禁じる。

    マスタ違いの設定で読むと1件も取れない。ここで例外にしないと、
    1,691GBを変換し終えてから「結果が空だった」と気づくことになる。
    """
    with pytest.raises(SeiriRecordTagMismatch) as e:
        _parse(parser, SGML_RECORD, "sgm", master="appealm")
    msg = str(e.value)
    assert "appeal-article-info" in msg, "期待したタグ名が出ていない"
    assert "fundamental-article-info" in msg, "実際に並んでいたタグを教えていない"


def test_unknown_master_is_rejected_with_the_known_list(parser: SeiriIsoParser):
    with pytest.raises(KeyError) as e:
        parser.profiles_for("no_such_master")
    assert "appm" in str(e.value)


def test_every_master_declares_at_least_one_profile(parser: SeiriIsoParser):
    """6マスタすべてに設定があること（未定義だと実行時まで気づけない）。"""
    for master in ("appm", "appealm", "registrm", "cdocm", "searchm", "ipcm"):
        profiles = parser.profiles_for(master)
        assert profiles, f"{master} にプロファイルが無い"
        for name, pcfg in profiles.items():
            assert pcfg.get("record_tag"), f"{master}/{name} に record_tag が無い"
            assert "application_number" in pcfg.get("fields", {}), \
                f"{master}/{name} に出願番号のマッピングが無い（全テーブル共通のキー）"


def test_appealm_has_no_xml_profile(parser: SeiriIsoParser):
    """審判マスタはXML版イメージに一度も入っていない（実測）。"""
    assert set(parser.profiles_for("appealm")) == {"sgml"}


def test_ipcm_has_no_sgml_profile(parser: SeiriIsoParser):
    """IPCマスタはXMLのみ（2006〜）。"""
    assert set(parser.profiles_for("ipcm")) == {"xml"}
