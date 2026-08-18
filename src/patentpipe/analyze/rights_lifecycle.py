"""指標: 権利のライフサイクル（出願がどこまで進んだか）。

## 何が分かるか
出願した案件が「公開まで」「登録まで」どのくらいの時間で、どの割合まで到達するか。
企業ごとに並べると、**速いが通らない社／遅いが通す社**の違いが1枚で見える。

## 打ち切り（right-censoring）の扱い
「経過12ヶ月」の到達率を出すとき、**出願から12ヶ月も経っていない案件を分母に入れると
必ず低く出る**。そこで各時点 m ヶ月について、分母は「基準日までに m ヶ月以上経過した
出願」に限る（観測できていないものを『起きなかった』と数えない）。
grant_lead_time と同じ考え方で、基準日 as_of は settings の grant_lead_time.as_of を使う。

## 今のデータで描ける範囲
出願 → 公開 → 登録 まで。**存続期間満了・年金不納による消滅は経過情報（年金記録）が
必要で、現在のデータには無い**（docs/DATA_WISHLIST.md に記載）。入手後にこの指標へ
`lapsed_rate` を足せば、そのまま生存曲線の右半分が伸びる。

出力CSV: rights_lifecycle
  company_id, company_name, months, at_risk, published_rate, granted_rate
"""
from __future__ import annotations

from datetime import date

import polars as pl

from .registry import AnalysisContext, register

_SCHEMA = {
    "company_id": pl.Utf8,
    "company_name": pl.Utf8,
    "months": pl.Int64,
    "at_risk": pl.Int64,          # その経過月数まで観測できている出願数（＝分母）
    "published_rate": pl.Float64,
    "granted_rate": pl.Float64,
}

_STEP = 6        # 何ヶ月刻みで見るか
_MAX_MONTHS = 120
_MIN_AT_RISK = 10   # 分母がこれ未満の点は出さない（数件で率を語らない）


def _as_of(ctx: AnalysisContext, frame: pl.DataFrame) -> date:
    """基準日。settings に明示があればそれ、無ければ観測された最大日付と今日の小さい方。"""
    cfg = getattr(ctx.settings, "grant_lead_time", {}) or {}
    raw = str(cfg.get("as_of") or "").strip()
    if raw:
        try:
            return date.fromisoformat(raw)
        except ValueError:
            pass
    observed = []
    for col in ("application_date", "publication_date", "registration_date"):
        if col in frame.columns:
            v = frame.get_column(col).drop_nulls().max()
            if v:
                observed.append(str(v)[:10])
    today = date.today()
    if not observed:
        return today
    try:
        return min(today, date.fromisoformat(max(observed)))
    except ValueError:
        return today


def _months_between(a: pl.Expr, b: pl.Expr) -> pl.Expr:
    """b - a を月数（概算・平均30.44日）で返す。日付は ISO 文字列。"""
    return (b.str.to_date(strict=False) - a.str.to_date(strict=False)).dt.total_days() / 30.44


@register("rights_lifecycle")
def rights_lifecycle(ctx: AnalysisContext) -> dict[str, pl.DataFrame]:
    frame = ctx.company_frame
    needed = {"application_date", "publication_date", "registration_date"}
    if frame.height == 0 or not needed <= set(frame.columns):
        return {"rights_lifecycle": pl.DataFrame(schema=_SCHEMA)}

    as_of = _as_of(ctx, frame)
    df = (
        frame.select(["company_id", "company_name", "application_number",
                      "application_date", "publication_date", "registration_date"])
        .unique()
        .filter(pl.col("application_date").is_not_null())
        .with_columns(
            _months_between(pl.col("application_date"), pl.lit(as_of.isoformat())).alias("observable"),
            _months_between(pl.col("application_date"), pl.col("publication_date")).alias("to_pub"),
            _months_between(pl.col("application_date"), pl.col("registration_date")).alias("to_reg"),
        )
    )
    # 基準日より後の日付は「まだ観測されていない」ものとして無効化する
    df = df.with_columns(
        pl.when(pl.col("to_pub") <= pl.col("observable")).then(pl.col("to_pub")).otherwise(None).alias("to_pub"),
        pl.when(pl.col("to_reg") <= pl.col("observable")).then(pl.col("to_reg")).otherwise(None).alias("to_reg"),
    )
    if df.height == 0:
        return {"rights_lifecycle": pl.DataFrame(schema=_SCHEMA)}

    rows: list[dict] = []
    for (cid,), g in df.group_by(["company_id"], maintain_order=True):
        cname = g.get_column("company_name")[0]
        for m in range(0, _MAX_MONTHS + 1, _STEP):
            # 分母: m ヶ月ぶん観測できている出願だけ（打ち切りを混ぜない）
            at_risk = g.filter(pl.col("observable") >= m)
            n = at_risk.height
            if n < _MIN_AT_RISK:
                continue
            pub = at_risk.filter(pl.col("to_pub") <= m).height
            reg = at_risk.filter(pl.col("to_reg") <= m).height
            rows.append({
                "company_id": cid,
                "company_name": cname,
                "months": m,
                "at_risk": n,
                "published_rate": pub / n,
                "granted_rate": reg / n,
            })

    if not rows:
        return {"rights_lifecycle": pl.DataFrame(schema=_SCHEMA)}
    out = pl.DataFrame(rows, schema=_SCHEMA).sort(["company_id", "months"])
    return {"rights_lifecycle": out}
