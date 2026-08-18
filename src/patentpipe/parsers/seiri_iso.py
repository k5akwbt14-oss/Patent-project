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


# field_map に書くパスの形。ここに収まるものは専用の走査で解決し、
# 収まらないものだけ lxml の XPath へ落とす（下の `_Path` 参照）。
_STEP = re.compile(
    r"^(?:(?P<prefix>[A-Za-z][\w.-]*):)?(?P<name>[\w.-]+)"
    r"(?:\[@(?:(?P<apre>[A-Za-z][\w.-]*):)?(?P<attr>[\w.-]+)='(?P<val>[^']*)'\])?$"
)


class _Path:
    """`a/b/text()` のような単純パスを、子要素の直接走査に落とし込む。

    ## なぜ自前で持つのか
    実測で **XPath評価が全体の44%**（1レコードあたり58回）を占めていた。
    整理標準化は1,691GBあり、1プロセスで93〜98時間かかる見積りだったので、
    ここは無視できない。パスの構文は下記に限られているため、専用の走査で足りる。

    対応する形:
        `a/b/text()`                要素をたどってテキスト
        `a/@attr` / `@attr`         属性
        `a[@lang='ja']/name/text()` 属性で絞ってからたどる
        `jp:a/jp:b/text()`          接頭辞つき（名前空間URIに解決してタグを直接比較）

    これ以外（`or` を含む述語など）は `supported=False` になり、
    呼び出し側が lxml の XPath へ落とす。**取りこぼすくらいなら遅い方を選ぶ。**
    """

    __slots__ = ("steps", "attr", "want_text", "supported")

    def __init__(self, path: str, ns: dict[str, str]):
        self.steps: list[tuple[str, tuple[str, str] | None]] = []
        self.attr: str | None = None
        self.want_text = False
        self.supported = True

        parts = [p for p in path.split("/") if p]
        if parts and parts[-1] == "text()":
            self.want_text = True
            parts.pop()
        elif parts and parts[-1].startswith("@"):
            last = parts.pop()[1:]
            self.attr = self._qualify(last, ns)
            if self.attr is None:
                self.supported = False
                return

        for p in parts:
            m = _STEP.match(p)
            if not m:
                self.supported = False
                return
            tag = self._tag(m.group("prefix"), m.group("name"), ns)
            if tag is None:
                self.supported = False
                return
            filt = None
            if m.group("attr"):
                akey = self._tag(m.group("apre"), m.group("attr"), ns)
                if akey is None:
                    self.supported = False
                    return
                filt = (akey, m.group("val"))
            self.steps.append((tag, filt))

        if not self.want_text and self.attr is None:
            # 要素そのものを取る用途（container 指定）
            self.want_text = False

    @staticmethod
    def _tag(prefix: str | None, name: str, ns: dict[str, str]) -> str | None:
        if not prefix:
            return name
        uri = ns.get(prefix)
        return f"{{{uri}}}{name}" if uri else None

    @classmethod
    def _qualify(cls, raw: str, ns: dict[str, str]) -> str | None:
        if ":" in raw:
            pre, name = raw.split(":", 1)
            return cls._tag(pre, name, ns)
        return raw

    def elements(self, node) -> list:
        """パスの示す要素群を返す（最後の text()/@attr は適用しない）。"""
        current = [node]
        for tag, filt in self.steps:
            nxt = []
            for el in current:
                for child in el:
                    if child.tag != tag:
                        continue
                    if filt is not None and child.get(filt[0]) != filt[1]:
                        continue
                    nxt.append(child)
            if not nxt:
                return []
            current = nxt
        return current

    def values(self, node) -> list[str]:
        out: list[str] = []
        for el in self.elements(node):
            if self.attr is not None:
                v = el.get(self.attr)
            else:
                v = el.text
            if v:
                v = v.strip()
                if v:
                    out.append(v)
        return out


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
    # 経過情報（中間書類の受付・発送）。1レコードあたり約26件と最も量が多い
    events: list[dict[str, str]] = field(default_factory=list)
    # PCT指定国
    designated_states: list[str] = field(default_factory=list)
    # 引用文献（cdocm）。起案単位に文献が繰り返す2段構造
    citations: list[dict[str, str]] = field(default_factory=list)
    # 審判の当事者（appealm）。役割つき
    parties: list[dict[str, str]] = field(default_factory=list)
    # Fターム（searchm）。テーマコード+タームを連結した形
    fterms: list[str] = field(default_factory=list)
    # ★明示的に対応付けた以外の**全項目**（パス → 値）。
    #   1つずつ列挙すると書き忘れても気づけないので、
    #   「拾い残しをゼロにする」ことを構造で担保する
    extras: dict[str, str] = field(default_factory=dict)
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
        # パス解析結果のキャッシュ（単純形は _Path、非対応は None）
        self._cache: dict[str, _Path | None] = {}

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

    def _compiled(self, path: str) -> _Path | None:
        """パスを1度だけ解析してキャッシュする。単純形でなければ None。"""
        if path in self._cache:
            return self._cache[path]
        p = _Path(path, self.ns)
        self._cache[path] = p if p.supported else None
        return self._cache[path]

    def _xp(self, node, path: str) -> list[str]:
        """パスの値を取る。単純形は直接走査、それ以外は lxml の XPath。"""
        fast = self._compiled(path)
        if fast is not None:
            return fast.values(node)
        try:
            res = node.xpath(path, namespaces=self.ns)
        except etree.XPathEvalError as e:
            raise ValueError(f"field_map のXPathが不正です: {path} ({e})") from None
        return [str(r).strip() for r in res if str(r).strip()]

    def _elems(self, node, path: str) -> list:
        """コンテナ要素を取る（出願人・IPCなどの繰り返し）。"""
        fast = self._compiled(path)
        if fast is not None:
            return fast.elements(node)
        return node.xpath(path, namespaces=self.ns)

    def _first(self, node, path: str) -> str | None:
        vals = self._xp(node, path)
        return vals[0] if vals else None

    def _people(self, base, spec: dict | None) -> list[dict[str, str]]:
        """出願人・代理人・発明者のような繰り返し要素をまとめて取る。"""
        if not spec:
            return []
        out: list[dict[str, str]] = []
        for i, el in enumerate(self._elems(base, spec["container"]), 1):
            row = {"seq": str(i)}
            for key in ("name", "id", "address"):
                if key in spec:
                    val = self._first(el, spec[key])
                    if val:
                        row[key] = val
            # ★コンテナ配下の残り（都道府県・請求人種別・代理人の人数など）も
            #   まとめて拾う。列挙方式だと世代差のたびに取りこぼす。
            #   XML期は address/text のように**入れ子**になるのでたどる
            stack = [(el, "")]
            while stack:
                node, prefix = stack.pop()
                for child in node:
                    q = etree.QName(child)
                    nm = (f"jp:{q.localname}" if q.namespace == self._JP_NS
                          else q.localname)
                    path = f"{prefix}{nm}"
                    if len(child):
                        stack.append((child, path + "/"))
                        continue
                    text = (child.text or "").strip()
                    if text and path not in row:
                        row[f"attr:{path}"] = text
            # ★XML期はコンテナが `applicant/addressbook[@lang='ja']` なので、
            #   都道府県・請求人種別のような **addressbook の兄弟**（＝親の子）が
            #   コンテナ配下の走査から漏れる。親側も1段だけ拾う
            parent = el.getparent()
            if parent is not None:
                for sib in parent:
                    if sib is el or len(sib):
                        continue
                    q2 = etree.QName(sib)
                    nm = (f"jp:{q2.localname}" if q2.namespace == self._JP_NS
                          else q2.localname)
                    text = (sib.text or "").strip()
                    key = f"attr:^{nm}"      # ^ は「親側の要素」の目印
                    if text and key not in row:
                        row[key] = text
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
            for el in self._elems(base, cont["path"]):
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

    # `/patent/<master>/` の外にデータを置くイメージ用の擬似マスタ名。
    # 実測: `P2005-99*.BIN` 6本が IPC遡及再分類データを ISOルート直下に置いている
    ROOT_MASTER = "(root)"

    def iter_records(
        self, iso_path: str | Path, master: str | None = None, limit: int = 0
    ) -> Iterator[SeiriRecord]:
        """1イメージの全レコードを順に返す。

        イメージは1本あたり最大1.5GB、1データファイルが約10MB。
        **ファイル単位で読み、レコードごとに解放する**ことでメモリを平坦に保つ。
        """
        with IsoImage(iso_path) as iso:
            if master == self.ROOT_MASTER:
                # ルート直下（master が付かない）のデータファイル。
                # ★これを拾わないと6本ぶん6.74GBが黙って落ちる
                data_members = [m for m in iso.backend.members()
                                if m.master is None and m.ext in EXT_PROFILE]
            else:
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
                for rec in self._parse_bytes(raw, profiles[profile], profile, mem, mst):
                    yield rec
                    n += 1
                    if limit and n >= limit:
                        return

    def _parse_bytes(
        self, raw: bytes, pcfg: dict, profile: str, member: IsoMember,
        master: str | None = None,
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
                found = self._elems(elem, base_path)
                if not found:
                    self._release(elem)
                    continue
                base = found[0]

            rec = SeiriRecord(
                profile=profile,
                # ★ルート直下のメンバーは master を持たない。呼び出し側の指定で補う
                #   （補わないと `(root)` の分岐に入らず、6.74GBが黙って落ちる）
                master=member.master or master or "",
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
            rec.events = self._events(base, pcfg.get("events"))
            if "designated_states" in pcfg:
                rec.designated_states = self._xp(base, pcfg["designated_states"])
            rec.citations = self._citations(base, pcfg.get("citations"))
            rec.fterms = self._fterms(base, pcfg.get("fterm"))
            rec.parties = self._parties(base, pcfg.get("parties"))
            rec.extras = self._extras(base, pcfg)
            if "ipc" in pcfg:
                rec.ipc = self._ipc(base, pcfg["ipc"])
            if "ipc_flat" in pcfg:
                rec.ipc += self._ipc_flat(base, pcfg["ipc_flat"])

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

    def _events(self, base, specs: list[dict] | None) -> list[dict[str, str]]:
        """経過情報を取る。受付・発送・国内処理で要素名が違うので設定は配列で持つ。

        ★XML期は要素名に `m-` が付く（`m-intermediate-code` など）。
          SGML期と同じ名前で書くと1件も取れないまま静かに終わる。
        """
        if not specs:
            return []
        out: list[dict[str, str]] = []
        for spec in specs:
            for el in self._elems(base, spec["container"]):
                code = self._first(el, spec["code"])
                date_s = self._first(el, spec["date"])
                if not code and not date_s:
                    continue
                # ★コンテナ配下の子要素を**全部**拾う。
                #   専用列(code/date)以外を列挙で書くと、世代差や仕様変更のたびに
                #   取りこぼす。まとめて持っておき、常用するものだけ後から昇格させる
                attrs: dict[str, str] = {}
                for child in el:
                    name = etree.QName(child).localname
                    text = (child.text or "").strip()
                    if text and name not in attrs:
                        attrs[name] = text
                out.append({
                    "direction": spec["direction"],
                    "code": code or "",
                    "date": date_s or "",
                    "attributes": attrs,
                })
        return out

    _JP_NS = "http://www.jpo.go.jp"

    def _consumed(self, pcfg: dict) -> tuple[str, ...]:
        """そのプロファイルが**実際に**専用処理で拾っているコンテナ。

        ★固定リストにしていたのが誤りだった。
          `opponent-or-attorney-info`（異議申立）を一律で除外したところ、
          当事者設定を持たない appm では**どこも拾わなくなり**、
          取得率が100%→92.2%に落ちた。
          「除外するのは、実際に別経路で拾っているものだけ」にする。
        """
        conts: list[str] = []
        for key in ("applicants", "agents", "inventors", "priorities", "fterm"):
            spec = pcfg.get(key)
            if spec:
                conts.append(spec["container"].split("[")[0])
        for spec in pcfg.get("events", []) + pcfg.get("parties", []):
            conts.append(spec["container"].split("[")[0])
        spec = pcfg.get("citations")
        if spec:
            conts.append(spec["container"].split("[")[0])
        for c in (pcfg.get("ipc") or {}).get("containers", []):
            conts.append(c["path"].split("[")[0])
        # 先頭セグメントで判定する（親ごと除外される事故を防ぐため完全一致寄りにする）
        return tuple(dict.fromkeys(conts))

    def _extras(self, base, pcfg: dict) -> dict[str, str]:
        """明示マッピング以外の葉要素を、パスをキーにして全部拾う。

        ★これが「項目の取りこぼしゼロ」の担保。
          115項目を1行ずつ書く方式だと、書き忘れても静かに欠けるだけで気づけない。
          専用の取り出しがあるコンテナ配下は二重に拾わないよう除外する。
        """
        mapped = {p.replace("/text()", "").split("[")[0]
                  for p in pcfg.get("fields", {}).values()}
        consumed = self._consumed(pcfg)
        out: dict[str, str] = {}
        stack = [(base, "")]
        while stack:
            node, prefix = stack.pop()
            for child in node:
                q = etree.QName(child)
                # ★実データと同じ表記でパスを作る（XML期は jp: が付く要素がある）。
                #   localname だけにすると、どのパスを拾えたのか照合できない
                name = (f"jp:{q.localname}" if q.namespace == self._JP_NS
                        else q.localname)
                path = f"{prefix}{name}"
                if any(path == c or path.startswith(c + "/") or c.startswith(path + "/")
                       for c in consumed):
                    # 専用処理が拾っているコンテナ（とその途中経路）はここでは拾わない
                    if any(path == c or path.startswith(c + "/") for c in consumed):
                        continue
                if len(child):
                    stack.append((child, path + "/"))
                    continue
                text = (child.text or "").strip()
                if text and path not in mapped and path not in out:
                    out[path] = text
        return out

    # "C07K   1/04        20060101AFI" → コード / 版数日 / 筆頭か
    _FLAT_IPC = re.compile(r"^(?P<code>\S+\s*\S*?)\s{2,}(?P<ver>\d{8})(?P<mark>[A-Z]{3})")

    def _ipc_flat(self, base, spec: dict) -> list[tuple[str, str, bool]]:
        """分解されていないIPC文字列を切り出す。

        ipcm とルート直下BINはこの形式。appm/searchm の6要素分解とは別物で、
        1つの文字列にコード・版数日・筆頭/付加(AFI/ALI)が詰まっている。
        """
        out: list[tuple[str, str, bool]] = []
        seen: set[tuple[str, str]] = set()
        for key, primary in (("primary", True), ("secondary", False)):
            if key not in spec:
                continue
            for raw in self._xp(base, spec[key]):
                m = self._FLAT_IPC.match(raw)
                if m:
                    code = re.sub(r"\s+", "", m.group("code"))
                    is_primary = m.group("mark").startswith("AF")
                else:
                    code, is_primary = re.sub(r"\s+", "", raw), primary
                if not code:
                    continue
                k = (code, "reclassified")
                if k in seen:
                    continue
                seen.add(k)
                out.append((code, "reclassified", is_primary))
        return out

    def _parties(self, base, specs: list[dict] | None) -> list[dict[str, str]]:
        """審判の当事者を役割つきで取る。

        請求人・被請求人・異議申立人・通常実施権者・代理人が
        それぞれ別の要素に入っているので、設定は配列で持つ。
        """
        if not specs:
            return []
        out: list[dict[str, str]] = []
        for spec in specs:
            for i, el in enumerate(self._elems(base, spec["container"]), 1):
                row = {"role": spec["role"], "seq": str(i)}
                for child in el:
                    name = etree.QName(child).localname
                    text = (child.text or "").strip()
                    if not text:
                        continue
                    if name == "name":
                        row["name"] = text
                    elif name == "address":
                        row["address"] = text
                    elif name == "identification-number":
                        row["id"] = text
                    else:
                        # 残り（代理人種別・資格など）も取りこぼさない
                        row[f"attr:{name}"] = text
                parent = el.getparent()
                if parent is not None:
                    for sib in parent:
                        if sib is el or len(sib):
                            continue
                        nm = etree.QName(sib).localname
                        text = (sib.text or "").strip()
                        if text and f"attr:^{nm}" not in row:
                            row[f"attr:^{nm}"] = text
                if row.get("name") or row.get("id"):
                    out.append(row)
        return out

    def _citations(self, base, spec: dict | None) -> list[dict[str, str]]:
        """引用文献。**起案(cited-remain-data-info)ごとに文献が繰り返す2段構造**。

        起案日と引用種別は起案単位、文献番号は文献単位にある。
        起案の属性を各文献へ配ってフラットにする（1引用ペア=1行にするため）。
        """
        if not spec:
            return []
        out: list[dict[str, str]] = []
        for grp in self._elems(base, spec["container"]):
            ctype = self._first(grp, spec["citation_type"]) or ""
            drafted = self._first(grp, spec["drafted_date"]) or ""
            for doc in self._xp(grp, spec["document"]):
                out.append({"document": doc, "citation_type": ctype, "drafted_date": drafted})
        return out

    def _fterms(self, base, spec: dict | None) -> list[str]:
        """Fターム。**テーマコード(5桁)とターム(4桁)が別要素**なので連結する。

        例: theme-code=3D001 / F-term=AA02 → "3D001AA02"
        片方だけでは分類として意味を成さない。
        """
        if not spec:
            return []
        out: list[str] = []
        for el in self._elems(base, spec["container"]):
            theme = self._first(el, spec["theme"])
            term = self._first(el, spec["term"])
            if theme and term:
                out.append(f"{theme}{term}")
        return out

    def _priorities(self, base, spec: dict | None) -> list[dict[str, str]]:
        if not spec:
            return []
        out: list[dict[str, str]] = []
        for el in self._elems(base, spec["container"]):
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
