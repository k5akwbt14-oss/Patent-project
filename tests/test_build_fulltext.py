"""本文（公報高精度テキスト）の取り込みテスト。

実データは 2.1GB / zip 1,456本あるので、番号と日付の変換だけを合成データで固める。
ここを外すと**他テーブルと1件も突き合わない**まま取り込みが完了してしまう。
"""
from __future__ import annotations

from datetime import date

from patentpipe.build_fulltext import (
    normalize_pub_number,
    parse_document,
    to_ascii,
    wareki_to_date,
)


def test_era_abbreviation_is_handled():
    """★公報番号の元号は**1文字に省略される**（特表昭63-502106）。

    「昭和」だけを見ていると和暦のものが1件も取れず、
    2016-2020の本文のうち古い出願分が丸ごと突き合わなくなる。
    """
    assert normalize_pub_number("特表昭６３−５０２１０６") == "1988502106"
    assert normalize_pub_number("特開平１０−１２３４５６") == "1998123456"
    assert normalize_pub_number("特開昭６０−１２３") == "1985000123"


def test_seireki_and_fullwidth():
    assert normalize_pub_number("特開２０１６−１０１２３４") == "2016101234"
    assert normalize_pub_number("特開2016-101234") == "2016101234"


def test_unparseable_number_returns_none():
    """番号が読めないものは None。捨てるかどうかは呼び出し側が決める。"""
    assert normalize_pub_number(None) is None
    assert normalize_pub_number("") is None
    assert normalize_pub_number("特許第３７５９１６１号") is None   # 登録番号は別形式


def test_fullwidth_is_normalized():
    assert to_ascii("１２３ＡＢ") == "123AB"


def test_wareki_date_prefers_the_seireki_in_parens():
    assert wareki_to_date("昭和６３年（１９８８）８月１８日") == date(1988, 8, 18)
    assert wareki_to_date("平成１０年３月５日") == date(1998, 3, 5)
    assert wareki_to_date("よくわからない") is None


DOC = """<SDO BIJ><DP N=0001>(19)【発行国】日本国特許庁（ＪＰ）
(12)【公報種別】公表特許公報（Ａ）
(11)【公表番号】特表昭６３−５０２１０６
(43)【公表日】昭和６３年（１９８８）８月１８日
(54)【発明の名称】テスト発明の名称
(51)【国際特許分類第６版】
   C07K  5/10
(21)【出願番号】特願昭６２−５００１３５
【特許請求の範囲】
１．請求項の本文である。
【発明の詳細な説明】
明細書の本文である。
"""


def test_parse_document_extracts_the_core_fields():
    d = parse_document(DOC)
    assert d["publication_number"] == "1988502106"
    assert d["application_number"] == "1987500135"
    assert d["published_at"] == date(1988, 8, 18)
    assert d["claims"].startswith("１．請求項の本文")
    assert d["description"].startswith("明細書の本文")


def test_title_does_not_swallow_the_next_field_marker():
    """見出しの直前に `(51)` のような欄番号が付く。本文に混ぜない。"""
    d = parse_document(DOC)
    assert d["invention_title"] == "テスト発明の名称"
