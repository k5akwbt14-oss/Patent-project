"""指標: 課題×解決手段マップ（特許マップの定番。参考: 特許流通支援チャート 図88）。

## 何が分かるか
「その業界で、どの課題に対して、どの手段で攻めているか」の分布。
さらに company_id 別に出すことで、**同じ課題に対して自社と競合が別の手段を
選んでいる**（＝回避設計・空白領域）が見える。記事の核になる図。

## データの出どころ
Fターム（例 `5H050AA12`）＝ <テーマ5桁><観点2字><数字2桁>。
観点(AA/BB…)の意味はテーマごとにPMGSで定義されるので、
「どの観点が課題で、どの観点が解決手段か」は `config/problem_solution.yaml` で人が指定する。

## 数え方
1出願に課題2つ・解決手段2つが付いていれば **2×2=4セルに1件ずつ** 数える
（参考図と同じ「1出願につき複数項目」方式）。したがってセル合計は出願件数より多くなる。
出願件数と混同しないよう、CSVには `patents`（そのセルに該当する出願の実数）も併記する。

出力CSV: problem_solution
  theme_code, theme_name, company_id, company_name,
  problem_code, problem_label, solution_code, solution_label,
  count(=セルの延べ数), patents(=実出願数), share(テーマ内での構成比)
  ※ company_id="all" の行が全社計。企業別の行と同居する（1CSVで両方引ける）。
"""
from __future__ import annotations

import polars as pl

from .registry import AnalysisContext, register

_SCHEMA = {
    "theme_code": pl.Utf8,
    "theme_name": pl.Utf8,
    "company_id": pl.Utf8,
    "company_name": pl.Utf8,
    "problem_code": pl.Utf8,
    "problem_label": pl.Utf8,
    "solution_code": pl.Utf8,
    "solution_label": pl.Utf8,
    "count": pl.Int64,
    "patents": pl.Int64,
    "share": pl.Float64,
}

_ALL = "all"


def _viewpoint(code: str) -> str:
    """Fターム `5H050AA12` → 観点 `AA`。"""
    return code[5:7] if len(code) >= 7 else ""


def _theme_of(code: str) -> str:
    return code[:5] if len(code) >= 5 else ""


def _term_of(code: str) -> str:
    """観点+数字（`AA12`）。ラベル表の引き当てキー。"""
    return code[5:] if len(code) > 5 else ""


def _theme_spec(cfg: dict, theme: str) -> dict | None:
    themes = cfg.get("themes") or {}
    spec = themes.get(theme)
    if spec:
        return spec
    if str(cfg.get("unknown_theme", "fallback")).lower() == "skip":
        return None
    return cfg.get("fallback_theme") or None


@register("problem_solution")
def problem_solution(ctx: AnalysisContext) -> dict[str, pl.DataFrame]:
    from ..config import load_problem_solution

    cfg = load_problem_solution()
    frame = ctx.company_frame
    if not cfg or "fterm_codes" not in frame.columns or frame.height == 0:
        return {"problem_solution": pl.DataFrame(schema=_SCHEMA)}

    # 1行=(出願 × 会社 × Fターム1個) へ展開してから、課題行と解決手段行に分ける。
    exploded = (
        frame.select(["company_id", "company_name", "application_number", "fterm_codes"])
        .filter(pl.col("fterm_codes").is_not_null() & (pl.col("fterm_codes").list.len() > 0))
        # empty_as_null は Polars 2.0 で既定が変わる。空要素を落とす現挙動を明示固定する。
        .explode("fterm_codes", empty_as_null=True)
        .rename({"fterm_codes": "fterm"})
        .filter(pl.col("fterm").is_not_null() & (pl.col("fterm").str.len_chars() >= 7))
        .with_columns(
            pl.col("fterm").str.slice(0, 5).alias("theme_code"),
            pl.col("fterm").str.slice(5, 2).alias("viewpoint"),
            pl.col("fterm").str.slice(5).alias("term"),
        )
    )
    if exploded.height == 0:
        return {"problem_solution": pl.DataFrame(schema=_SCHEMA)}

    parts: list[pl.DataFrame] = []
    for theme in sorted(exploded.get_column("theme_code").unique().to_list()):
        spec = _theme_spec(cfg, theme)
        if not spec:
            continue
        p_vps = list(spec.get("problem_viewpoints") or [])
        s_vps = list(spec.get("solution_viewpoints") or [])
        if not p_vps or not s_vps:
            continue
        labels = dict(spec.get("labels") or {})
        tdf = exploded.filter(pl.col("theme_code") == theme)

        # 重複排除は交差の**前**に行う。同じ(出願,項目)が2行あると総当たりで
        # 2×2=4件に化け、セルの件数が水増しされる（企業帰属フレームは
        # 表記ゆれ違いの同一出願人で同じ行が複数出ることがある）。
        probs = tdf.filter(pl.col("viewpoint").is_in(p_vps)).select(
            ["company_id", "company_name", "application_number",
             pl.col("term").alias("problem_code")]
        ).unique()
        sols = tdf.filter(pl.col("viewpoint").is_in(s_vps)).select(
            ["application_number", pl.col("term").alias("solution_code")]
        ).unique()
        if probs.height == 0 or sols.height == 0:
            continue

        # 出願単位で課題×解決手段の総当たり（1出願に複数項目 → 複数セルに計上）
        cross = probs.join(sols, on="application_number", how="inner")
        if cross.height == 0:
            continue

        per_company = (
            cross.group_by(["company_id", "company_name", "problem_code", "solution_code"])
            .agg(
                pl.len().alias("count"),
                pl.col("application_number").n_unique().alias("patents"),
            )
        )
        # 全社計（company_id="all"）。企業別と同じ表に同居させ、1CSVで両方引けるようにする。
        pooled = (
            cross.group_by(["problem_code", "solution_code"])
            .agg(
                pl.len().alias("count"),
                pl.col("application_number").n_unique().alias("patents"),
            )
            .with_columns(
                pl.lit(_ALL).alias("company_id"),
                pl.lit("全社計").alias("company_name"),
            )
        )
        merged = pl.concat(
            [per_company.select(pooled.columns), pooled], how="vertical_relaxed"
        )
        totals = merged.group_by("company_id").agg(pl.col("count").sum().alias("_t"))
        merged = (
            merged.join(totals, on="company_id", how="left")
            .with_columns(
                pl.lit(theme).alias("theme_code"),
                pl.lit(str(spec.get("name") or theme)).alias("theme_name"),
                (pl.col("count") / pl.col("_t")).alias("share"),
                pl.col("problem_code")
                .replace_strict(labels, default=None)
                .fill_null(pl.col("problem_code"))
                .alias("problem_label"),
                pl.col("solution_code")
                .replace_strict(labels, default=None)
                .fill_null(pl.col("solution_code"))
                .alias("solution_label"),
            )
            .drop("_t")
            .select(list(_SCHEMA.keys()))
        )
        parts.append(merged)

    if not parts:
        return {"problem_solution": pl.DataFrame(schema=_SCHEMA)}

    out = pl.concat(parts, how="vertical_relaxed").sort(
        ["theme_code", "company_id", "count"], descending=[False, False, True]
    )
    return {"problem_solution": out}
