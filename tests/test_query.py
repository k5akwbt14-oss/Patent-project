"""検索式（`query.py`）のテスト。

ここで守っているのは**演算子の結合**。実データで一度こう壊れた:

    `富士フイルム NOT ビジネスイノベーション`
      → (富士フイルム OR (NOT ビジネスイノベーション))
      → 94万7840名がヒット（ほぼ全件）

省略した演算子を OR にした副作用で、`NOT` が OR の右辺に落ちていた。
**エラーにならず、それらしい図が出てしまう**種類の壊れ方なので、テストで固定する。
"""
from __future__ import annotations

import pytest

from patentpipe import query as q


def txt(expr: str) -> str:
    return q.to_text(q.parse(expr))


# --- 結合の順序 -------------------------------------------------------------

def test_not_after_a_term_binds_as_and_not():
    """`A NOT B` は AND NOT。OR になると「B以外の全社」を巻き込む。"""
    assert txt("富士フイルム NOT ビジネスイノベーション") == \
        "(富士フイルム AND NOT ビジネスイノベーション)"


def test_minus_prefix_is_the_same_as_not():
    assert txt("日東電工 -上海") == "(日東電工 AND NOT 上海)"
    assert txt("日東電工 -上海 -台湾") == "((日東電工 AND NOT 上海) AND NOT 台湾)"


def test_omitted_operator_is_or():
    assert txt("東レ 帝人") == "(東レ OR 帝人)"


def test_and_binds_tighter_than_or():
    assert txt("A OR B AND C") == "(A OR (B AND C))"


def test_parentheses_override():
    assert txt("(A OR B) AND C") == "((A OR B) AND C)"


def test_explicit_or_before_not_stays_or():
    """`OR NOT` と明示したときまで AND にしない。"""
    assert txt("A OR NOT B") == "(A OR NOT B)"


def test_symbol_operators():
    assert txt("A + B") == "(A OR B)"
    assert txt("A & B") == "(A AND B)"
    assert txt("A ｜ B") == "(A OR B)"


# --- 語の解釈 ---------------------------------------------------------------

def test_plain_term_is_normalized():
    """法人格・全半角・大小文字は畳んでから比較する。"""
    t = q.parse("ＦＵＪＩＦＩＬＭ株式会社")
    assert isinstance(t, q.Term)
    assert t.key == "fujifilm"
    assert not t.exact and t.pattern is None


def test_equals_prefix_is_exact():
    t = q.parse("=住友化学")
    assert t.exact and t.key == "住友化学"


def test_wildcard_becomes_an_anchored_pattern():
    """`*` を含む語は**全体一致**。部分一致のままだと前方一致が効かない。"""
    t = q.parse("三菱ケミカル*")
    assert t.pattern == "^三菱ケミカル.*$"


def test_hyphen_inside_a_word_is_not_an_operator():
    """`ジェイ-オイルミルズ` を `ジェイ AND NOT オイルミルズ` にしない。"""
    t = q.parse("ジェイ-オイルミルズ")
    assert isinstance(t, q.Term)
    assert "-" in t.key


def test_quoted_term_keeps_spaces_as_one_word():
    t = q.parse("「nitto denko」")
    assert isinstance(t, q.Term)
    assert t.key == "nittodenko"      # 正規化で空白は落ちる


def test_quoted_exact_term():
    """画面の「この社を外す」が書き戻す形。ここが通らないと除外操作が全部壊れる。"""
    t = q.parse('="富士フイルム株式会社"')
    assert isinstance(t, q.Term) and t.exact and t.key == "富士フイルム"


def test_the_canonical_form_written_back_by_the_checkboxes():
    """`(式 OR ="含める") -="外す"` が意図どおりに結合すること。

    括弧が無いと `A OR B -=C` が `A OR (B AND NOT C)` になり、
    **Aに除外がかからない**。画面が必ず括弧を付けるのはこのため。
    """
    assert txt('(富士フイルム OR ="A") -="B"') == \
        "((富士フイルム OR =A) AND NOT =B)"
    # 括弧を外すと結合が変わる＝画面の正準形を崩してはいけないことの記録
    assert txt('富士フイルム OR ="A" -="B"') == \
        "(富士フイルム OR (=A AND NOT =B))"


def test_id_term():
    t = q.parse("id:000005821")
    assert isinstance(t, q.IdTerm) and t.applicant_id == "000005821"


def test_id_term_full_width_colon():
    assert q.parse("id：000005821").applicant_id == "000005821"


# --- 読めない式は日本語で断る -----------------------------------------------

@pytest.mark.parametrize("expr,fragment", [
    ("", "空"),
    ("(", "途中で終わって"),
    ("富士フイルム (", "途中で終わって"),
    ("富士フイルム )", "括弧"),
    ("=", "`=` の後ろ"),
    ("*", "`*` だけ"),
    ("株式会社", "正規化すると空"),
    ("「閉じない", "閉じていません"),
])
def test_broken_expressions_raise_readable_errors(expr: str, fragment: str):
    with pytest.raises(q.QueryError) as e:
        q.parse(expr)
    assert fragment in str(e.value), f"{expr!r} のエラー文が不親切: {e.value}"


def test_leaves_enumerates_terms_in_order():
    node = q.parse("(A OR B) AND NOT id:123")
    got = [lf.describe() for lf in q.leaves(node)]
    assert got == ["A", "B", "id:123"]
