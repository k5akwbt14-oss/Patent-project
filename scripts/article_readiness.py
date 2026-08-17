"""記事を1本書けるだけの材料が揃っているかを判定する。

## なぜ「マスターができた」で終わらせないか
行数が積み上がっても、**記事に使える形で揃っているか**は別の話。
たとえば主役1社の出願が取れていても、比較する競合が空なら記事にならない。
分類が付いていなければ「どの技術に賭けたか」が書けない。
登録率が出せなければ「質」に触れられない。

ここでは `config/companies.yaml` の対象社について、
**記事の主張に必要な素材が実際に引けるか**を1件ずつ確かめる。
足りないものは「足りない」と明示する（それが分かることが目的）。

    set PATENTPIPE_SETTINGS=config\\settings.real.yaml
    python scripts/article_readiness.py
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import polars as pl  # noqa: E402

from patentpipe import schema as sch  # noqa: E402
from patentpipe.config import Settings, load_companies  # noqa: E402
from patentpipe.normalize import CompanyMatcher  # noqa: E402

OK, NG, WARN = "OK  ", "★NG ", "▲   "


def _scan(work: Path, table: str) -> pl.LazyFrame | None:
    d = sch.table_dir(work, table)
    if not d.exists() or not any(d.rglob("*.parquet")):
        return None
    return pl.scan_parquet(d / "**/*.parquet")


def main() -> int:
    settings = Settings.load()
    work = settings.ssd_work
    companies = load_companies()
    if not companies:
        print("companies.yaml に対象社がありません")
        return 2

    print(f"マスター: {work}")
    print(f"対象社: {', '.join(c.name for c in companies)}\n")

    problems: list[str] = []

    # --- 1. 会社名から出願にたどり着けるか --------------------------------
    applicants = _scan(work, "applicants")
    if applicants is None:
        print(f"{NG}applicants テーブルが無い")
        return 1

    matcher = CompanyMatcher(companies)
    names = (applicants.select("applicant_name").drop_nulls().unique()
             .collect().get_column("applicant_name").to_list())
    hits: dict[str, list[str]] = {}
    for n in names:
        cid = matcher.match_one(n)
        if cid:
            hits.setdefault(cid, []).append(n)

    print("## 1. 会社名 → 出願人レコード")
    for c in companies:
        got = hits.get(c.company_id, [])
        mark = OK if got else NG
        print(f"  {mark}{c.name:<10} 名寄せで拾えた表記 {len(got):>3} 種類")
        if not got:
            problems.append(f"{c.name}: 出願人として1件も見つからない")

    # --- 2. 記事の3本柱が引けるか ----------------------------------------
    apps = _scan(work, "applications")
    cls = _scan(work, "classifications")
    print("\n## 2. 記事の主張に必要な素材")

    if apps is None:
        print(f"{NG}applications が無い")
        return 1

    # ★全件を materialize しない。会社ごとに**集計だけ**を取る。
    #   最初は join 結果を collect() していて 4GB の確保に失敗した。
    #   1,629万出願 × 1,840万出願人を展開すれば当然そうなる。
    #   欲しいのは会社ごとの件数と期間だけなので、集計まで lazy で降ろす
    app_numbers: dict[str, pl.DataFrame] = {}
    for c in companies:
        got = hits.get(c.company_id, [])
        if not got:
            continue
        nums = (applicants.filter(pl.col("applicant_name").is_in(got))
                .select("application_number", "law_cd").unique())
        stats = nums.join(apps, on=["application_number", "law_cd"], how="left").select(
            pl.len().alias("n"),
            pl.col("application_year").min().alias("y0"),
            pl.col("application_year").max().alias("y1"),
            pl.col("registration_number").is_not_null().sum().alias("reg"),
            pl.col("final_disposition").is_not_null().sum().alias("disp"),
        ).collect().to_dicts()[0]
        app_numbers[c.company_id] = nums.collect()

        n, reg, disp = stats["n"], stats["reg"], stats["disp"]
        span = (stats["y0"], stats["y1"])
        print(f"\n  【{c.name}】出願 {n:,} 件  期間 {span[0]}–{span[1]}")
        print(f"      {OK if n >= 1000 else WARN}件数推移: {n:,} 件"
              f"{'' if n >= 1000 else '  ← 少ない。時系列グラフが痩せる'}")
        print(f"      {OK if reg else NG}登録あり: {reg:,} 件"
              f"（登録率 {reg / n:.1%}）" if n else "")
        print(f"      {OK if disp else NG}最終処分コード: {disp:,} 件"
              f"{'' if disp else '  ← 登録率の分母が作れない'}")
        if not disp:
            problems.append(f"{c.name}: 最終処分が空で登録率を書けない")

    # --- 3. 分類（どの技術に賭けたか）------------------------------------
    print("\n## 3. 技術分野（IPC/Fターム）")
    if cls is None:
        print(f"{NG}classifications が無い")
        problems.append("分類テーブルが無い")
    else:
        if not app_numbers:
            print(f"{NG}対象社の出願が特定できていない")
            return 1
        target_apps = pl.concat(list(app_numbers.values())).select(
            "application_number").unique()
        c2 = (cls.join(target_apps.lazy(), on="application_number", how="inner")
              .group_by("scheme").agg(pl.len().alias("n")).collect())
        if c2.height == 0:
            print(f"{NG}対象社の出願に分類が1件も付いていない")
            problems.append("対象社の出願に分類が付いていない")
        for row in c2.iter_rows(named=True):
            print(f"  {OK}{row['scheme']:<8} {row['n']:,} 件")

    # --- 4. 攻守・引用 ----------------------------------------------------
    print("\n## 4. 関係性（記事の“物語”になる部分）")
    for table, label, why in (
        ("citations", "引用", "他社をどれだけ引いた／引かれたか"),
        ("appeal_parties", "審判の当事者", "誰が誰を潰しに来たか"),
        ("right_persons", "権利者", "権利の移転・保有"),
    ):
        lf = _scan(work, table)
        if lf is None:
            print(f"  {NG}{label}: テーブルが無い  （{why}）")
            problems.append(f"{label}が無い")
            continue
        n = lf.select(pl.len()).collect().item()
        print(f"  {OK if n else NG}{label}: {n:,} 件  （{why}）")

    # --- 判定 -------------------------------------------------------------
    print("\n" + "=" * 60)
    if problems:
        print(f"記事化の障害 {len(problems)} 件:")
        for p in problems:
            print(f"  - {p}")
        return 1
    print("記事1本を書くための素材は揃っている。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
