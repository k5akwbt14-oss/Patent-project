"""指標: 権利化リードタイム（出願 → 登録）。

「出願から権利化までどれだけ速いか」＝その事業にどれだけ力を入れているかの代理指標。
早期審査請求・審査請求の前倒し・拒絶理由への即応は、いずれも金と人を張っている企業ほど
起きやすい。逆に「とりあえず出しただけ」の出願は審査請求まで寝かされ、リードタイムが伸びる。

既存の `lead_time`（出願→**公開**）とは別物。公開は出願から18ヶ月で自動的に来るので
企業の意思がほとんど乗らない。登録は企業の意思（審査請求のタイミング・補正の粘り）が乗る。

================================================================================
定義
================================================================================
1件の特許について::

    grant_months = (registration_date - application_date) / 30.44   # 平均月長

集計粒度は **(セグメント × 企業 × 出願年)**。出願年で束ねるのが要点で、登録年で束ねると
「昔出した案件が今年登録された」ものが混ざり、企業の“今の姿勢”を測れない。

**主指標は中央値**。平均だけだと (a) 分割出願や長期係属の外れ値、(b) 後述の打ち切りに
極端に弱い。中央値に加えて 平均 / p25 / p75 / 件数 も列に持ち、分布の広がりを見られる
ようにしてある。

================================================================================
打ち切り（right-censoring）の扱い ★この指標の一番の落とし穴★
================================================================================
近年の出願は「まだ登録されていない」だけで、将来登録されるものが多い。登録済みだけを
見て平均/中央値を取ると、**新しい出願年ほどリードタイムが短く見える**という強い下方
バイアスが出る（速く登録された案件しかまだ観測できていないため）。
「2023年出願のリードタイムは12ヶ月、2013年は38ヶ月。最近は速くなった」は、ほぼ確実に
このバイアスの見間違いである。

本指標では次の4つで対処している。

(a) **権利化率を必ず併記**  ``grant_rate = granted_count / application_count``
    分母は「その年に出願した全件」。登録済みだけを分母にしない。リードタイム中央値が
    短くても権利化率が低ければ「速い一部だけが見えている」状態であり、まだ読めない。

(b) **打ち切りフラグ ``censored``**
    データ基準日(as_of)からその出願年の年末までの観測可能期間 ``observable_months`` が、
    「ほぼ出揃う目安の月数」(``censor_horizon_months``)に満たない出願年に True を立てる。
    目安は全登録済みデータのリードタイム分位（既定 0.9＝9割が出揃う月数）から**データ自身で**
    決める。閾値を人が決め打ちしないので、実データに載せ替えても勝手に追従する。
    ``censored=True`` の年の中央値は「速い側だけを見た暫定値」であり、年次比較に使っては
    いけない（グラフ側でも網掛けにして表示している）。

(c) **「出願からNヶ月以内に登録された割合」**（既定 36 / 60ヶ月）
    ``granted_within_36m`` / ``granted_within_60m``。分母はその年の全出願件数。
    観測窓を N ヶ月に固定するので、**打ち切りがあっても出願年をまたいで公平に比較できる**
    唯一の列。観測可能期間が N ヶ月に満たない年は null（測れないものは出さない）。
    年次トレンドを語るなら中央値ではなくこの列を使うのが正しい。

(d) **as_of より後の登録日は「未観測」として扱う**
    バルクデータには収録基準日以降の日付が混じり得る（合成サンフルデータでも起きる）。
    ``registration_date > as_of`` の行は登録なし扱いにして、観測時点の整合を保つ。
    as_of は settings.yaml で明示可、既定は min(実行日, データ中の最大観測日)。

**言えること / 言えないこと**
 - 言える: 打ち切りでない年どうしの企業間・事業間比較。``granted_within_Nm`` による年次比較。
 - 言えない: censored=True の年の中央値を過去年と比べること。未登録＝拒絶/取下 との区別
   （書誌データからは判別不能。両者はまとめて「未登録」に入る。権利化率は
   「まだ係属中」も分子から外れるので、censored年では過小評価になる）。

================================================================================
事業（分野）軸
================================================================================
大企業は事業が多岐にわたるので、全社平均は意味を失う。そこで **1つのCSVから
「全分野」と「分野別」の両方が引ける**形にしてある::

    segment_id = "all"                 → 全分野（従来どおりの見え方）
    segment_id = <fields.yaml の field_id>  → その事業だけに絞った集計

分野の定義とメンバーシップ判定は既存実装をそのまま再利用する
（``config/fields.yaml`` ＋ ``analyze._field_membership_expr`` ＋ ``settings.field_match``）。
``--field <id>`` を付けた実行では入口で既にフレームが絞られているため、ここで出る
セグメントはその分野の**内訳**になる（外側の絞り込みは meta列 ``field`` に残る）。

================================================================================
出力CSV: output/grant_lead_time.csv
================================================================================
  segment_id, segment_name          事業(分野)軸。"all" = 全分野
  company_id, company_name
  cohort                            "year"=出願年ごと / "pooled"=打ち切りでない年を通算
  application_year                  cohort="pooled" では null
  year_from, year_to                その行が含む出願年の範囲
  application_count                 その年の出願件数（＝権利化率の分母）
  granted_count                     うち as_of 時点で登録済みの件数
  grant_rate                        granted_count / application_count
  grant_months_median               ★主指標。登録済みのみの中央値（月）
  grant_months_mean, _p25, _p75     分布の補助。min_granted 未満のセルは null
  granted_within_36m, _60m          その年の全出願のうちNヶ月以内に登録された割合
  observable_months                 as_of − 出願年末（何ヶ月ぶん観測できているか）
  censored                          True = 打ち切りの影響が大きく年次比較不可
  censor_horizon_months             (b)の閾値。データから決まる
  as_of_date                        データ基準日
"""
from __future__ import annotations

from datetime import date

import polars as pl

from .registry import AnalysisContext, register

# 日数 → 月数の換算（既存 lead_time と揃える）
_MONTH_DAYS = 30.44
# リードタイムの妥当範囲（月）。これを外れる値はデータ不整合とみなし未登録扱いにする。
# 特許は出願から20年で存続期間満了なので 240ヶ月を上限に置く。
_MAX_MONTHS = 240.0

_DEFAULTS = {
    "as_of": "",
    "censor_quantile": 0.9,
    "horizons_months": [36, 60],
    "min_granted": 5,
}


def _cfg(ctx: AnalysisContext) -> dict:
    raw = getattr(ctx.settings, "grant_lead_time", None) or {}
    cfg = dict(_DEFAULTS)
    cfg.update({k: v for k, v in raw.items() if v is not None})
    return cfg


def _horizons(cfg: dict) -> list[int]:
    hs = [int(h) for h in (cfg.get("horizons_months") or []) if int(h) > 0]
    return sorted(set(hs))


def out_schema(horizons: list[int]) -> dict[str, object]:
    """出力CSVの列と型（horizons が設定で変わるので関数で組み立てる）。"""
    sc: dict[str, object] = {
        "segment_id": pl.Utf8,
        "segment_name": pl.Utf8,
        "company_id": pl.Utf8,
        "company_name": pl.Utf8,
        "cohort": pl.Utf8,
        "application_year": pl.Int64,
        "year_from": pl.Int64,
        "year_to": pl.Int64,
        "application_count": pl.Int64,
        "granted_count": pl.Int64,
        "grant_rate": pl.Float64,
        "grant_months_median": pl.Float64,
        "grant_months_mean": pl.Float64,
        "grant_months_p25": pl.Float64,
        "grant_months_p75": pl.Float64,
    }
    for h in horizons:
        sc[f"granted_within_{h}m"] = pl.Float64
    sc.update(
        {
            "observable_months": pl.Float64,
            "censored": pl.Boolean,
            "censor_horizon_months": pl.Float64,
            "as_of_date": pl.Utf8,
        }
    )
    return sc


def _parse(col: str) -> pl.Expr:
    return pl.col(col).str.strptime(pl.Date, "%Y-%m-%d", strict=False)


def resolve_as_of(frame: pl.DataFrame, cfg: dict, today: date | None = None) -> date:
    """データ基準日を決める。

    設定に明示があればそれ。無ければ min(実行日, データ中の最大観測日)。
    - 「実行日」で抑えるのは、バルクに未来日付が混じっても観測時点が壊れないようにするため。
    - 「データ中の最大観測日」で抑えるのは、収録が数ヶ月遅れているデータで直近年を
      不当に「観測済み」と見なさないため。
    """
    explicit = str(cfg.get("as_of") or "").strip()
    if explicit:
        return date.fromisoformat(explicit)
    today = today or date.today()
    observed: list[date] = []
    for c in ("registration_date", "publication_date", "application_date"):
        if c in frame.columns and frame.height:
            m = frame.select(_parse(c).max()).item()
            if m is not None:
                observed.append(m)
    return min(today, max(observed)) if observed else today


def prepare(frame: pl.DataFrame, cfg: dict, today: date | None = None) -> tuple[pl.DataFrame, date, float]:
    """企業帰属フレーム → 1行=1(特許×社) の作業フレーム。

    戻り値: (作業フレーム, as_of, censor_horizon_months)
    作業列 ``_months``(登録済みのみ非null) と ``_granted``(bool) を足す。
    """
    as_of = resolve_as_of(frame, cfg, today=today)

    work = frame.with_columns(_parse("application_date").alias("_ad"), _parse("registration_date").alias("_rd"))
    # (d) as_of より後の登録日は未観測として落とす
    work = work.with_columns(
        pl.when(pl.col("_rd") <= pl.lit(as_of)).then(pl.col("_rd")).otherwise(None).alias("_rd")
    )
    work = work.filter(pl.col("_ad").is_not_null() & pl.col("application_year").is_not_null())
    months = (pl.col("_rd") - pl.col("_ad")).dt.total_days() / _MONTH_DAYS
    work = work.with_columns(
        pl.when((months >= 0) & (months <= _MAX_MONTHS)).then(months).otherwise(None).alias("_months")
    )
    work = work.with_columns(pl.col("_months").is_not_null().alias("_granted"))

    # (b) 「ほぼ出揃う月数」をデータ自身の分位から決める
    q = float(cfg.get("censor_quantile", 0.9))
    horizon = None
    if work.height:
        horizon = work.select(pl.col("_months").quantile(q, "nearest")).item()
    # データが薄くて分位が取れない場合の保険（36ヶ月＝審査請求期限の目安を下限に置く）
    horizon = float(horizon) if horizon is not None else 60.0
    horizon = float(min(max(horizon, 36.0), _MAX_MONTHS))
    return work, as_of, horizon


def _aggregate(
    work: pl.DataFrame,
    keys: list[str],
    horizons: list[int],
    min_granted: int,
) -> pl.DataFrame:
    """共通の集計本体（cohort=year も pooled も同じ式で回す）。"""
    aggs = [
        pl.len().alias("application_count"),
        pl.col("_granted").sum().cast(pl.Int64).alias("granted_count"),
        pl.col("_months").median().alias("grant_months_median"),
        pl.col("_months").mean().alias("grant_months_mean"),
        pl.col("_months").quantile(0.25, "nearest").alias("grant_months_p25"),
        pl.col("_months").quantile(0.75, "nearest").alias("grant_months_p75"),
        pl.col("application_year").min().cast(pl.Int64).alias("year_from"),
        pl.col("application_year").max().cast(pl.Int64).alias("year_to"),
    ]
    # (c) Nヶ月以内に登録された件数（分母は後段で application_count）
    for h in horizons:
        aggs.append((pl.col("_months") <= h).sum().cast(pl.Int64).alias(f"_within_{h}"))

    g = work.group_by(keys).agg(aggs)
    g = g.with_columns((pl.col("granted_count") / pl.col("application_count")).alias("grant_rate"))
    # 件数が薄いセルの中央値/分位はノイズなので出さない（読めない数字は載せない）
    thin = pl.col("granted_count") < min_granted
    g = g.with_columns(
        [
            pl.when(thin).then(None).otherwise(pl.col(c)).alias(c)
            for c in ("grant_months_median", "grant_months_mean", "grant_months_p25", "grant_months_p75")
        ]
    )
    return g


@register("grant_lead_time")
def grant_lead_time(ctx: AnalysisContext) -> dict[str, pl.DataFrame]:
    cfg = _cfg(ctx)
    horizons = _horizons(cfg)
    min_granted = int(cfg.get("min_granted", 5))
    schema = out_schema(horizons)
    frame = ctx.company_frame

    # 実データ移行の保険: tagged に registration_date が無い（古い成果物）場合は空表を返す。
    if "registration_date" not in frame.columns or frame.height == 0:
        return {"grant_lead_time": pl.DataFrame(schema=schema)}

    work, as_of, horizon = prepare(frame, cfg)
    if work.height == 0:
        return {"grant_lead_time": pl.DataFrame(schema=schema)}

    # --- 事業(分野)セグメントの組み立て -------------------------------------
    # 既存の分野フィルタ実装をそのまま再利用する。analyze/__init__ はこのモジュールを
    # import 済みなので、循環 import を避けるためここ（関数内）で遅延 import する。
    from . import _field_membership_expr
    from ..config import load_fields

    field_match = getattr(ctx.settings, "field_match", "primary")
    if ctx.field_id and ctx.field_id != "all":
        # `--field X` 実行では入口で既にその分野に絞られている。そこから更に分野で割ると
        # 「二次電池で絞ったのに他事業が出る」（IPCとFIの複数分類による重複所属）となり
        # 読み手を混乱させるので、セグメント軸は現在のスコープ1つに畳む。
        # 事業横断の比較は分野を指定しない実行（output/grant_lead_time.csv）で見る。
        segments: list[tuple[str, str, pl.DataFrame]] = [(ctx.field_id, ctx.field_name, work)]
    else:
        segments = [("all", "全分野", work)]
        for f in load_fields():
            # 1件の特許が複数の分野コードを持てるため、セグメントは互いに排他ではない
            # （同じ特許が二次電池とディスプレイの両方に数えられ得る）。構成比ではないので問題ない。
            sub = work.filter(_field_membership_expr(f, field_match))
            if sub.height:
                segments.append((f.field_id, f.name, sub))

    # 観測可能期間: as_of − その出願年の年末（コホート内で最も観測が浅い案件に合わせる）
    obs_expr = (
        (pl.lit(as_of) - pl.date(pl.col("application_year"), 12, 31)).dt.total_days() / _MONTH_DAYS
    ).clip(lower_bound=0.0)

    parts: list[pl.DataFrame] = []
    for order, (sid, sname, sub) in enumerate(segments):
        # --- cohort="year": 出願年ごと ---
        by_year = _aggregate(sub, ["company_id", "company_name", "application_year"], horizons, min_granted)
        by_year = by_year.with_columns(
            pl.lit("year").alias("cohort"),
            obs_expr.alias("observable_months"),
        ).with_columns((pl.col("observable_months") < horizon).alias("censored"))

        # --- cohort="pooled": 打ち切りでない出願年だけを通算 ---
        open_years = (
            by_year.filter(~pl.col("censored")).get_column("application_year").unique().to_list()
        )
        pooled_src = sub.filter(pl.col("application_year").is_in(open_years)) if open_years else sub.head(0)
        if pooled_src.height:
            pooled = _aggregate(pooled_src, ["company_id", "company_name"], horizons, min_granted)
            pooled = pooled.with_columns(
                pl.lit("pooled").alias("cohort"),
                pl.lit(None, dtype=pl.Int64).alias("application_year"),
                # pooled は打ち切り年を除いて作るので定義上 False。観測期間は年をまたぐため null。
                pl.lit(None, dtype=pl.Float64).alias("observable_months"),
                pl.lit(False).alias("censored"),
            )
            seg = pl.concat([by_year, pooled], how="diagonal_relaxed")
        else:
            seg = by_year

        parts.append(
            seg.with_columns(
                pl.lit(sid).alias("segment_id"),
                pl.lit(sname).alias("segment_name"),
                pl.lit(order, dtype=pl.Int64).alias("_segorder"),
            )
        )

    out = pl.concat(parts, how="diagonal_relaxed")

    # (c) Nヶ月以内の割合。観測窓が足りない行は null（測れないものは数字にしない）。
    #     pooled 行は観測期間が null なので、含めた出願年すべてが N ヶ月観測済みかで判定する。
    ratio_cols = []
    for h in horizons:
        enough = (
            pl.when(pl.col("cohort") == "pooled")
            .then((pl.lit(as_of) - pl.date(pl.col("year_to"), 12, 31)).dt.total_days() / _MONTH_DAYS >= h)
            .otherwise(pl.col("observable_months") >= h)
        )
        ratio_cols.append(
            pl.when(enough)
            .then(pl.col(f"_within_{h}") / pl.col("application_count"))
            .otherwise(None)
            .alias(f"granted_within_{h}m")
        )
    out = out.with_columns(ratio_cols)

    out = out.with_columns(
        pl.lit(round(horizon, 1)).alias("censor_horizon_months"),
        pl.lit(as_of.isoformat()).alias("as_of_date"),
    )
    # 丸め（CSVを人が読む前提。比率は4桁、月数は1桁）
    out = out.with_columns(
        [pl.col(c).round(1) for c in ("grant_months_median", "grant_months_mean", "grant_months_p25", "grant_months_p75", "observable_months")]
        + [pl.col("grant_rate").round(4)]
        + [pl.col(f"granted_within_{h}m").round(4) for h in horizons]
    )

    out = out.sort(
        ["_segorder", "company_id", "cohort", "application_year"], nulls_last=False
    ).drop("_segorder")
    return {"grant_lead_time": out.select(list(schema.keys()))}
