"""記事の設定と、全図が共有する材料（フレーム・セグメント・全国総数）。

## 出願人の範囲は2つ持つ（記事仕様「単体／グループ含むをトグル」）
`scope="group"`（既定）と `scope="solo"` を検索式で定義し、**両方とも図に注記する**。
どちらで描いた図かが分からないと、他社比較でも自社の年次比較でも意味が変わる。

## 期間は記事設定で固定する
図ごとに勝手な期間を使うと、並べたときに比較できない。ここで決めた `years` を
全図が使う。データが無い年は「0件」ではなく**描かない**（`coverage` を見て判断する）。
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path

import polars as pl

from ..config import Settings, repo_root
from . import segments as seg


@dataclass(frozen=True)
class ArticleConfig:
    """1記事ぶんの設定。"""

    slug: str                      # 出力ディレクトリ名 = 記事のID
    company: str                   # 主役企業の表示名
    group_query: list[str]         # グループ会社を含む検索式（既定）
    solo_query: list[str]          # 単体のみの検索式
    segment_map: str               # config/segments/<name>.yaml
    ir_csv: str | None = None      # data/ir/<name>.csv（G2 が使う）
    # 図に描く年の範囲。None なら実データの範囲。
    year_min: int | None = None
    year_max: int | None = None
    # 直近この年数は「未確定」として網掛けする（公開まで最長18ヶ月のラグ）
    incomplete_years: int = 2

    def out_dir(self) -> Path:
        return repo_root() / "output" / "article" / self.slug


@dataclass
class ArticleContext:
    """全図が読む材料。図の関数はここだけを見る。"""

    config: ArticleConfig
    settings: Settings
    scope: str                     # "group" | "solo"
    frame: pl.DataFrame            # segment_id / segment_name を付与済み
    smap: seg.SegmentMap
    years: list[int]               # 図に描く年（連続。欠年も含む）
    coverage: pl.DataFrame         # 年 × 分類率・割当率
    latest_complete_year: int      # ここまでが確定。これより後は網掛け
    national: pl.DataFrame | None = None   # 全国出願総数（G5）。無ければ None
    ir: pl.DataFrame | None = None         # IRセグメント業績（G2）。無ければ None
    notes: list[str] = field(default_factory=list)

    # ---- 全図が使う小道具 ------------------------------------------------
    @property
    def scope_label(self) -> str:
        return "グループ会社を含む" if self.scope == "group" else f"{self.config.company}単体"

    @property
    def incomplete_from(self) -> int:
        return self.latest_complete_year + 1

    def fig_dir(self) -> Path:
        d = self.config.out_dir() / "figures"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def csv_dir(self) -> Path:
        d = self.config.out_dir() / "csv"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def population_note(self, n: int, extra: str = "") -> str:
        """母集団の定義と n。**全図のフッターに必ず入れる**（記事仕様）。

        区切りは `" ・ "` にする。`style.footer()` の折り返し（`_fit_lines`）が
        この文字列でしか折れないため、`／` で繋ぐと1行に収まらず**末尾が
        「…」で黙って消える**（実際に消えた）。
        """
        parts = [f"母集団: {self.config.company}（{self.scope_label}）出願日ベース",
                 f"n={n:,}件"]
        if extra:
            parts.append(extra)
        return " ・ ".join(parts)


# ---------------------------------------------------------------------------
# 組み立て
# ---------------------------------------------------------------------------

def _frame_cache(cfg: ArticleConfig, scope: str) -> Path:
    d = cfg.out_dir()
    d.mkdir(parents=True, exist_ok=True)
    return d / f"_frame_{scope}.parquet"


def build_frame(cfg: ArticleConfig, settings: Settings, scope: str,
                rebuild: bool = False) -> pl.DataFrame:
    """検索式 → 横持ちフレーム。**60〜90秒かかるのでParquetに残す**。

    アプリ（`webapp`）と同じ `views.build_company_frame_for_names()` を通す。
    記事だけ別経路にすると、画面で見た数字と記事の数字がズレる。
    """
    cache = _frame_cache(cfg, scope)
    if cache.exists() and not rebuild:
        return pl.read_parquet(cache)

    from .. import views, webapp

    lines = cfg.group_query if scope == "group" else cfg.solo_query
    webapp._STATE.update(webapp._load())
    series = [s for s in webapp.resolve(lines, suggest=False) if s.names]
    if not series:
        raise ValueError(f"検索式が1件も当たらない: {lines}")
    pairs = [(n, s.sid) for s in series for n in s.names]
    t0 = time.time()
    df = views.build_company_frame_for_names(
        settings, pairs, {s.sid: s.label for s in series})
    print(f"[article] フレーム構築 {df.height:,}行 {time.time() - t0:.0f}秒 → {cache}")
    df.write_parquet(cache)
    return df


def build_context(cfg: ArticleConfig, settings: Settings, scope: str = "group",
                  rebuild: bool = False, with_national: bool = True) -> ArticleContext:
    frame = build_frame(cfg, settings, scope, rebuild=rebuild)
    smap = seg.load_segment_map(cfg.segment_map)
    frame = seg.assign(frame, smap)
    cov = seg.coverage(frame, smap)

    ys = frame.get_column("application_year").drop_nulls()
    y0 = cfg.year_min if cfg.year_min is not None else int(ys.min())
    y1 = cfg.year_max if cfg.year_max is not None else int(ys.max())
    years = list(range(y0, y1 + 1))
    latest_complete = y1 - cfg.incomplete_years

    notes: list[str] = []
    # 実データの下端が設定より遅いなら、それは「その年より前は1件も無い」ということ。
    # 記事の期間指定を黙って引き伸ばさない（ゼロの帯が伸びて「昔は出していなかった」に読める）。
    real_y0 = int(ys.min())
    if cfg.year_min is not None and real_y0 > cfg.year_min:
        notes.append(f"{cfg.year_min}〜{real_y0 - 1}年は出願が0件（データに存在しない）。"
                     f"実質の開始年は{real_y0}年")

    national = None
    if with_national:
        from .national import load_national_totals
        try:
            national = load_national_totals(settings)
        except Exception as e:   # G5 だけが使う。無くても他の図は出す
            notes.append(f"全国出願総数を読めなかった（G5は描けない）: {e}")

    ir = None
    if cfg.ir_csv:
        from .ir import load_ir_segments
        try:
            ir = load_ir_segments(cfg.ir_csv)
        except Exception as e:
            notes.append(f"IRセグメント業績を読めなかった（G2は描けない）: {e}")

    return ArticleContext(
        config=cfg, settings=settings, scope=scope, frame=frame, smap=smap,
        years=years, coverage=cov, latest_complete_year=latest_complete,
        national=national, ir=ir, notes=notes,
    )


# ---------------------------------------------------------------------------
# 記事1本目の設定
# ---------------------------------------------------------------------------
# グループ会社は `applicant_index.group_candidates()` が0件を返した（実測）。
# 識別番号も社名接頭辞も共有していないため自動では出ない。手で並べるしかない。
# 件数（実測 2026-08-17）: ニトムズ222 / 日東シンコー357+福島8 / 日東ライフテック41
NITTO_GROUP_QUERY = [
    "[日東電工] 日東電工 または ニトムズ または 日東シンコー または 日東ライフテック",
]
NITTO_SOLO_QUERY = ["[日東電工] 日東電工"]

NITTO_DENKO = ArticleConfig(
    slug="nitto-denko",
    company="日東電工",
    group_query=NITTO_GROUP_QUERY,
    solo_query=NITTO_SOLO_QUERY,
    segment_map="nitto_denko",
    ir_csv="data/ir/nitto_denko_segments.csv",
    # 記事の指示は1964年からだが、実データは1987年に1件・1991年から本格化する。
    # 下端は実データに任せる（ゼロの帯を28年ぶん描かない）。
    year_min=None,
    year_max=None,
)
