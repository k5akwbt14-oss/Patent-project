"""IPC → 事業セグメントの対応表と、1出願1セグメントの割り当て。

記事「利益の9割を稼ぐ事業に、特許は集中していなかった」の土台。
利益はセグメント別にしか公表されないので、**特許側も同じ土俵に載せる**必要がある。

## 対応表は外部YAML（`config/segments/<company>.yaml`）
機械が決められる部分ではない。IRの製品説明とIPCの定義を突き合わせて人が書く。
書き換えたらグラフが変わる、という関係を保つためコードには埋め込まない。

## 割り当て規則（ここが設計の肝）

記事仕様は「**筆頭IPCで1セグメントに割り当てる**（複数割当・按分はしない）」だった。
1出願1セグメントは守る。しかし**筆頭IPCは使わない**。実測でそうせざるを得なかった。

### なぜ筆頭IPCを使わないか（2026-08-17 実測・日東電工 22,867件）

`is_primary` が立っている出願は**全体の37.0%**しかない。年別では

    1991-2012年  32〜52%      2013-2017年  61〜84%      2018年以降  ほぼ0%

しかも欠け方が**ランダムでない**。筆頭マークの出所は整理標準化データの公報レコードで、
これは2001-04〜2019-09の週次イメージ。1991年出願にこのレコードが付くのは
「2001年以降もまだ処理が続いていた案件」だけなので、**古い年ほど生き残りバイアス**が乗る。

実際、筆頭IPCだけで構成比を出すと C09J（粘着剤＝インダストリアルテープの中核）が
1991-2013年に **0.7〜5.6%** としか出ない。全IPCで数えると同じ年が **11〜31%**。
**5〜10倍ちがう。** これは記事の結論（主力事業に特許が集中していたか）を反転させる差なので、
「仕様に書いてあるから」で筆頭IPCを採ることはできない。

### 採る規則: セグメント単位の多数決

    1. その出願に付いた IPC コードを**全部**サブクラス(4桁)に丸める
    2. サブクラス → セグメントを引き、**コード数を票**として数える
    3. 最多票のセグメントに割り当てる（1出願1セグメント・按分なし）
    4. 同票は YAML の `priority` が小さい方が勝つ
    5. どのサブクラスも表に無ければ「その他」

サブクラスの最頻値を採ってからセグメントを引く、ではない。**票はセグメントで数える。**
偏光板の出願は G02B5(光学要素) / G02F1(液晶) / C09J7(粘着) / B32B(積層体) に散る。
サブクラスで数えると4分の1ずつの同票になり、コード昇順で C09J（テープ）に落ちる。
セグメントで数えれば G02B と G02F が同じオプトロニクスに合流して 2対1 で勝つ。
実測でも「偏光」を名称に含む2,161件のうち、サブクラス最頻だと G02B に落ちるのは38.2%、
セグメント票なら（下の `--check` で確認できる）大幅に上がる。

### 粒度はサブクラス(4桁)固定
IPCは60年のあいだに何度も改訂されている。メイングループ以下は新設・廃止・移動が起きるので、
長期の時系列比較には耐えない。サブクラスなら比較的安定している（記事仕様の指示でもある）。
※分野の**提案**（`fields_suggest.py`）はメイングループで切る。あちらは製品群を見つける道具で、
  60年の時系列を作る道具ではない。目的が違うので粒度も違う。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import polars as pl
import yaml

from ..config import config_dir

# 表に載っていないサブクラスの落ち先。名前はYAMLで変えられる
DEFAULT_OTHER = "その他"
OTHER_ID = "_other"
# 分類が1つも付いていない出願（2018年以降はこれが大半）
UNCLASSIFIED_ID = "_unclassified"
DEFAULT_UNCLASSIFIED = "分類なし"

_SUBCLASS = re.compile(r"^([A-H][0-9]{2}[A-Z])")


def subclass_of(code: str | None) -> str | None:
    """IPCコード → サブクラス(4桁)。`G02B 5/30` も `G02B5/30` も `G02B`。"""
    if not code:
        return None
    m = _SUBCLASS.match(code.replace(" ", "").replace("　", "").upper())
    return m.group(1) if m else None


@dataclass(frozen=True)
class Segment:
    id: str
    name: str
    priority: int
    subclasses: tuple[str, ...]
    note: str = ""
    # IR側の**過去の呼称**。会社はセグメント名を数年おきに変える
    # （日東電工: ライフサイエンス FY2016-2021 → ヒューマンライフ FY2022-）。
    # ここに書いておかないと、区分が変わった年だけ利益側が空欄になる。
    ir_names: tuple[str, ...] = ()


@dataclass(frozen=True)
class SegmentMap:
    company: str
    segments: tuple[Segment, ...]
    other_name: str = DEFAULT_OTHER
    unclassified_name: str = DEFAULT_UNCLASSIFIED
    updated: str = ""
    source: str = ""

    @property
    def lookup(self) -> dict[str, str]:
        """サブクラス → セグメントID。"""
        return {sc: s.id for s in self.segments for sc in s.subclasses}

    @property
    def priority(self) -> dict[str, int]:
        return {s.id: s.priority for s in self.segments}

    @property
    def ir_lookup(self) -> dict[str, str]:
        """IRのセグメント名（現行・過去とも） → 表示名。

        `その他` はIR側にもある（報告セグメント外の事業）。特許側の「その他」
        （事業を特定できるIPCが無い）とは意味が違うが、どちらも残余なので
        同じ名前に寄せる。**この同一視は図の注記に出すこと。**
        """
        out = {s.name: s.name for s in self.segments}
        for s in self.segments:
            for alias in s.ir_names:
                out[alias] = s.name
        out.setdefault(self.other_name, self.other_name)
        return out

    def name_of(self, segment_id: str) -> str:
        if segment_id == OTHER_ID:
            return self.other_name
        if segment_id == UNCLASSIFIED_ID:
            return self.unclassified_name
        for s in self.segments:
            if s.id == segment_id:
                return s.name
        return segment_id

    def order(self, include_other: bool = True) -> list[str]:
        """凡例・積み上げの順序（priority順、最後に その他 / 分類なし）。"""
        ids = [s.id for s in sorted(self.segments, key=lambda s: (s.priority, s.id))]
        return ids + [OTHER_ID, UNCLASSIFIED_ID] if include_other else ids


class SegmentMapError(ValueError):
    """対応表が壊れている（重複・空・書式違反）。読み込み時に落とす。"""


def segments_dir() -> Path:
    return config_dir() / "segments"


def load_segment_map(path_or_name: str | Path) -> SegmentMap:
    """対応表YAMLを読む。名前だけ渡すと `config/segments/<name>.yaml`。

    **壊れた表は静かに通さない。** 同じサブクラスが2つのセグメントに現れたら、
    割り当ては辞書の順序に依存して再現しなくなる。ここで落とす。
    """
    p = Path(path_or_name)
    if not p.suffix:
        p = segments_dir() / f"{p.name}.yaml"
    if not p.exists():
        raise SegmentMapError(f"対応表が無い: {p}")
    raw = yaml.safe_load(p.read_text(encoding="utf-8")) or {}

    segs: list[Segment] = []
    seen: dict[str, str] = {}
    for i, item in enumerate(raw.get("segments") or []):
        sid = str(item.get("id") or "").strip()
        name = str(item.get("name") or "").strip()
        if not sid or not name:
            raise SegmentMapError(f"{p}: segments[{i}] に id / name が無い")
        if sid in {OTHER_ID, UNCLASSIFIED_ID}:
            raise SegmentMapError(f"{p}: '{sid}' は予約済みのID")
        codes: list[str] = []
        for c in item.get("subclasses") or []:
            sc = str(c).replace(" ", "").upper()
            if not _SUBCLASS.fullmatch(sc):
                raise SegmentMapError(
                    f"{p}: '{c}' はIPCサブクラス(4桁 例 G02B)ではない。"
                    f"メイングループ(G02B5)やセクション(G)は書けない")
            if sc in seen:
                raise SegmentMapError(
                    f"{p}: サブクラス {sc} が '{seen[sc]}' と '{sid}' の両方に居る。"
                    f"1出願1セグメントにするため、どちらか一方に決めること")
            seen[sc] = sid
            codes.append(sc)
        segs.append(Segment(
            id=sid, name=name,
            priority=int(item.get("priority", i + 1)),
            subclasses=tuple(codes), note=str(item.get("note") or ""),
            ir_names=tuple(str(x) for x in (item.get("ir_names") or [])),
        ))
    if not segs:
        raise SegmentMapError(f"{p}: segments が空")

    return SegmentMap(
        company=str(raw.get("company") or ""),
        segments=tuple(segs),
        other_name=str(raw.get("other_name") or DEFAULT_OTHER),
        unclassified_name=str(raw.get("unclassified_name") or DEFAULT_UNCLASSIFIED),
        updated=str(raw.get("updated") or ""),
        source=str(raw.get("source") or ""),
    )


# ---------------------------------------------------------------------------
# 割り当て
# ---------------------------------------------------------------------------

def assign(frame: pl.DataFrame, smap: SegmentMap) -> pl.DataFrame:
    """フレームに `segment_id` / `segment_name` を足す（1出願1セグメント）。

    入力は `views.COMPANY_FRAME_SCHEMA` のフレーム。`ipc_codes`（全IPCの配列）を使う。
    `ipc_primary` は**見ない**（モジュール冒頭の理由）。

    票の数え方は「そのセグメントに属する**異なりサブクラス数**」ではなく
    「**異なりIPCコード数**」。G02B5/30 と G02B5/22 が付いていれば2票入る。
    出願がその分野をどれだけ細かく押さえているかを反映させたいため。
    """
    if frame.height == 0:
        return frame.with_columns(
            pl.lit(None, dtype=pl.Utf8).alias("segment_id"),
            pl.lit(None, dtype=pl.Utf8).alias("segment_name"),
        )

    lookup, prio = smap.lookup, smap.priority
    # 表に無いサブクラスは その他。その他は必ず最後に負ける（同票なら本業側を採る）
    worst = max(prio.values(), default=0) + 1

    votes = (
        frame.select("application_number", "ipc_codes")
        .unique(subset=["application_number"])
        # 分類なしの出願は先に落とす。空リストの explode は Polars 2.0 で挙動が
        # 変わる（null行になる→行が消える）ので、どちらの版でも同じ結果になるよう
        # 空を排除したうえで `empty_as_null` を明示する。
        .filter(pl.col("ipc_codes").list.len() > 0)
        .explode("ipc_codes", empty_as_null=False)
        .with_columns(
            pl.col("ipc_codes").map_elements(subclass_of, return_dtype=pl.Utf8).alias("sc"))
        .drop_nulls("sc")
        .with_columns(
            pl.col("sc").replace_strict(lookup, default=OTHER_ID).alias("segment_id"))
        .group_by("application_number", "segment_id")
        .agg(pl.col("ipc_codes").n_unique().alias("votes"))
        .with_columns(
            pl.col("segment_id").replace_strict(prio, default=worst)
              .cast(pl.Int64).alias("prio"))
        .sort(["application_number", "votes", "prio", "segment_id"],
              descending=[False, True, False, False])
        .group_by("application_number")
        .agg(pl.col("segment_id").first())
    )

    names = {s.id: s.name for s in smap.segments}
    names[OTHER_ID] = smap.other_name
    names[UNCLASSIFIED_ID] = smap.unclassified_name
    return (
        frame.join(votes, on="application_number", how="left")
        .with_columns(pl.col("segment_id").fill_null(UNCLASSIFIED_ID))
        .with_columns(
            pl.col("segment_id").replace_strict(names, default=smap.other_name)
              .alias("segment_name"))
    )


def composition(frame: pl.DataFrame, smap: SegmentMap,
                classified_only: bool = True) -> pl.DataFrame:
    """出願年 × セグメントの件数と構成比。G1 の元表。

    `classified_only=True` なら **分類が付いている出願だけ**を母数にする。
    2018年以降はIPCが付いていないので、混ぜると構成比が「分類なし100%」に潰れる。
    偽の推移を描くくらいなら、その年を落として「ここから先はデータが無い」と言う。

    戻り値の列: application_year / segment_id / segment_name / n / share /
                year_total（その年の母数）
    """
    df = assign(frame, smap) if "segment_id" not in frame.columns else frame
    df = df.unique(subset=["application_number"])
    if classified_only:
        df = df.filter(pl.col("segment_id") != UNCLASSIFIED_ID)
    if df.height == 0:
        return pl.DataFrame(schema={
            "application_year": pl.Int64, "segment_id": pl.Utf8, "segment_name": pl.Utf8,
            "n": pl.UInt32, "share": pl.Float64, "year_total": pl.UInt32})

    order = {sid: i for i, sid in enumerate(smap.order())}
    return (
        df.group_by("application_year", "segment_id", "segment_name")
        .agg(pl.len().alias("n"))
        .with_columns(pl.col("n").sum().over("application_year").alias("year_total"))
        .with_columns((pl.col("n") / pl.col("year_total")).alias("share"))
        .with_columns(pl.col("segment_id").replace_strict(order, default=99)
                        .cast(pl.Int64).alias("_o"))
        .sort(["application_year", "_o"]).drop("_o")
    )


def coverage(frame: pl.DataFrame, smap: SegmentMap) -> pl.DataFrame:
    """出願年ごとの「分類が付いている率」と「表で拾えている率」。

    **この表は必ずグラフの注記に出す。** 割り当て率を隠した構成比は、
    「その他が多いだけ」を「事業が分散した」と読ませてしまう。

    列: application_year / n（出願数） / classified / mapped /
        classified_share / mapped_share（分類済みのうち表で拾えた率）
    """
    df = assign(frame, smap).unique(subset=["application_number"])
    if df.height == 0:
        return pl.DataFrame(schema={
            "application_year": pl.Int64, "n": pl.UInt32, "classified": pl.UInt32,
            "mapped": pl.UInt32, "classified_share": pl.Float64, "mapped_share": pl.Float64})
    return (
        df.group_by("application_year")
        .agg(pl.len().alias("n"),
             (pl.col("segment_id") != UNCLASSIFIED_ID).sum().alias("classified"),
             (~pl.col("segment_id").is_in([UNCLASSIFIED_ID, OTHER_ID])).sum().alias("mapped"))
        .with_columns(
            (pl.col("classified") / pl.col("n")).alias("classified_share"),
            pl.when(pl.col("classified") > 0)
              .then(pl.col("mapped") / pl.col("classified"))
              .otherwise(None).alias("mapped_share"))
        .sort("application_year")
    )


def unmapped_subclasses(frame: pl.DataFrame, smap: SegmentMap,
                        top: int = 40) -> pl.DataFrame:
    """表に載っていないサブクラスを件数順に返す（**対応表を育てるための道具**）。

    「その他」が太いときに、次にどのサブクラスを表へ足せば効くかを出す。
    列: subclass / n（そのサブクラスが筆頭票になった出願数） / example_title
    """
    known = set(smap.lookup)
    df = assign(frame, smap).unique(subset=["application_number"])
    other = df.filter(pl.col("segment_id") == OTHER_ID)
    if other.height == 0:
        return pl.DataFrame(schema={"subclass": pl.Utf8, "n": pl.UInt32,
                                    "example_title": pl.Utf8})
    return (
        other.select("application_number", "ipc_codes", "invention_title")
        # 分類なしの出願は先に落とす。空リストの explode は Polars 2.0 で挙動が
        # 変わる（null行になる→行が消える）ので、どちらの版でも同じ結果になるよう
        # 空を排除したうえで `empty_as_null` を明示する。
        .filter(pl.col("ipc_codes").list.len() > 0)
        .explode("ipc_codes", empty_as_null=False)
        .with_columns(
            pl.col("ipc_codes").map_elements(subclass_of, return_dtype=pl.Utf8).alias("sc"))
        .drop_nulls("sc")
        .filter(~pl.col("sc").is_in(list(known)))
        .group_by("sc")
        .agg(pl.col("application_number").n_unique().alias("n"),
             pl.col("invention_title").drop_nulls().first().alias("example_title"))
        .rename({"sc": "subclass"})
        .sort("n", descending=True)
        .head(top)
    )
