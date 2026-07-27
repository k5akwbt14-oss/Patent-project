"""社名正規化・企業マッチング。

正規化方針:
  - NFKC 正規化（全角/半角・互換文字を統一）
  - 法人格の除去（株式会社 / (株) / ㈱ / ㈲ / 有限会社 / Co.,Ltd 等）
  - 空白除去、英字は小文字化

マッチング:
  - 会社の name + aliases を正規化したキー集合を作り、
    出願人名（正規化済み）との「部分一致」で会社を判定。
  - 将来の国税庁法人番号(13桁)突合フックは lookup_corporate_number() にスタブとして用意。
"""
from __future__ import annotations

import re
import unicodedata

from .config import Company

# 除去する法人格表現（正規化＝小文字化・空白除去後の形で列挙）。
# NFKC で ㈱→(株), ㈲→(有) に畳まれる点に注意。
_LEGAL_TOKENS = [
    "株式会社",
    "(株)",
    "有限会社",
    "(有)",
    "合同会社",
    "合資会社",
    "合名会社",
    "co.,ltd.",
    "co.,ltd",
    "co.ltd.",
    "co.ltd",
    "co.,limited",
    "company,limited",
    "corporation",
    "corp.",
    "corp",
    "inc.",
    "inc",
    "ltd.",
    "ltd",
    "limited",
    "k.k.",
]

_SPACE_RE = re.compile(r"\s+")


def normalize_name(name: str | None) -> str:
    """社名を正規化キーへ変換する。

    例: "住友化学株式会社" -> "住友化学"
        "Nitto Denko Corporation" -> "nittodenko"
        "ＦＵＪＩＦＩＬＭ" -> "fujifilm"
    """
    if not name:
        return ""
    # NFKC: 全角英数字・㈱等の互換文字を統一
    s = unicodedata.normalize("NFKC", str(name))
    # 前後空白を落として小文字化
    s = s.strip().lower()
    # 空白を除去（法人格トークン判定を空白差に強くする）
    s = _SPACE_RE.sub("", s)
    # 法人格の除去（長いトークンから順に、複数箇所を除去）
    for tok in sorted(_LEGAL_TOKENS, key=len, reverse=True):
        s = s.replace(tok, "")
    # 記号ノイズの軽い除去（カンマ・ピリオド・中黒・括弧）
    s = re.sub(r"[，,.・・()（）]", "", s)
    return s.strip()


class CompanyMatcher:
    """正規化済み社名 → company_id を判定するマッチャ。

    name/aliases の正規化キーを保持し、出願人名の正規化キーと
    双方向の部分一致（key in name / name in key）で会社を返す。
    """

    def __init__(self, companies: list[Company]):
        self.companies = companies
        # (company_id, normalized_key) のリスト。長いキー優先でマッチさせる。
        self._keys: list[tuple[str, str]] = []
        for c in companies:
            for raw in [c.name, *c.aliases]:
                k = normalize_name(raw)
                if k:
                    self._keys.append((c.company_id, k))
        # 長いキーほど誤マッチしにくいので降順に
        self._keys.sort(key=lambda t: len(t[1]), reverse=True)

    # 緩い部分一致を許すキーの最小長。これ未満のキーは完全一致/前方一致のみ許可
    # （"東レ"等の短社名が他社名の一部に埋まって誤マッチするのを防ぐ）。
    _LOOSE_MIN_LEN = 4
    _PREFIX_MIN_LEN = 2

    # スコアの意味（doctor の誤マッチ診断が参照する）
    SCORE_EXACT = 3   # 正規化キーと完全一致
    SCORE_PREFIX = 2  # 前方一致
    SCORE_LOOSE = 1   # 緩い部分一致（＝誤マッチが起きうる唯一の経路）

    def match_detail(self, applicant_name: str | None) -> tuple[str, int, str] | None:
        """(company_id, score, 一致したキー) を返す。無ければ None。

        スコアリング（高い方を優先。同点はキー長が長い方＝より具体的な一致を優先）:
          3: 正規化キーと完全一致
          2: 前方一致（どちらかが他方の接頭辞。キー長 >= 2）
          1: 緩い部分一致（キー長 >= 4 のときのみ。短キーの誤マッチ保険）
        ※これは将来の法人番号(13桁)突合で厳密同定するまでの保険的マッチング。
          score=1 で拾ったものは誤マッチ候補として `doctor` が一覧化する。
        """
        n = normalize_name(applicant_name)
        if not n:
            return None

        best_rank: tuple[int, int] | None = None
        best: tuple[str, int, str] | None = None
        for company_id, key in self._keys:
            if n == key:
                score = self.SCORE_EXACT
            elif len(key) >= self._PREFIX_MIN_LEN and (n.startswith(key) or key.startswith(n)):
                score = self.SCORE_PREFIX
            elif len(key) >= self._LOOSE_MIN_LEN and (key in n or n in key):
                score = self.SCORE_LOOSE
            else:
                continue
            rank = (score, len(key))
            if best_rank is None or rank > best_rank:
                best_rank = rank
                best = (company_id, score, key)
        return best

    def match_one(self, applicant_name: str | None) -> str | None:
        """1つの出願人名に対応する company_id を返す（無ければ None）。"""
        d = self.match_detail(applicant_name)
        return d[0] if d else None

    def match_any(self, applicant_names: list[str] | None) -> list[str]:
        """出願人名リストから、該当する company_id の集合（重複なし）を返す。

        共同出願で複数社が該当する場合に備えてリストで返す。
        """
        if not applicant_names:
            return []
        found: list[str] = []
        for nm in applicant_names:
            cid = self.match_one(nm)
            if cid and cid not in found:
                found.append(cid)
        return found


def suggest_candidates(
    query: str, applicant_index: list[str], limit: int = 10
) -> list[tuple[str, int]]:
    """将来のWeb「会社名入力→名寄せ候補サジェスト」の布石（関数分離済みスタブ）。

    索引(実データの出願人名一覧)から、query の正規化キーに前方/部分一致する
    候補を件数付き（ここでは出現回数）で返す。Phase C の Web/API がこの関数を
    そのまま呼べるよう、normalize ロジックから独立させてある。

    今回は素朴な部分一致実装（将来: 編集距離・法人番号突合で高度化）。
    """
    from collections import Counter

    q = normalize_name(query)
    if not q:
        return []
    counter: Counter[str] = Counter()
    for nm in applicant_index:
        n = normalize_name(nm)
        if q in n or n in q:
            counter[nm] += 1
    return counter.most_common(limit)


def lookup_corporate_number(company_name: str, settings=None) -> str | None:
    """社名 → 法人番号(13桁)。ローカルの法人番号索引を引く。

    索引（国税庁の全件データを取り込んだParquet）が未構築なら None。
    候補が複数ある場合も None を返す（曖昧なまま1つ選ばない）。
    実装は houjin.py 側。ここは名寄せ層からの入口を保つためのフック。
    """
    from .houjin import lookup_corporate_number as _lookup

    try:
        return _lookup(company_name, settings)
    except Exception:
        return None
