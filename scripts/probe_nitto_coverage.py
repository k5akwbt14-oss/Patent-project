"""日東電工のグラフ12枚に向けた**列の埋まり具合**を年次で実測する（観測のみ・実装しない）。

測ること:
  A. グループ会社候補（applicant_index.group_candidates）
  B. 会社フレーム（views.build_company_frame_for_names）の年次カバレッジ
     出願件数 / ipc_primary / ipc_codes / inventor / registration_date /
     共同出願 / invention_title / publication_date
  C. applications テーブル直読みで final_disposition・examination_decision・
     request_for_examination_number の年代別分布（登録率が計算できるか）

    $env:PATENTPIPE_SETTINGS='config\\settings.real.yaml'; python scripts\\probe_nitto_coverage.py
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import polars as pl  # noqa: E402

from patentpipe.config import Settings  # noqa: E402

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

CACHE = Path("output/_probe_nitto.parquet")
LINES = ["[日東電工] 日東電工"]
YEARS = list(range(1964, 2027))


def build_frame(st: Settings) -> pl.DataFrame:
    from patentpipe import views, webapp

    webapp._STATE.update(webapp._load())
    series = [s for s in webapp.resolve(LINES, suggest=False) if s.names]
    for s in series:
        print(f"  系列 {s.sid} 『{s.label}』 名前 {len(s.names)} 件")
        for n in s.names[:20]:
            print(f"    - {n}")
        if len(s.names) > 20:
            print(f"    ... 他 {len(s.names) - 20} 件")
    pairs = [(n, s.sid) for s in series for n in s.names]
    df = views.build_company_frame_for_names(
        st, pairs, {s.sid: s.label for s in series})
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    df.write_parquet(CACHE)
    print(f"  フレーム {df.height:,} 行 -> {CACHE}")
    return df


def group_probe(st: Settings) -> None:
    from patentpipe import applicant_index as ai

    idx = ai.load(st)
    print("\n## A. グループ会社候補（『日東電工』部分一致で当たった名前 → group_candidates）")
    hit = idx.search("日東電工")
    names = hit.get_column("applicant_name").to_list()
    print(f"検索『日東電工』当たり {len(names)} 名:")
    for r in hit.iter_rows(named=True):
        print(f"  ● {r['n_apps']:>8,}  {r['applicant_name']}"
              f"  [{r.get('applicant_id')}] {r.get('y0')}–{r.get('y1')}")
    cand = idx.group_candidates(names, limit=30)
    print(f"group_candidates → {cand.height} 名:")
    for r in cand.iter_rows(named=True):
        print(f"  ○ {r['n_apps']:>8,}  {r['applicant_name']}   〔{r['reason']}〕")
    # 明示的に気になる名前も部分一致で個別確認
    for probe in ("ニトムズ", "日東ライフテック", "日東シンコー", "日東オプティカル",
                  "日東", "nitto"):
        try:
            h = idx.search(probe)
        except Exception as e:  # noqa: BLE001
            print(f"  『{probe}』検索エラー: {e}")
            continue
        total = h.get_column("n_apps").sum()
        print(f"  参考検索『{probe}』: {h.height} 名 / {total:,} 件")
        for r in h.head(8).iter_rows(named=True):
            print(f"      {r['n_apps']:>8,}  {r['applicant_name']}  {r['y0']}–{r['y1']}")


def pct(n, d) -> str:
    if d == 0:
        return "-"
    return f"{n / d:.1%}"


def yearly_table(df: pl.DataFrame) -> None:
    print("\n## B. 会社フレームの年次カバレッジ（出願年ベース、1964–2026 全年）")
    # 出願番号単位に畳む（系列1本なので実質そのままだが念のため）
    u = df.unique(subset=["application_number"])
    n_null_year = u.filter(pl.col("application_year").is_null()).height
    print(f"フレーム総行 {df.height:,} / ユニーク出願 {u.height:,} / "
          f"出願年null {n_null_year:,} 件")

    agg = (
        u.group_by("application_year")
        .agg(
            pl.len().alias("apps"),
            pl.col("ipc_primary").is_not_null().sum().alias("ipc_prim"),
            (pl.col("ipc_codes").list.len() > 0).sum().alias("ipc_any"),
            (pl.col("inventor_names").list.len() > 0).sum().alias("inv_any"),
            pl.col("registration_date").is_not_null().sum().alias("reg"),
            (pl.col("applicant_count") > 1).sum().alias("joint"),
            pl.col("invention_title").is_not_null().sum().alias("title"),
            pl.col("publication_date").is_not_null().sum().alias("pub"),
        )
    )
    inv_uniq = (
        u.select("application_year", "inventor_names")
        .explode("inventor_names").drop_nulls("inventor_names")
        .group_by("application_year")
        .agg(pl.col("inventor_names").n_unique().alias("inv_uniq"))
    )
    base = pl.DataFrame({"application_year": YEARS},
                        schema={"application_year": pl.Int64})
    t = (base.join(agg, on="application_year", how="left")
             .join(inv_uniq, on="application_year", how="left")
             .fill_null(0).sort("application_year"))

    print("\n| 年 | 出願 | IPC筆頭 | 筆頭% | IPC有 | 有% | 発明者% | 発明者異なり |"
          " 登録日% | 共同% | 名称% | 公開日% |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|")
    for r in t.iter_rows(named=True):
        a = r["apps"]
        print(f"| {r['application_year']} | {a:,} | {r['ipc_prim']:,} |"
              f" {pct(r['ipc_prim'], a)} | {r['ipc_any']:,} | {pct(r['ipc_any'], a)} |"
              f" {pct(r['inv_any'], a)} | {r['inv_uniq']:,} |"
              f" {pct(r['reg'], a)} | {pct(r['joint'], a)} |"
              f" {pct(r['title'], a)} | {pct(r['pub'], a)} |")

    tot = t.sum()
    a = tot["apps"][0]
    print(f"\n合計: 出願 {a:,} / IPC筆頭 {tot['ipc_prim'][0]:,} ({pct(tot['ipc_prim'][0], a)})"
          f" / IPC有 {tot['ipc_any'][0]:,} ({pct(tot['ipc_any'][0], a)})"
          f" / 登録日有 {tot['reg'][0]:,} ({pct(tot['reg'][0], a)})")


def _era_col() -> pl.Expr:
    y = pl.col("application_year")
    return (pl.when(y <= 1994).then(pl.lit("〜1994"))
              .when(y <= 2004).then(pl.lit("1995-2004"))
              .when(y <= 2014).then(pl.lit("2005-2014"))
              .otherwise(pl.lit("2015-")).alias("era"))


def disposition_probe(st: Settings, frame: pl.DataFrame) -> None:
    from patentpipe import schema as sch

    print("\n## C. applications 直読み: 処分・査定・審査請求（日東電工の出願に限定）")
    nums = frame.select("application_number").unique().lazy()
    d = sch.table_dir(st.ssd_work, "applications")
    lf = pl.scan_parquet(d / "**/*.parquet")
    have = set(lf.collect_schema().names())
    cols = [c for c in ["application_number", "application_year", "law_cd",
                        "final_disposition", "examination_decision",
                        "request_for_examination_number",
                        "registration_number", "registration_date"] if c in have]
    missing = [c for c in ["final_disposition", "examination_decision",
                           "request_for_examination_number"] if c not in have]
    if missing:
        print(f"★applications に無い列: {missing}")
    apps = (lf.select(cols)
              .join(nums, on="application_number", how="semi")
              .collect())
    print(f"該当 {apps.height:,} 行（law_cd 別: "
          + ", ".join(f"{r['law_cd']}:{r['len']:,}"
                      for r in apps.group_by("law_cd").len()
                      .sort("law_cd").iter_rows(named=True)) + "）")
    apps = apps.with_columns(_era_col())

    for col in ("final_disposition", "examination_decision"):
        if col not in apps.columns:
            continue
        print(f"\n### {col} の値別件数（年代別）")
        tab = (apps.group_by("era", col).len()
                   .sort(["era", "len"], descending=[False, True]))
        eras = ["〜1994", "1995-2004", "2005-2014", "2015-"]
        for era in eras:
            sub = tab.filter(pl.col("era") == era)
            total = sub["len"].sum()
            parts = ", ".join(
                f"{('null' if r[col] is None else r[col])}={r['len']:,}"
                for r in sub.iter_rows(named=True))
            print(f"  {era} (計{total:,}): {parts}")

    if "request_for_examination_number" in apps.columns:
        print("\n### request_for_examination_number 非null率（年代別）")
        t = (apps.group_by("era")
                 .agg(pl.len().alias("n"),
                      pl.col("request_for_examination_number")
                        .is_not_null().sum().alias("req"))
                 .sort("era"))
        for r in t.iter_rows(named=True):
            print(f"  {r['era']}: {r['req']:,} / {r['n']:,} ({pct(r['req'], r['n'])})")

    # 登録率が計算できるか: 年次で 審査請求あり・A01・決着(final_disposition非null)を出す
    print("\n### 年次: 出願 / 審査請求有 / final_disposition非null / A01(登録) / 査定1 / 査定2")
    y = (apps.group_by("application_year")
             .agg(pl.len().alias("apps"),
                  pl.col("request_for_examination_number").is_not_null().sum().alias("req")
                  if "request_for_examination_number" in apps.columns
                  else pl.lit(0).alias("req"),
                  pl.col("final_disposition").is_not_null().sum().alias("disp"),
                  (pl.col("final_disposition") == "A01").sum().alias("a01"),
                  (pl.col("examination_decision") == "1").sum().alias("dec1"),
                  (pl.col("examination_decision") == "2").sum().alias("dec2"),
                  pl.col("registration_date").is_not_null().sum().alias("regdate"))
             .sort("application_year"))
    base = pl.DataFrame({"application_year": YEARS},
                        schema={"application_year": y.schema["application_year"]})
    y = base.join(y, on="application_year", how="left").fill_null(0)
    print("| 年 | 出願 | 審査請求 | 処分有 | A01 | 査定1 | 査定2 | 登録日有 |")
    print("|---|---|---|---|---|---|---|---|")
    for r in y.iter_rows(named=True):
        print(f"| {r['application_year']} | {r['apps']:,} | {r['req']:,} |"
              f" {r['disp']:,} | {r['a01']:,} | {r['dec1']:,} | {r['dec2']:,} |"
              f" {r['regdate']:,} |")


def main(argv: list[str]) -> int:
    st = Settings.load()

    if CACHE.exists() and "--rebuild" not in argv:
        frame = pl.read_parquet(CACHE)
        print(f"フレーム {frame.height:,} 行（キャッシュ {CACHE}）")
    else:
        frame = build_frame(st)

    group_probe(st)
    yearly_table(frame)
    disposition_probe(st, frame)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
