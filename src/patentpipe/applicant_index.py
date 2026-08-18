"""出願人名インデックス（検索式を即答するための索引）。

## なぜ索引を別に持つか
検索式を打つたびにマスター（`applicants` 181MB / `classifications` 2.2GB）を
読み直していては、**式を直しながら詰めていく**という使い方ができない。
「どの名前に当たるか」だけなら1枚の小さな表で答えられるので、先にそれを作る。

    索引（94.8万行・メモリ常駐）
      → 検索式の評価＝当たった**出願人名の集合**（即時）
      → 確認できてから初めてマスターを読んで横持ちフレームを作る（数十秒）

## 索引の粒度
**1行 = 1つの出願人名（原文）**。`views._target_application_numbers()` が
`applicant_name` で join するので、粒度を合わせてある。

## 別名（`keys`）
判定に使う正規化キーは名前1つにつき複数ある。原文の正規化名に加えて、
申請人登録マスタ（`applicant_master`）から**同じ識別番号の名称・英語名称・カナ**を
引いて足す。これで `nitto denko` のような英語表記でも当たる。

## 実測（2026-08-17）
異なり出願人名 947,845 / 異なり正規化名 898,884 / 集約 5.2秒・正規化 7.8秒。
1回作ってParquetに置けば、以降の起動は読むだけ。
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass
from pathlib import Path

import polars as pl

from . import query as q
from . import schema as sch
from .config import Settings
from .normalize import normalize_name

INDEX_NAME = "applicant_index.parquet"
KEYS_NAME = "applicant_index_keys.parquet"

# 接頭辞での提案は、これより多く当たったら「広すぎる」として捨てる。
# 『トヨタ』は161名で有効だが、『日本』は数千名になり提案の体をなさない。
_STEM_MAX_HITS = 300
# 接頭辞を作るときに落とす持株会社語（パナソニックホールディングス → パナソニック）
_GROUP_WORDS = ["ホールディングス", "ホールディング", "グループ", "holdings", "group"]


def _stems(name_norm: str) -> list[str]:
    """正規化名 → グループを探すための接頭辞。長い方から試す。

    2段構えにする理由: `トヨタ自動車` のままでは `トヨタ紡織`・`トヨタ車体` に
    届かない。かといって漢字を削ると `富士` → 富士通・富士電機 と別会社を
    大量に巻き込む。**先頭がカタカナ/英字で連続している部分**だけを
    短い方の接頭辞として認める（`トヨタ自動車`→`トヨタ`、`富士フイルム`は分割しない）。
    """
    s = name_norm or ""
    for w in _GROUP_WORDS:
        if s.endswith(w) and len(s) > len(w) + 1:
            s = s[: -len(w)]
            break
    out = [s]
    m = re.match(r"[ァ-ヴー]{3,}|[a-z0-9]{3,}", s)
    if m and m.group(0) != s:
        out.append(m.group(0))
    return [x for x in out if len(x) >= 2]


def index_dir(settings: Settings) -> Path:
    return settings.ssd_work / "index"


def _master_mtime(settings: Settings, table: str) -> float:
    d = sch.table_dir(settings.ssd_work, table)
    if not d.exists():
        return 0.0
    return max((f.stat().st_mtime for f in d.rglob("*.parquet")), default=0.0)


# ---------------------------------------------------------------------------
# 構築
# ---------------------------------------------------------------------------

def _aggregate_names(settings: Settings) -> pl.DataFrame:
    d = sch.table_dir(settings.ssd_work, "applicants")
    if not d.exists() or not any(d.rglob("*.parquet")):
        raise FileNotFoundError(f"マスターが未構築: {d}")
    return (
        pl.scan_parquet(d / "**/*.parquet")
        .select("applicant_name", "applicant_id", "application_number", "application_year")
        .drop_nulls("applicant_name")
        .group_by("applicant_name")
        .agg(
            pl.col("application_number").n_unique().alias("n_apps"),
            # 1つの名前に複数の識別番号が付くことがある。最頻値を代表にする
            pl.col("applicant_id").drop_nulls().mode().first().alias("applicant_id"),
            pl.col("application_year").min().alias("y0"),
            pl.col("application_year").max().alias("y1"),
        )
        .collect()
    )


def _applicant_master(settings: Settings) -> pl.DataFrame | None:
    d = sch.table_dir(settings.ssd_work, "applicant_master")
    if not d.exists() or not any(d.rglob("*.parquet")):
        return None
    cols = pl.scan_parquet(d / "**/*.parquet").collect_schema().names()
    want = [c for c in ("applicant_id", "applicant_name", "applicant_name_en",
                        "applicant_kana", "integrated_applicant_id", "corporate_number")
            if c in cols]
    return pl.scan_parquet(d / "**/*.parquet").select(want).unique("applicant_id").collect()


def build(settings: Settings, verbose: bool = True) -> tuple[pl.DataFrame, pl.DataFrame]:
    """索引を作る（`(名前表, キー表)`）。"""
    t0 = time.time()
    df = _aggregate_names(settings)
    if verbose:
        print(f"  出願人名 {df.height:,} 件を集約（{time.time() - t0:.1f}s）", flush=True)

    names = df.get_column("applicant_name").to_list()
    df = df.with_columns(
        pl.Series("name_norm", [normalize_name(n) for n in names], dtype=pl.Utf8)
    )

    master = _applicant_master(settings)
    if master is not None:
        ren = {"applicant_name": "master_name"}
        master = master.rename({k: v for k, v in ren.items() if k in master.columns})
        df = df.join(master, on="applicant_id", how="left")
    for c, dt in (("master_name", pl.Utf8), ("applicant_name_en", pl.Utf8),
                  ("applicant_kana", pl.Utf8), ("integrated_applicant_id", pl.Utf8),
                  ("corporate_number", pl.Utf8)):
        if c not in df.columns:
            df = df.with_columns(pl.lit(None, dtype=dt).alias(c))

    df = (
        df.sort("n_apps", descending=True)
        .with_row_index("i")
        .select("i", "applicant_name", "name_norm", "applicant_id",
                "integrated_applicant_id", "corporate_number",
                "master_name", "applicant_name_en", "applicant_kana",
                "n_apps", "y0", "y1")
    )

    # キー表: 1行 = (名前の行番号, 判定に使う正規化キー)
    parts = [df.select("i", pl.col("name_norm").alias("key"))]
    for c in ("master_name", "applicant_name_en", "applicant_kana"):
        alt = df.select("i", pl.col(c).alias("src")).drop_nulls("src")
        if alt.height:
            vals = alt.get_column("src").to_list()
            parts.append(
                alt.select("i", pl.Series("key", [normalize_name(v) for v in vals],
                                          dtype=pl.Utf8))
            )
    keys = (
        pl.concat(parts, how="vertical")
        .filter(pl.col("key").is_not_null() & (pl.col("key").str.len_chars() > 0))
        .unique(["i", "key"])
        .sort("i")
    )
    if verbose:
        print(f"  判定キー {keys.height:,} 件（{time.time() - t0:.1f}s）", flush=True)
    return df, keys


def load(settings: Settings, rebuild: bool = False, verbose: bool = True) -> "ApplicantIndex":
    """索引を読む。無い・古いときは作って置く。

    マスターより索引が古ければ作り直す。**週次差分を入れた後に
    古い索引を黙って使う**のが一番こわいので、時刻で機械的に判定する。
    """
    d = index_dir(settings)
    fi, fk = d / INDEX_NAME, d / KEYS_NAME
    fresh = (
        not rebuild and fi.exists() and fk.exists()
        and min(fi.stat().st_mtime, fk.stat().st_mtime)
        >= max(_master_mtime(settings, "applicants"),
               _master_mtime(settings, "applicant_master"))
    )
    if fresh:
        return ApplicantIndex(pl.read_parquet(fi), pl.read_parquet(fk))

    if verbose:
        print("出願人名インデックスを作っています…", flush=True)
    df, keys = build(settings, verbose=verbose)
    d.mkdir(parents=True, exist_ok=True)
    df.write_parquet(fi)
    keys.write_parquet(fk)
    return ApplicantIndex(df, keys)


# ---------------------------------------------------------------------------
# 評価
# ---------------------------------------------------------------------------

@dataclass
class ApplicantIndex:
    """出願人名の索引と、その上での検索式の評価。"""

    df: pl.DataFrame
    keys: pl.DataFrame

    @property
    def height(self) -> int:
        return self.df.height

    def _mask_from_rows(self, hits: pl.Series) -> pl.Series:
        """当たった行番号の集合 → 全行ぶんの真偽値。

        `implode()` は必須。素の Series を渡すと polars は「行ごとに突き合わせる」
        新しい解釈をとり、集合への所属判定にならない。
        """
        return self.df.get_column("i").is_in(hits.implode())

    def _term_mask(self, term: q.Term) -> pl.Series:
        col = pl.col("key")
        if term.pattern is not None:
            pred = col.str.contains(term.pattern)
        elif term.exact:
            pred = col == term.key
        else:
            pred = col.str.contains(term.key, literal=True)
        hits = self.keys.filter(pred).get_column("i").unique()
        return self._mask_from_rows(hits)

    def _id_mask(self, term: q.IdTerm) -> pl.Series:
        want = term.applicant_id.strip()
        # 識別番号は9桁ゼロ埋め。`5821` と打たれても引けるようにする
        cand = pl.Series("cand", sorted({want, want.zfill(9)}), dtype=pl.Utf8).implode()
        return (
            self.df.get_column("applicant_id").is_in(cand).fill_null(False)
            | self.df.get_column("integrated_applicant_id").is_in(cand).fill_null(False)
        )

    def mask(self, node: q.Node, cache: dict | None = None) -> pl.Series:
        """構文木を評価して、当たった名前の真偽値列を返す。"""
        cache = {} if cache is None else cache
        if isinstance(node, q.Term):
            k = ("t", node.key, node.exact, node.pattern)
            if k not in cache:
                cache[k] = self._term_mask(node)
            return cache[k]
        if isinstance(node, q.IdTerm):
            k = ("i", node.applicant_id)
            if k not in cache:
                cache[k] = self._id_mask(node)
            return cache[k]
        if isinstance(node, q.Not):
            return ~self.mask(node.child, cache)
        if isinstance(node, q.And):
            return self.mask(node.left, cache) & self.mask(node.right, cache)
        if isinstance(node, q.Or):
            return self.mask(node.left, cache) | self.mask(node.right, cache)
        raise TypeError(type(node))

    # ------------------------------------------------------------------
    # グループ会社の提案
    # ------------------------------------------------------------------
    def group_candidates(self, names: list[str], limit: int = 15) -> pl.DataFrame:
        """いま当たっている名前から、**同じグループらしい別の名前**を挙げる。

        実測（2026-08-17）で使えると分かった手がかりだけを使う:

        | 手がかり | 埋まり具合 | 効き方 |
        |---|---|---|
        | `applicant_id` が同じ | 59.2% | 旧社名・改称を確実に拾う（8,530番号が2名以上） |
        | `integrated_applicant_id` | 0.6% | 少ないが合併を正確に指す（日新製鋼→日鉄日新製鋼） |
        | 社名の接頭辞 | 常に使える | 子会社を拾う（パナソニックIPマネジメント 59,175件など） |
        | `corporate_number` | **0%** | 法人番号は未突合。**使えない** |

        判断はしない。**候補と根拠を出すだけ**で、採否は人が決める
        （富士フイルムビジネスイノベーションを同じ会社と見るかは分析の目的次第）。
        """
        if not names:
            return self.df.head(0).with_columns(pl.lit("", dtype=pl.Utf8).alias("reason"))

        seed = self.df.filter(pl.col("applicant_name").is_in(pl.Series(names).implode()))
        if seed.height == 0:
            return self.df.head(0).with_columns(pl.lit("", dtype=pl.Utf8).alias("reason"))

        got: dict[int, str] = {}

        def take(rows: pl.DataFrame, reason: str) -> None:
            for i in rows.get_column("i").to_list():
                got.setdefault(int(i), reason)

        ids = pl.Series(
            sorted({v for v in seed.get_column("applicant_id").to_list() if v})
        ).implode()
        take(self.df.filter(pl.col("applicant_id").is_in(ids)), "同じ識別番号")

        integ = pl.Series(sorted({
            *(v for v in seed.get_column("integrated_applicant_id").to_list() if v),
            *(v for v in seed.get_column("applicant_id").to_list() if v),
        })).implode()
        take(self.df.filter(
            pl.col("integrated_applicant_id").is_in(integ)
            | pl.col("applicant_id").is_in(integ)
        ), "統合先が同じ")

        top = seed.sort("n_apps", descending=True).get_column("name_norm")[0] or ""
        for stem in _stems(top):
            hit = self.df.filter(pl.col("name_norm").str.starts_with(stem))
            if hit.height > _STEM_MAX_HITS:
                continue          # 「日本」のような広すぎる接頭辞は候補にしない
            take(hit, f"社名が『{stem}』で始まる")

        if not got:
            return self.df.head(0).with_columns(pl.lit("", dtype=pl.Utf8).alias("reason"))

        picked = pl.DataFrame(
            {"i": list(got), "reason": list(got.values())},
            schema={"i": self.df.schema["i"], "reason": pl.Utf8},
        )
        return (
            self.df.join(picked, on="i", how="inner")
            .filter(~pl.col("applicant_name").is_in(pl.Series(names).implode()))
            .sort("n_apps", descending=True)
            .head(limit)
        )

    def search(self, expr: str, limit: int | None = None) -> pl.DataFrame:
        """検索式に当たった出願人名を、出願件数の多い順に返す。"""
        node = q.parse(expr)
        hit = self.df.filter(self.mask(node))
        return hit if limit is None else hit.head(limit)

    def names(self, expr: str) -> list[str]:
        """検索式に当たった出願人名（原文）の一覧。フレーム構築の入力になる。"""
        return self.search(expr).get_column("applicant_name").to_list()
