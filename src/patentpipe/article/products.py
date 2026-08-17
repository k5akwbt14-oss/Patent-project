"""製品群レイヤ（報告セグメントより一段細かい「製品」で数える）。

## セグメント層との違い

    報告セグメント(segments.py)  … 3区分。IRの営業利益と並べるための層。サブクラス(4桁)止まり
    製品群(ここ)                 … 会社が製品として語る単位。メイングループ／サブグループまで見る

分ける理由は粒度が足りないから。日東電工の場合、`B01D`（分離）1つの中に
**水処理膜（ヒューマンライフ）と多孔膜（インダストリアルテープ）が同居**していて、
4桁では違うセグメントの製品すら分けられない。逆にセグメント層を細かくすると、
IRの営業利益（3区分でしか開示されない）と並べられなくなる。**両方要る。**

## コードの粒度は書き方で決まる（自動判定）

    G02B      4桁      → サブクラス全体
    B01D71    5桁以上  → メイングループ完全一致（`B01D7` や `B01D710` には当たらない）
    G02B5/3   `/`入り  → サブグループの接頭辞（G02B5/30, G02B5/3033 …）

接頭辞の素朴なマッチにしていないのは、`C12N1` が `C12N15/11` に当たってしまうため。
メイングループは**境界まで見て**比べる。

## 割り当て

1出願1製品群。当たったコード数を票として数え、最多票が勝つ。同票は priority の
小さい方。1つも当たらなければ「6製品群以外」（表は代表製品しか定義しないので、
ここは**必ず出る**。0になったら表が広すぎる）。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import polars as pl
import yaml

from ..config import config_dir

UNMATCHED_ID = "_unmatched"
DEFAULT_UNMATCHED = "6製品群以外"

_SUBCLASS = re.compile(r"^[A-H][0-9]{2}[A-Z]$")
_MAINGROUP = re.compile(r"^[A-H][0-9]{2}[A-Z][0-9]+$")
_SPLIT = re.compile(r"^([A-H][0-9]{2}[A-Z])([0-9]+)?(?:/(.*))?$")


class ProductMapError(ValueError):
    """製品表が壊れている（重複・空・書式違反）。読み込み時に落とす。"""


def normalize(code: str | None) -> str:
    """`G02B 5/30` も `g02b5/30` も `G02B5/30` に揃える。"""
    if not code:
        return ""
    return code.replace(" ", "").replace("　", "").upper()


def _parts(code: str) -> tuple[str, str, str]:
    """正規化済みコード → (サブクラス, メイングループ, フルコード)。"""
    m = _SPLIT.match(code)
    if not m:
        return "", "", code
    sub, grp = m.group(1), m.group(2) or ""
    return sub, (sub + grp if grp else ""), code


@dataclass(frozen=True)
class SubGroup:
    """中項目（大項目の中の製品ライン）。

    大項目はIPCだけで割れるが、**中項目は割れないことが多い**。偏光フィルムも
    表面保護フィルムも同じ `C09J` / `G02B` に乗るので、コードだけ見ると同じ物になる。
    そこで発明の名称の語（`title_any`）を併用する。どちらか片方だけでも書ける。

    判定は「コードで当たった本数 + 名称で当たった語数」を票として数える。
    """
    id: str
    name: str
    priority: int
    codes: tuple[str, ...] = ()
    title_any: tuple[str, ...] = ()
    note: str = ""

    def votes(self, codes: list[str], title: str) -> int:
        n = 0
        for c in codes:
            sub, grp, full = _parts(c)
            for spec in self.codes:
                if (_SUBCLASS.fullmatch(spec) and sub == spec) \
                        or (_MAINGROUP.fullmatch(spec) and grp == spec) \
                        or (not _SUBCLASS.fullmatch(spec) and not _MAINGROUP.fullmatch(spec)
                            and full.startswith(spec)):
                    n += 1
                    break
        t = (title or "").replace(" ", "").replace("　", "")
        n += sum(1 for kw in self.title_any if kw in t)
        return n


@dataclass(frozen=True)
class ProductGroup:
    id: str
    name: str
    segment: str
    priority: int
    codes: tuple[str, ...]
    note: str = ""
    # 中項目。空なら大項目までしか掘らない（主役の大項目だけ埋めればよい）
    subgroups: tuple[SubGroup, ...] = ()

    def matches(self, code: str) -> int:
        """このコードが当たる本数（0 or 1）。粒度は表の書き方で決まる。"""
        sub, grp, full = _parts(code)
        for c in self.codes:
            if _SUBCLASS.fullmatch(c):
                if sub == c:
                    return 1
            elif _MAINGROUP.fullmatch(c):
                if grp == c:
                    return 1
            elif full.startswith(c):
                return 1
        return 0


@dataclass(frozen=True)
class ProductMap:
    company: str
    groups: tuple[ProductGroup, ...]
    unmatched_name: str = DEFAULT_UNMATCHED
    updated: str = ""
    source: str = ""

    def name_of(self, gid: str) -> str:
        if gid == UNMATCHED_ID:
            return self.unmatched_name
        for g in self.groups:
            if g.id == gid:
                return g.name
        return gid

    def order(self, include_unmatched: bool = True) -> list[str]:
        ids = [g.id for g in sorted(self.groups, key=lambda g: (g.priority, g.id))]
        return ids + [UNMATCHED_ID] if include_unmatched else ids

    def assign_code(self, code: str) -> str | None:
        """1コード → 製品群ID。当たらなければ None。同時に当たれば priority 順。"""
        c = normalize(code)
        hits = [g for g in self.groups if g.matches(c)]
        if not hits:
            return None
        return min(hits, key=lambda g: (g.priority, g.id)).id


def products_dir() -> Path:
    return config_dir() / "products"


def load_product_map(path_or_name: str | Path) -> ProductMap:
    """製品表YAMLを読む。名前だけ渡すと `config/products/<name>.yaml`。"""
    p = Path(path_or_name)
    if not p.suffix:
        p = products_dir() / f"{p.name}.yaml"
    if not p.exists():
        raise ProductMapError(f"製品表が無い: {p}")
    raw = yaml.safe_load(p.read_text(encoding="utf-8")) or {}

    groups: list[ProductGroup] = []
    seen_ids: set[str] = set()
    seen_codes: dict[str, str] = {}
    for i, item in enumerate(raw.get("groups") or []):
        gid = str(item.get("id") or "").strip()
        name = str(item.get("name") or "").strip()
        if not gid or not name:
            raise ProductMapError(f"{p}: groups[{i}] に id / name が無い")
        if gid == UNMATCHED_ID:
            raise ProductMapError(f"{p}: '{gid}' は予約済みのID")
        if gid in seen_ids:
            raise ProductMapError(f"{p}: id '{gid}' が重複している")
        seen_ids.add(gid)

        codes: list[str] = []
        for c in item.get("codes") or []:
            cc = normalize(c)
            if not (_SUBCLASS.fullmatch(cc) or _MAINGROUP.fullmatch(cc)
                    or _SPLIT.match(cc)):
                raise ProductMapError(
                    f"{p}: '{c}' はIPCコードとして読めない。"
                    f"書ける形は G02B / B01D71 / G02B5/3 の3通り")
            # 同じコードが2群に居ると、票が割れて割り当てが再現しなくなる。
            # ★ただし粒度違いの包含（G02B と G02B5/3）はここでは検出できない。
            #   表を書くときは同じサブクラスを2群にまたがせないこと。
            if cc in seen_codes:
                raise ProductMapError(
                    f"{p}: コード {cc} が '{seen_codes[cc]}' と '{gid}' の両方に居る")
            seen_codes[cc] = gid
            codes.append(cc)
        if not codes:
            raise ProductMapError(f"{p}: groups[{i}] '{gid}' に codes が無い")

        subs: list[SubGroup] = []
        seen_sub: set[str] = set()
        for j, s in enumerate(item.get("subgroups") or []):
            sid = str(s.get("id") or "").strip()
            sname = str(s.get("name") or "").strip()
            if not sid or not sname:
                raise ProductMapError(f"{p}: {gid}.subgroups[{j}] に id / name が無い")
            if sid in seen_sub:
                raise ProductMapError(f"{p}: {gid} の中項目id '{sid}' が重複している")
            seen_sub.add(sid)
            scodes = [normalize(c) for c in (s.get("codes") or [])]
            kws = tuple(str(k).replace(" ", "") for k in (s.get("title_any") or []))
            if not scodes and not kws:
                raise ProductMapError(
                    f"{p}: {gid}.{sid} に codes も title_any も無い。"
                    f"中項目はどちらか一方だけでも書けるが、両方空では判定できない")
            subs.append(SubGroup(id=sid, name=sname,
                                 priority=int(s.get("priority", j + 1)),
                                 codes=tuple(scodes), title_any=kws,
                                 note=str(s.get("note") or "")))

        groups.append(ProductGroup(
            id=gid, name=name,
            segment=str(item.get("segment") or ""),
            priority=int(item.get("priority", i + 1)),
            codes=tuple(codes), note=str(item.get("note") or ""),
            subgroups=tuple(subs),
        ))
    if not groups:
        raise ProductMapError(f"{p}: groups が空")

    return ProductMap(
        company=str(raw.get("company") or ""),
        groups=tuple(groups),
        unmatched_name=str(raw.get("unmatched_name") or DEFAULT_UNMATCHED),
        updated=str(raw.get("updated") or ""),
        source=str(raw.get("source") or ""),
    )


# ---------------------------------------------------------------------------
# 割り当てと集計
# ---------------------------------------------------------------------------

def assign(frame: pl.DataFrame, pmap: ProductMap) -> pl.DataFrame:
    """フレームに `product_id` / `product_name` / `product_segment` を足す。

    入力は `views.COMPANY_FRAME_SCHEMA` のフレーム。`ipc_codes`（全IPCの配列）を使う。
    `ipc_primary` は見ない（付与率37%で偏っているため。segments.py 冒頭に実測）。
    """
    seg_of = {g.id: g.segment for g in pmap.groups}
    seg_of[UNMATCHED_ID] = ""
    names = {g.id: g.name for g in pmap.groups}
    names[UNMATCHED_ID] = pmap.unmatched_name
    prio = {g.id: g.priority for g in pmap.groups}
    prio[UNMATCHED_ID] = max(prio.values(), default=0) + 1

    if frame.height == 0:
        return frame.with_columns(
            pl.lit(None, dtype=pl.Utf8).alias("product_id"),
            pl.lit(None, dtype=pl.Utf8).alias("product_name"),
            pl.lit(None, dtype=pl.Utf8).alias("product_segment"),
        )

    # コードの異なり値だけを判定する。出願×コードの全行に正規表現を当てると
    # 数百万回の突合になるが、異なりコードは数千しかない。
    codes = (frame.select("ipc_codes").explode("ipc_codes", empty_as_null=False)
             .drop_nulls().unique().get_column("ipc_codes").to_list())
    lookup = {c: gid for c in codes if (gid := pmap.assign_code(c))}
    if not lookup:
        # 1コードも当たらない。`replace_strict` に空の対応表は渡せないので先に返す。
        # 「該当ゼロ」は表が狭すぎるときに普通に起きるので、例外にはしない。
        return frame.with_columns(
            pl.lit(UNMATCHED_ID).alias("product_id"),
            pl.lit(pmap.unmatched_name).alias("product_name"),
            pl.lit("").alias("product_segment"),
        )

    votes = (
        frame.select("application_number", "ipc_codes")
        .unique(subset=["application_number"])
        .filter(pl.col("ipc_codes").list.len() > 0)
        .explode("ipc_codes", empty_as_null=False)
        .with_columns(pl.col("ipc_codes").replace_strict(lookup, default=None)
                      .alias("product_id"))
        .drop_nulls("product_id")
        .group_by("application_number", "product_id")
        .agg(pl.col("ipc_codes").n_unique().alias("votes"))
        .with_columns(pl.col("product_id").replace_strict(prio).cast(pl.Int64).alias("p"))
        .sort(["application_number", "votes", "p", "product_id"],
              descending=[False, True, False, False])
        .group_by("application_number")
        .agg(pl.col("product_id").first())
    )

    return (
        frame.join(votes, on="application_number", how="left")
        .with_columns(pl.col("product_id").fill_null(UNMATCHED_ID))
        .with_columns(
            pl.col("product_id").replace_strict(names, default=pmap.unmatched_name)
              .alias("product_name"),
            pl.col("product_id").replace_strict(seg_of, default="").alias("product_segment"),
        )
    )


def composition(frame: pl.DataFrame, pmap: ProductMap,
                matched_only: bool = False) -> pl.DataFrame:
    """出願年 × 製品群の件数と構成比。

    `matched_only=True` で「6製品群以外」を母数から外す。既定は含める
    （**外すと構成比が実態より大きく見える**ため。会社の全出願に対する
    「この製品群がどれだけを占めるか」を出したいときは既定のまま使う）。
    """
    a = assign(frame, pmap).unique("application_number")
    if matched_only:
        a = a.filter(pl.col("product_id") != UNMATCHED_ID)
    if a.height == 0:
        return pl.DataFrame(schema={"application_year": pl.Int64, "product_id": pl.Utf8,
                                    "product_name": pl.Utf8, "product_segment": pl.Utf8,
                                    "n": pl.Int64, "share": pl.Float64})
    g = (a.group_by("application_year", "product_id", "product_name", "product_segment")
         .agg(pl.len().alias("n")))
    total = g.group_by("application_year").agg(pl.col("n").sum().alias("d"))
    return (g.join(total, on="application_year")
            .with_columns((pl.col("n") / pl.col("d") * 100).alias("share"))
            .drop("d")
            .sort(["application_year", "product_id"]))


def assign_sub(frame: pl.DataFrame, pmap: ProductMap, group_id: str) -> pl.DataFrame:
    """中項目を割り当てる。**会社全体から拾う**（2026-08-17 A案）。

    ## なぜ「大項目の中だけ」で数えないのか（実測で決めた）

    最初は大項目の入れ子として実装した。だが実データで測ると**中項目は大項目を
    またぐ**。大項目はIPC（＝材料の分類）で決まり、中項目は用途（＝製品ライン）で
    決まるからで、同じ製品でもIPCは材料側に付く。

        表面保護フィルム 600件 → 486件(81%)がインダストリアルテープ側（IPCが C09J）
        透明導電フィルム 519件 → 359件(69%)がインダストリアルテープ側

    大項目の中だけで数えると、表面保護フィルムは 600件 → 45件 に化ける。
    製品ラインとして正しくないので、**中項目は会社全体を母数に拾う**ことにした。
    大項目と中項目は「入れ子」ではなく「別の切り口」である。

    ★用途で正確に切るには明細書本文が要る（例:「車載」は発明の名称には全期間で
      26件しか出てこない。特許の題名に用途は書かれない）。本文データが入ったら
      ここを名称マッチから本文マッチに差し替える。

    どの中項目にも当たらなければ `UNMATCHED_ID` /「<大項目名>の中項目以外」。
    """
    g = next((x for x in pmap.groups if x.id == group_id), None)
    if g is None:
        raise ProductMapError(f"大項目 '{group_id}' が表に無い")
    if not g.subgroups:
        raise ProductMapError(
            f"大項目 '{g.name}' に中項目(subgroups)が書かれていない。"
            f"config/products/*.yaml に足すこと")

    a = frame.unique("application_number")
    other = f"{g.name}の中項目以外"
    if a.height == 0:
        return a.with_columns(pl.lit(None, dtype=pl.Utf8).alias("subproduct_id"),
                              pl.lit(None, dtype=pl.Utf8).alias("subproduct_name"))

    has_title = "invention_title" in a.columns
    rows = a.select(["application_number", "ipc_codes"]
                    + (["invention_title"] if has_title else [])).iter_rows()
    out_id, out_name = [], []
    subs = sorted(g.subgroups, key=lambda s: (s.priority, s.id))
    for row in rows:
        codes = [normalize(c) for c in (row[1] or [])]
        title = row[2] if has_title else ""
        best, best_v = None, 0
        for s in subs:                      # 同票なら priority 順で先に見た方が残る
            v = s.votes(codes, title)
            if v > best_v:
                best, best_v = s, v
        out_id.append(best.id if best else UNMATCHED_ID)
        out_name.append(best.name if best else other)
    return a.with_columns(pl.Series("subproduct_id", out_id, dtype=pl.Utf8),
                          pl.Series("subproduct_name", out_name, dtype=pl.Utf8))


def sub_composition(frame: pl.DataFrame, pmap: ProductMap,
                    group_id: str) -> pl.DataFrame:
    """出願年 × 中項目の件数と構成比。

    **母数は会社のその年の出願数**（大項目の中ではない。`assign_sub` の説明を参照）。
    「この製品ラインが会社全体のどれだけを占めるか」を年で追える形にしている。
    """
    a = assign_sub(frame, pmap, group_id)
    if a.height == 0:
        return pl.DataFrame(schema={"application_year": pl.Int64,
                                    "subproduct_id": pl.Utf8, "subproduct_name": pl.Utf8,
                                    "n": pl.Int64, "share": pl.Float64})
    g = (a.group_by("application_year", "subproduct_id", "subproduct_name")
         .agg(pl.len().alias("n")))
    total = g.group_by("application_year").agg(pl.col("n").sum().alias("d"))
    return (g.join(total, on="application_year")
            .with_columns((pl.col("n") / pl.col("d") * 100).alias("share"))
            .drop("d")
            .sort(["application_year", "subproduct_id"]))


def coverage(frame: pl.DataFrame, pmap: ProductMap) -> pl.DataFrame:
    """製品群ごとの総件数と、「6製品群以外」がどれだけ残ったか。表を育てる材料。"""
    a = assign(frame, pmap).unique("application_number")
    return (a.group_by("product_id", "product_name", "product_segment")
            .agg(pl.len().alias("n"))
            .with_columns((pl.col("n") / a.height * 100).alias("share"))
            .sort("n", descending=True))
