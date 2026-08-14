"""整理標準化データ（ISO直読み・SGML期/XML期の2プロファイル）パーサ。

旧 `seiri_hyojunka.py` は「ディスク上に展開済みのXMLを glob する」前提だった。
実データはHDD上の**ISOイメージ1,135本**（1,691GB）で、展開する場所がない。
この実装は `iso_reader` 経由でイメージから直接読む。

## 実データの癖（すべて実測。推測で書いていない）
観測スクリプト: `scripts/probe_seiri_{structure,values,record,ns}.py`
観測結果: `data/inventory/seiri_*.txt`

1. **EUC-JP。XML宣言もルート要素も無い。** レコードが1ファイルに約1,000個フラットに並ぶ
   非整形式なので、前後を包んでから読む
2. **世代でタグも階層も違う。** `field_map.yaml` の2プロファイルで吸収する
   - SGML期: `<fundamental-article-info>` が境界。名前空間なし
   - XML期 : `<jp:infdoc>` が境界。中に `<jp:fundamental-article-info>` が入る
3. **XML期は名前空間が混在する。** レコード要素が自分で
   `xmlns:jp="http://www.jpo.go.jp"` を宣言し、その中で jp付き要素と無し要素が混ざる
4. **IPCは6要素に分解**されている。`text()` では組み立てられずコード側で連結する
5. **XML期の出願人は lang=ja/en の2組**。両方拾うと1.46倍に水増しされる
6. **公開・公告・登録が同じ要素名**（XML期）。`@jp:kind-of-jp` で判別する

## 受入テストの基準（P3）
各データディレクトリに `NNNN.ctg` が同梱されている。**36バイト固定長×レコード数**の
カタログで、行数がそのデータファイルの件数と一致する。目視ではなくこれと突合する。
"""
from __future__ import annotations

import io
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterator

from lxml import etree

from ..iso_reader import IsoImage, IsoMember

# データ本体の拡張子 → プロファイル名。
# SGML期のイメージは .sgm、XML期は .xml で入っている（実測。全1,135本で一貫）。
EXT_PROFILE = {"sgm": "sgml", "xml": "xml"}

# .ctg は固定長レコードの羅列。1行 = 1レコード
CTG_LINE = re.compile(rb"[^\r\n]+")


class SeiriRecordTagMismatch(ValueError):
    """設定のレコード境界タグが実データと合っていない。

    **0件を正常終了として返さない**ための例外。静かな取りこぼしは、
    1,691GBを変換し終えてから「結果が空だった」と気づくことになる。
    """


@dataclass
class SeiriRecord:
    """整理標準化の1レコード。正準スキーマへ落とす前の素の形。"""

    fields: dict[str, Any] = field(default_factory=dict)
    applicants: list[dict[str, str]] = field(default_factory=list)
    agents: list[dict[str, str]] = field(default_factory=list)
    inventors: list[dict[str, str]] = field(default_factory=list)
    priorities: list[dict[str, str]] = field(default_factory=list)
    # (コード, 収録箇所, 筆頭か)
    ipc: list[tuple[str, str, bool]] = field(default_factory=list)
    profile: str = ""
    master: str = ""
    source: str = ""     # ISO内のパス

    @property
    def application_number(self) -> str | None:
        return self.fields.get("application_number")


def parse_yyyymmdd(value: str | None) -> date | None:
    """整理標準化の日付は YYYYMMDD 固定。

    0埋めの不正値（00000000 や 19730000 のような月日欠け）が実データに混ざるので、
    strptime に通らないものは黙って None にする（例外で全体を止めない）。
    """
    if not value:
        return None
    s = value.strip()
    if len(s) != 8 or not s.isdigit():
        return None
    try:
        return datetime.strptime(s, "%Y%m%d").date()
    except ValueError:
        return None


def wrap_records(raw: bytes, encoding: str = "EUC-JP") -> bytes:
    """非整形式のレコード列を1本のXML文書として読める形に包む。

    原本(HDD)は書き換えない。メモリ上のコピーだけを包む。
    SGML期は名前空間宣言が無いので、XPathの接頭辞を解決するために
    こちらで束ねる（XML期はレコード側の宣言が勝つので影響しない）。
    """
    head = (f'<?xml version="1.0" encoding="{encoding}"?>\n'
            f'<seiri-root xmlns:jp="http://www.jpo.go.jp">\n').encode("ascii")
    return head + raw + b"\n</seiri-root>\n"


def catalog_counts(iso_path: str | Path, master: str | None = None) -> dict[str, int]:
    """イメージ内の `.ctg` を読み、データディレクトリごとの収録件数を返す。

    P3の受入判定はこの件数との突合で機械的に行う（目視でやらない）。
    戻り値のキーは対応するデータファイルのパス（`.ctg` → `.sgm`/`.xml` は同名）。
    """
    out: dict[str, int] = {}
    with IsoImage(iso_path) as iso:
        for mem in iso.members(master=master, ext="ctg"):
            with iso.open_member(mem) as fh:
                data = fh.read()
            out[mem.path] = len(CTG_LINE.findall(data))
    return out


class SeiriIsoParser:
    """1イメージから整理標準化レコードを読む。

    `field_map.yaml` の `seiri_hyojunka` セクションを設定として受け取る。
    パスを一切ハードコードしないので、仕様変更は設定側で吸収できる。
    """

    def __init__(self, field_map: dict[str, Any]):
        cfg = field_map.get("seiri_hyojunka") or {}
        if not cfg.get("masters"):
            raise ValueError(
                "field_map.yaml に seiri_hyojunka.masters がありません。"
                "マスタ別×2プロファイル構成に更新してください"
            )
        self.cfg = cfg
        self.ns: dict[str, str] = cfg.get("namespaces") or {}
        self.encoding: str = cfg.get("encoding", "euc-jp")
        self.masters: dict[str, dict] = cfg["masters"]

    def profiles_for(self, master: str) -> dict[str, dict]:
        """そのマスタの世代別プロファイル。

        マスタごとにレコード境界のタグが違う（実測）。appm の設定で appealm を
        読もうとすると**1件も取れないまま静かに終わる**ので、未定義は明示的に弾く。
        """
        mcfg = self.masters.get(master)
        if not mcfg or not mcfg.get("profiles"):
            raise KeyError(
                f"field_map に未定義のマスタ: {master}"
                f"（定義済み: {', '.join(sorted(self.masters))}）"
            )
        return mcfg["profiles"]

    # -- 取り出しヘルパ --------------------------------------------------

    def _xp(self, node, path: str) -> list[str]:
        try:
            res = node.xpath(path, namespaces=self.ns)
        except etree.XPathEvalError as e:
            raise ValueError(f"field_map のXPathが不正です: {path} ({e})") from None
        return [str(r).strip() for r in res if str(r).strip()]

    def _first(self, node, path: str) -> str | None:
        vals = self._xp(node, path)
        return vals[0] if vals else None

    def _people(self, base, spec: dict | None) -> list[dict[str, str]]:
        """出願人・代理人・発明者のような繰り返し要素をまとめて取る。"""
        if not spec:
            return []
        out: list[dict[str, str]] = []
        for i, el in enumerate(base.xpath(spec["container"], namespaces=self.ns), 1):
            row = {"seq": str(i)}
            for key in ("name", "id"):
                if key in spec:
                    val = self._first(el, spec[key])
                    if val:
                        row[key] = val
            if row.get("name") or row.get("id"):
                out.append(row)
        return out

    def _ipc(self, base, spec: dict) -> list[tuple[str, str, bool]]:
        """分解されたIPC要素を連結する。

        例: section=B / class=23 / subclass=P / main-group=1 / separator=/ / sub-group=08
            → "B23P1/08"
        ★公開時・公告時の2箇所に**同じコードが載る**ので (コード, 収録箇所) で重複排除する。
        """
        seen: set[tuple[str, str]] = set()
        out: list[tuple[str, str, bool]] = []
        for cont in spec.get("containers", []):
            kind = cont.get("kind", "")
            for el in base.xpath(cont["path"], namespaces=self.ns):
                code = "".join(
                    (self._first(el, f"{part}/text()") or "") for part in spec["parts"]
                )
                if not code:
                    continue
                key = (code, kind)
                if key in seen:
                    continue
                seen.add(key)
                flag = self._first(el, f"{spec['primary_flag']}/text()")
                out.append((code, kind, flag == spec.get("primary_value", "*")))
        return out

    # -- 本体 ------------------------------------------------------------

    def profile_for(self, member: IsoMember) -> str | None:
        return EXT_PROFILE.get(member.ext)

    def iter_records(
        self, iso_path: str | Path, master: str | None = None, limit: int = 0
    ) -> Iterator[SeiriRecord]:
        """1イメージの全レコードを順に返す。

        イメージは1本あたり最大1.5GB、1データファイルが約10MB。
        **ファイル単位で読み、レコードごとに解放する**ことでメモリを平坦に保つ。
        """
        with IsoImage(iso_path) as iso:
            data_members = [
                m for m in iso.members(master=master) if m.ext in EXT_PROFILE
            ]
            n = 0
            for mem in sorted(data_members, key=lambda m: m.path):
                profile = self.profile_for(mem)
                if profile is None:
                    continue
                mst = mem.master or master or ""
                profiles = self.profiles_for(mst)
                if profile not in profiles:
                    raise KeyError(
                        f"{mst} に {profile} プロファイルが未定義です"
                        f"（{mem.path}）。定義済み: {', '.join(profiles)}"
                    )
                with iso.open_member(mem) as fh:
                    raw = fh.read()
                for rec in self._parse_bytes(raw, profiles[profile], profile, mem):
                    yield rec
                    n += 1
                    if limit and n >= limit:
                        return

    def _parse_bytes(
        self, raw: bytes, pcfg: dict, profile: str, member: IsoMember
    ) -> Iterator[SeiriRecord]:
        record_tag = pcfg["record_tag"]
        base_path = pcfg["base"]

        stream = io.BytesIO(wrap_records(raw, self.encoding))
        # recover=True: 壊れたレコードが1つあっても、その先を捨てない
        context = etree.iterparse(
            stream, events=("end",), recover=True, huge_tree=True
        )
        matched = 0
        seen_tags: Counter[str] = Counter()
        for _event, elem in context:
            name = etree.QName(elem).localname
            if elem.getparent() is not None and elem.getparent().getparent() is None:
                # ルート直下 = レコード候補。実際に何が並んでいるかを控えておく
                seen_tags[name] += 1
            if name != record_tag:
                continue
            matched += 1
            base = elem
            if base_path not in (".", ""):
                found = elem.xpath(base_path, namespaces=self.ns)
                if not found:
                    self._release(elem)
                    continue
                base = found[0]

            rec = SeiriRecord(
                profile=profile,
                master=member.master or "",
                source=member.path,
            )
            for canon, path in pcfg["fields"].items():
                rec.fields[canon] = self._first(base, path)
            for canon in ("application_date", "publication_date", "registration_date"):
                if canon in rec.fields:
                    rec.fields[canon] = parse_yyyymmdd(rec.fields[canon])

            rec.applicants = self._people(base, pcfg.get("applicants"))
            rec.agents = self._people(base, pcfg.get("agents"))
            rec.inventors = self._people(base, pcfg.get("inventors"))
            rec.priorities = self._priorities(base, pcfg.get("priorities"))
            if "ipc" in pcfg:
                rec.ipc = self._ipc(base, pcfg["ipc"])

            yield rec
            self._release(elem)
        del context

        # ★1件も取れなかったら黙って終わらない。
        #   このプロジェクトが繰り返し踏んでいる失敗は「静かな取りこぼし」で、
        #   0件を正常終了として返すと、1,691GBを変換して結果が空でも気づけない。
        if matched == 0:
            found = ", ".join(f"<{t}>×{c}" for t, c in seen_tags.most_common(5)) or "なし"
            raise SeiriRecordTagMismatch(
                f"{member.path}: <{record_tag}> が1件も見つかりません"
                f"（profile={profile}）。実際に並んでいるのは {found}。"
                "field_map の record_tag を実物に合わせてください"
            )

    def _priorities(self, base, spec: dict | None) -> list[dict[str, str]]:
        if not spec:
            return []
        out: list[dict[str, str]] = []
        for el in base.xpath(spec["container"], namespaces=self.ns):
            row = {
                "country": self._first(el, spec["country"]) or "",
                "number": self._first(el, spec["number"]) or "",
                "date": self._first(el, spec["date"]) or "",
            }
            if any(row.values()):
                out.append(row)
        return out

    @staticmethod
    def _release(elem) -> None:
        """処理済み要素と先行兄弟を捨てる（1ファイル1,000レコードでメモリを平坦に保つ）。"""
        elem.clear()
        parent = elem.getparent()
        if parent is not None:
            while elem.getprevious() is not None:
                del parent[0]
