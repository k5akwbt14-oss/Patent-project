"""指標: 技術ライフサイクル（分野が今どの段階にあるか）。

## 何が分かるか
「その技術はまだ伸びる場か、もう成熟して椅子取りが終わった場か」。
特許分析の定番で、**出願件数**（活動量）と**参入企業数**（プレイヤーの数）の
2つを年ごとに並べて判断する。

  参入も件数も増える     → 成長期（新規参入が続く。今から入る余地がある）
  件数は増え参入は頭打ち → 成熟期（顔ぶれが固定。差別化の勝負に移った）
  両方減る               → 衰退期（撤退が始まっている）
  両方少ないが増え始め   → 導入期

件数だけを見ると「成長」と「成熟」が区別できない。**参入企業数を必ず併記する**のが肝。

## データの範囲（重要）
参入企業数は「対象5社」ではなく **全出願人** で数える必要がある（業界の話だから）。
そのため企業タグ付きフレームではなく、**正準Parquet（全件）** を直接読む。

## 直近年の扱い
出願は公開まで原則18ヶ月伏せられるので、**直近2年ほどの件数は必ず過少に出る**。
その年に `incomplete=True` を立て、グラフでは点を白抜きにして「まだ確定していない」
ことを示す（打ち切りを黙って混ぜると「最近は衰退」と誤読される）。

出力CSV: tech_lifecycle
  segment_id, segment_name, year, applications, applicants,
  applications_ma3, applicants_ma3, stage, incomplete
"""
from __future__ import annotations

from datetime import date

import polars as pl

from .registry import AnalysisContext, register

_SCHEMA = {
    "segment_id": pl.Utf8,
    "segment_name": pl.Utf8,
    "year": pl.Int64,
    "applications": pl.Int64,
    "applicants": pl.Int64,
    "applications_ma3": pl.Float64,
    "applicants_ma3": pl.Float64,
    "stage": pl.Utf8,
    "incomplete": pl.Boolean,
}

# 公開までの伏せ期間（月）。この期間ぶんの直近出願年は件数が出揃わない。
_PUBLICATION_LAG_MONTHS = 18
# 段階判定の変化率しきい値（3年移動平均の直近3年の変化率）
_FLAT = 0.05


def _moving_average(values: list[float], window: int = 3) -> list[float | None]:
    out: list[float | None] = []
    for i in range(len(values)):
        if i + 1 < window:
            out.append(None)
            continue
        out.append(sum(values[i - window + 1: i + 1]) / window)
    return out


def _slope(series: list[float | None], span: int = 3) -> float | None:
    """直近 span 年の相対変化率（(今 - span年前) / span年前）。"""
    vals = [v for v in series if v is not None]
    if len(vals) < span + 1:
        return None
    past, now = vals[-span - 1], vals[-1]
    if not past:
        return None
    return (now - past) / past


def _stage(app_slope: float | None, applicant_slope: float | None) -> str | None:
    """件数と参入者数の増減から段階を決める（判定規則はここだけを読めば分かる）。"""
    if app_slope is None or applicant_slope is None:
        return None
    a_up = app_slope > _FLAT
    a_down = app_slope < -_FLAT
    p_up = applicant_slope > _FLAT
    p_down = applicant_slope < -_FLAT
    if a_up and p_up:
        return "成長期"
    if a_up and not p_up:
        return "成熟期"        # 件数は伸びるが顔ぶれは増えない
    if a_down and p_down:
        return "衰退期"
    if a_down and not p_down:
        return "再編期"        # 件数が減るのに参入は残る＝淘汰の途中
    if p_up:
        return "導入期"
    return "停滞期"


def _as_of_year(settings) -> int:
    """データが出揃っていると見なせる最終出願年。

    `end_year` は None（期間制限なし）を取り得るので、その場合は公開ラグだけで決める。
    """
    today = date.today()
    lag_years = _PUBLICATION_LAG_MONTHS // 12
    lag_bound = today.year - lag_years - 1
    if settings.end_year is None:
        return lag_bound
    return min(int(settings.end_year), lag_bound)


@register("tech_lifecycle")
def tech_lifecycle(ctx: AnalysisContext) -> dict[str, pl.DataFrame]:
    from ..config import load_fields
    from ..extract import load_canonical_lazy

    settings = ctx.settings
    try:
        lz = load_canonical_lazy(settings)
    except FileNotFoundError:
        return {"tech_lifecycle": pl.DataFrame(schema=_SCHEMA)}

    fields = load_fields()
    # 分野を絞って実行しているときは、その分野だけを対象にする（--field 追従）
    if ctx.field_id and ctx.field_id != "all":
        fields = [f for f in fields if f.field_id == ctx.field_id]

    # 参入企業数は「全出願人」。出願人名で数えるので、正準Parquetを直接読む。
    base = (
        lz.select(["application_number", "application_year", "applicant_names", "ipc_primary"
                   if "ipc_primary" in lz.collect_schema().names() else "ipc_codes"])
        .collect()
    )
    if "ipc_primary" not in base.columns:
        base = base.with_columns(pl.col("ipc_codes").list.first().alias("ipc_primary"))
    base = base.filter(pl.col("application_year").is_not_null())
    if base.height == 0:
        return {"tech_lifecycle": pl.DataFrame(schema=_SCHEMA)}

    cutoff = _as_of_year(settings)
    parts: list[pl.DataFrame] = []
    targets = [(f.field_id, f.name, f.codes) for f in fields]
    targets.append(("all", "全分野", []))   # 業界全体の1本も出す

    for field_id, field_name, codes in targets:
        sub = base
        if codes:
            expr = None
            for c in codes:
                cond = pl.col("ipc_primary").fill_null("").str.starts_with(c)
                expr = cond if expr is None else (expr | cond)
            sub = base.filter(expr) if expr is not None else base.head(0)
        if sub.height == 0:
            continue

        agg = (
            sub.explode("applicant_names", empty_as_null=True)
            .filter(pl.col("applicant_names").is_not_null())
            .group_by("application_year")
            .agg(
                pl.col("application_number").n_unique().alias("applications"),
                pl.col("applicant_names").n_unique().alias("applicants"),
            )
            .sort("application_year")
            .rename({"application_year": "year"})
        )
        if agg.height == 0:
            continue

        apps = [float(v) for v in agg.get_column("applications").to_list()]
        pers = [float(v) for v in agg.get_column("applicants").to_list()]
        ma_a = _moving_average(apps)
        ma_p = _moving_average(pers)
        stage = _stage(_slope(ma_a), _slope(ma_p))

        agg = agg.with_columns(
            pl.lit(field_id).alias("segment_id"),
            pl.lit(field_name).alias("segment_name"),
            pl.Series("applications_ma3", ma_a, dtype=pl.Float64),
            pl.Series("applicants_ma3", ma_p, dtype=pl.Float64),
            # stage は「その分野の現在の段階」なので全行に同じ値を入れる（記事から引きやすい）
            pl.lit(stage).alias("stage"),
            (pl.col("year") > cutoff).alias("incomplete"),
        ).select(list(_SCHEMA.keys()))
        parts.append(agg)

    if not parts:
        return {"tech_lifecycle": pl.DataFrame(schema=_SCHEMA)}
    out = pl.concat(parts, how="vertical_relaxed").sort(["segment_id", "year"])
    return {"tech_lifecycle": out}
