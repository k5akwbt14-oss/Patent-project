"""検索式（出願人名を対象にしたブール式）の構文解析。

## なぜチェックリストではなく検索式か
会社の候補は `companies.yaml` に書いた5社ではなく、**実データに94.8万の異なり名**がある。
しかも「富士フイルム」で引くと旧富士ゼロックスの
`富士フイルムビジネスイノベーション`（67,182件）まで混ざる。
どこまでを1社と見るかは分析者の判断なので、**式で書けるようにする**のが正しい。

## 構文
    語                  正規化名に**部分一致**（`日東電工` → 日東電工株式会社 等）
    富士*               `*` を含む語は**全体一致のパターン**（前方/後方/中間一致）
    ="住友化学"          `=` は正規化名との**完全一致**（部分一致の巻き込みを止める）
    "..."               引用符の中はワイルドカードを解釈しない
    id:000005821        出願人識別番号（統合先の番号でも引ける）
    A AND B / A * B     両方に当たる名前だけ  （`&&`、全角 `＊` も可）
    A OR B  / A + B     どちらかに当たる名前  （`||`、演算子の省略も OR）
    NOT A   / -A        当たる名前を**除く**  （`!A` も可）
    ( ... )             優先順位の変更

`*` は**常にワイルドカード**で、AND ではない。J-PlatPatは `*` をANDに使うが、
ここは1つの項目（出願人名）だけを相手にするので、`富士*` を前方一致と読む方が自然で、
「ワイルドカードのつもりが AND だった」という取り違えも起きない。

## 評価の約束
語の判定は**正規化名**（`normalize.normalize_name`。法人格・全半角・大小文字を畳んだ形）に対して行う。
式の値は「**出願人名の集合**」であり、出願の集合ではない。
`A AND B` は「A にも B にも当たる**名前**」であって「A社とB社の共同出願」ではない。
共同出願は指標側（`is_joint`）の担当。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterator

from .normalize import normalize_name

__all__ = ["QueryError", "Node", "Term", "IdTerm", "And", "Or", "Not", "parse", "leaves"]


class QueryError(ValueError):
    """検索式が読めない。**必ず人向けの日本語**で、どこが悪いかまで書く。"""


# ---------------------------------------------------------------------------
# 字句
# ---------------------------------------------------------------------------

# 全角の演算子記号も受ける（日本語入力のまま打たれるため）
_SYM = {
    "*": "WILD",           # 語の一部として扱う（演算子ではない）
    "＊": "WILD",
    "&": "AND", "＆": "AND",
    "|": "OR", "｜": "OR",
    "+": "OR", "＋": "OR",
    "(": "LP", "（": "LP",
    ")": "RP", "）": "RP",
}
_WORD_OPS = {"and": "AND", "or": "OR", "not": "NOT",
             "かつ": "AND", "または": "OR", "ではない": "NOT"}
_NOT_PREFIX = "-!－！"
_QUOTES = "\"'“”„「」『』"
_SPACE = " \t　\r\n"


@dataclass(frozen=True)
class _Tok:
    kind: str          # AND | OR | NOT | LP | RP | TERM
    text: str = ""
    quoted: bool = False
    pos: int = 0


def _tokenize(src: str) -> list[_Tok]:
    out: list[_Tok] = []
    i, n = 0, len(src)
    while i < n:
        c = src[i]
        if c in _SPACE:
            i += 1
            continue
        if c in _QUOTES:
            close = _closing(c)
            j = src.find(close, i + 1)
            if j < 0:
                raise QueryError(f"引用符 {c} が閉じていません（{i + 1}文字目）")
            out.append(_Tok("TERM", src[i + 1:j], quoted=True, pos=i))
            i = j + 1
            continue
        sym = _SYM.get(c)
        if sym in ("AND", "OR", "LP", "RP"):
            # `&&` `||` は1つの演算子として飲む
            if i + 1 < n and src[i + 1] == c and sym in ("AND", "OR"):
                i += 1
            out.append(_Tok(sym, c, pos=i))
            i += 1
            continue
        if c in _NOT_PREFIX and i + 1 < n and src[i + 1] not in _SPACE:
            # 語の**先頭**の `-` だけが NOT。ここに来ている時点で語の開始位置なので、
            # `ジェイ-オイルミルズ` のような**語中**のハイフンは下の語スキャンが飲む。
            out.append(_Tok("NOT", c, pos=i))
            i += 1
            continue
        # 語: 空白・括弧・演算子記号・引用符に当たるまで
        j = i
        while j < n and src[j] not in _SPACE and src[j] not in _QUOTES:
            s = _SYM.get(src[j])
            if s in ("AND", "OR", "LP", "RP"):
                break
            j += 1
        word = src[i:j]
        if word.endswith(("=", "＝")) and j < n and src[j] in _QUOTES:
            # `="社名"` は1語。ここで切ると `=` だけの語になって
            # 「`=` の後ろに社名がありません」で落ちる。
            # 画面が「この社を外す」を書き戻すときの形なので、必ず通ること
            close = _closing(src[j])
            k = src.find(close, j + 1)
            if k < 0:
                raise QueryError(f"引用符 {src[j]} が閉じていません（{j + 1}文字目）")
            out.append(_Tok("TERM", word + src[j + 1:k], pos=i))
            i = k + 1
            continue
        op = _WORD_OPS.get(word.lower())
        out.append(_Tok(op, word, pos=i) if op else _Tok("TERM", word, pos=i))
        i = j
    return out


def _closing(open_char: str) -> str:
    return {"“": "”", "„": "”", "「": "」", "『": "』"}.get(open_char, open_char)


# ---------------------------------------------------------------------------
# 構文木
# ---------------------------------------------------------------------------

class Node:
    """検索式の節。評価は `applicant_index` 側が行う（ここはデータを知らない）。"""


@dataclass(frozen=True)
class Term(Node):
    """出願人名に対する1つの語。

    - `exact`   : 正規化名と完全一致
    - `pattern` : `*` を含む語。全体一致の正規表現
    - それ以外  : 部分一致
    """

    raw: str
    key: str
    exact: bool = False
    pattern: str | None = None

    def describe(self) -> str:
        if self.exact:
            return f"={self.raw}"
        return self.raw


@dataclass(frozen=True)
class IdTerm(Node):
    """出願人識別番号での指定（`id:000005821`）。"""

    applicant_id: str

    def describe(self) -> str:
        return f"id:{self.applicant_id}"


@dataclass(frozen=True)
class And(Node):
    left: Node
    right: Node


@dataclass(frozen=True)
class Or(Node):
    left: Node
    right: Node


@dataclass(frozen=True)
class Not(Node):
    child: Node


# ---------------------------------------------------------------------------
# 構文解析（再帰下降）
# ---------------------------------------------------------------------------

_ID_RE = re.compile(r"^(?:id|ID|Id)[:：]\s*(.*)$")


def _make_term(tok: _Tok) -> Node:
    text = tok.text.strip()
    if not tok.quoted:
        m = _ID_RE.match(text)
        if m:
            ident = m.group(1).strip()
            if not ident:
                raise QueryError("`id:` の後ろが空です")
            return IdTerm(ident)
    exact = False
    if not tok.quoted and text.startswith(("=", "＝")):
        exact, text = True, text[1:].strip()
        # `=` の直後に引用符が来る形（`="住友化学"`）も受ける。
        # ※ `text[:1] in _QUOTES` だけだと空文字が真になり `=` 単独で落ちる
        if len(text) >= 2 and text[0] in _QUOTES and text[-1] == _closing(text[0]):
            text = text[1:-1]
    if not text:
        raise QueryError("`=` の後ろに社名がありません" if exact else "空の語があります")

    key = normalize_name(text)
    if tok.quoted:
        if not key:
            raise QueryError(f"『{text}』は正規化すると空になります（法人格だけの語）")
        return Term(text, key, exact=exact)

    if "*" in key or "＊" in key:
        key = key.replace("＊", "*")
        if not key.strip("*"):
            raise QueryError("`*` だけの語は全件に当たるので受け付けません")
        pattern = "^" + ".*".join(re.escape(p) for p in key.split("*")) + "$"
        return Term(text, key, pattern=pattern)
    if not key:
        raise QueryError(f"『{text}』は正規化すると空になります（法人格だけの語）")
    return Term(text, key, exact=exact)


class _Parser:
    def __init__(self, toks: list[_Tok]):
        self.toks = toks
        self.i = 0

    def peek(self) -> _Tok | None:
        return self.toks[self.i] if self.i < len(self.toks) else None

    def next(self) -> _Tok:
        t = self.toks[self.i]
        self.i += 1
        return t

    def parse(self) -> Node:
        node = self.or_expr()
        rest = self.peek()
        if rest is not None:
            raise QueryError(f"『{rest.text}』の位置で式が終わっています（括弧の対応を確認してください）")
        return node

    def or_expr(self) -> Node:
        node = self.and_expr()
        while True:
            t = self.peek()
            if t is None or t.kind == "RP":
                return node
            if t.kind == "OR":
                self.next()
                node = Or(node, self.and_expr())
                continue
            if t.kind in ("TERM", "LP"):
                # 演算子の省略は OR（社名の表記ゆれを並べるのが普通の使い方）
                node = Or(node, self.and_expr())
                continue
            raise QueryError(f"『{t.text}』の使い方が分かりません")

    def and_expr(self) -> Node:
        node = self.not_expr()
        while True:
            t = self.peek()
            if t is None:
                return node
            if t.kind == "AND":
                self.next()
                node = And(node, self.not_expr())
                continue
            if t.kind == "NOT":
                # `富士フイルム NOT ビジネスイノベーション` は **AND NOT**。
                # 省略演算子をORにしている都合でここを書かないと
                # 「富士フイルム または ビジネスイノベーション以外」＝ほぼ全件になる。
                # 実際に一度そうなった（94.7万名がヒットした）ので、この分岐は消さないこと。
                node = And(node, self.not_expr())
                continue
            return node

    def not_expr(self) -> Node:
        t = self.peek()
        if t is None:
            raise QueryError("式が途中で終わっています")
        if t.kind == "NOT":
            self.next()
            return Not(self.not_expr())
        return self.atom()

    def atom(self) -> Node:
        t = self.next()
        if t.kind == "LP":
            node = self.or_expr()
            nxt = self.peek()
            if nxt is None or nxt.kind != "RP":
                raise QueryError("閉じ括弧がありません")
            self.next()
            return node
        if t.kind == "TERM":
            return _make_term(t)
        raise QueryError(f"『{t.text}』の位置に語が必要です")


def parse(expr: str) -> Node:
    """検索式を構文木にする。読めなければ `QueryError`。"""
    toks = _tokenize(expr or "")
    if not toks:
        raise QueryError("検索式が空です")
    return _Parser(toks).parse()


def leaves(node: Node) -> Iterator[Node]:
    """木の中の語（`Term` / `IdTerm`）を順に返す。評価側のキャッシュ用。"""
    if isinstance(node, (Term, IdTerm)):
        yield node
    elif isinstance(node, Not):
        yield from leaves(node.child)
    elif isinstance(node, (And, Or)):
        yield from leaves(node.left)
        yield from leaves(node.right)


def to_text(node: Node) -> str:
    """構文木を式に戻す（解釈の確認をUIに出すため）。"""
    if isinstance(node, (Term, IdTerm)):
        return node.describe()
    if isinstance(node, Not):
        return f"NOT {to_text(node.child)}"
    if isinstance(node, And):
        return f"({to_text(node.left)} AND {to_text(node.right)})"
    if isinstance(node, Or):
        return f"({to_text(node.left)} OR {to_text(node.right)})"
    raise TypeError(type(node))
