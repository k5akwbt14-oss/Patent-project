"""製品群（config/products/<company>.yaml）で出願を数え直す。

    set PATENTPIPE_SETTINGS=config\\settings.real.yaml
    python scripts/runcap.py scripts/product_summary.py                # 既定 nitto_denko
    python scripts/runcap.py scripts/product_summary.py --map nitto_denko --from-year 1991

出力:
    output/article/<slug>/csv/p_製品群別_件数と構成比.csv   年 × 製品群
    output/article/<slug>/csv/p_製品群_取りこぼし.csv       表を育てる材料

表を書き換えたら再実行するだけで数字が変わります（図版の再構築は不要）。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import polars as pl

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from patentpipe.article import products as pr  # noqa: E402
from patentpipe.article.context import NITTO_DENKO  # noqa: E402

ARTICLES = {"nitto-denko": NITTO_DENKO}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--article", default="nitto-denko", choices=sorted(ARTICLES))
    ap.add_argument("--map", default="nitto_denko", help="config/products/<name>.yaml")
    ap.add_argument("--scope", default="group", choices=["group", "solo"])
    ap.add_argument("--from-year", type=int, default=1991,
                    help="集計の開始年。既定1991（それ以前は識別番号→社名の解決が効かない）")
    ap.add_argument("--to-year", type=int, default=None,
                    help="集計の終了年。既定は手元データの最終年（打ち切り区間は⚠で示す）")
    ap.add_argument("--drill", default=None, metavar="GROUP_ID",
                    help="中項目まで掘る大項目のid。既定は中項目が書かれている最初の大項目")
    a = ap.parse_args(argv)

    cfg = ARTICLES[a.article]
    frame_path = (Path("output/article") / cfg.slug / f"_frame_{a.scope}.parquet")
    if not frame_path.exists():
        print(f"フレームが無い: {frame_path}\n"
              f"  先に: python scripts/runcap.py scripts/build_article_figures.py --rebuild",
              file=sys.stderr)
        return 1

    pmap = pr.load_product_map(a.map)
    raw = pl.read_parquet(frame_path).unique("application_number")
    to_year = a.to_year or int(raw.get_column("application_year").max())
    frame = raw.filter(pl.col("application_year").is_between(a.from_year, to_year))
    print(f"[製品群] {pmap.company} / {len(pmap.groups)}区分 / "
          f"{a.from_year}-{to_year}年 {frame.height:,}件")

    # 打ち切り（right-censoring）の判定。出願は原則1年6か月後に公開されるので、
    # 直近年は「まだ公開されていない出願」がまるごと抜ける。件数も分類も足りない。
    # **ここを黙って伸ばすと「近年は減っている」という嘘のグラフになる。**
    cens = (frame.group_by("application_year")
            .agg(pl.len().alias("n"),
                 (pl.col("ipc_codes").list.len() > 0).mean().alias("ipc"),
                 pl.col("publication_date").is_not_null().mean().alias("pub"))
            .sort("application_year")
            .with_columns(((pl.col("ipc") < 0.85) | (pl.col("pub") < 0.80))
                          .alias("censored")))
    bad = cens.filter(pl.col("censored")).get_column("application_year").to_list()
    if bad:
        print(f"  ⚠ 打ち切り区間 {min(bad)}–{max(bad)}年: 未公開ぶんが入らないため"
              f"件数が実勢より低い。構成比は読めるが、実数の増減は読まないこと")
        for r in cens.filter(pl.col("censored")).iter_rows(named=True):
            print(f"      {r['application_year']}  出願{r['n']:4,}  "
                  f"IPC {r['ipc'] * 100:4.0f}%  公開済み {r['pub'] * 100:4.0f}%")
    print()

    # --- 全体の内訳 ---------------------------------------------------------
    cov = pr.coverage(frame, pmap)
    print("=== 製品群別の件数 ===")
    for r in cov.iter_rows(named=True):
        print(f"  {r['product_name']:22} {r['n']:6,}件  {r['share']:5.1f}%")

    # --- 年次 ---------------------------------------------------------------
    comp = pr.composition(frame, pmap).join(
        cens.select("application_year", "censored"), on="application_year", how="left")
    out_dir = frame_path.parent / "csv"
    out_dir.mkdir(parents=True, exist_ok=True)
    p1 = out_dir / "p_製品群別_件数と構成比.csv"
    comp.write_csv(p1)

    print("\n=== 構成比の推移（5年ごと） ===")
    order = [g.name for g in sorted(pmap.groups, key=lambda g: g.priority)] \
        + [pmap.unmatched_name]
    wide = (comp.pivot(on="product_name", index="application_year", values="share")
            .fill_null(0.0).sort("application_year"))
    cols = [c for c in order if c in wide.columns]
    print("  年   " + "".join(f"{c[:10]:>12}" for c in cols))
    marks = dict(zip(cens.get_column("application_year"), cens.get_column("censored")))
    for r in wide.iter_rows(named=True):
        y = r["application_year"]
        if (y % 5 and y != to_year) or y < a.from_year:
            continue
        print(f"  {y}" + "".join(f"{r[c]:11.1f}%" for c in cols)
              + ("  ⚠打ち切り" if marks.get(y) else ""))

    # --- 取りこぼし --------------------------------------------------------
    un = pr.assign(frame, pmap).unique("application_number").filter(
        pl.col("product_id") == pr.UNMATCHED_ID)
    miss = (un.select("ipc_codes").explode("ipc_codes").drop_nulls()
            .with_columns(pl.col("ipc_codes").str.slice(0, 4).alias("sc"))
            .group_by("sc").agg(pl.len().alias("n")).sort("n", descending=True))
    p2 = out_dir / "p_製品群_取りこぼし.csv"
    miss.write_csv(p2)
    print(f"\n=== 「{pmap.unmatched_name}」に落ちた {un.height:,}件 の主なサブクラス ===")
    for r in miss.head(12).iter_rows(named=True):
        t = (un.filter(pl.col("ipc_codes").list.eval(pl.element().str.slice(0, 4))
                       .list.contains(r["sc"]))
             .get_column("invention_title").drop_nulls().head(1).to_list())
        print(f"  {r['sc']}  {r['n']:5,}  {t[0][:44] if t else ''}")

    # --- 中項目（主役の大項目だけ掘る） -------------------------------------
    drill = a.drill or next((g.id for g in pmap.groups if g.subgroups), None)
    if drill:
        g = next(x for x in pmap.groups if x.id == drill)
        sub = pr.sub_composition(frame, pmap, drill)
        p3 = out_dir / f"p_中項目_{g.name}.csv"
        sub.write_csv(p3)
        tot = (sub.group_by("subproduct_name").agg(pl.col("n").sum().alias("n"))
               .sort("n", descending=True))
        base = tot.get_column("n").sum()
        print(f"\n=== 中項目: {g.name}（母数は会社全体 {base:,}件） ===")
        for r in tot.iter_rows(named=True):
            print(f"  {r['subproduct_name']:26} {r['n']:6,}件  {r['n']/base*100:5.1f}%")

        # 母数は会社全体。中項目は大項目の入れ子ではなく別の切り口なので
        # （products.assign_sub の説明を参照）、ここで「大項目の中の割合」と
        # 書くと嘘になる。
        print(f"\n=== 中項目の構成比 推移（5年ごと・母数は会社全体の出願） ===")
        names = [r["subproduct_name"] for r in tot.iter_rows(named=True)]
        wide2 = (sub.pivot(on="subproduct_name", index="application_year", values="share")
                 .fill_null(0.0).sort("application_year"))
        cols2 = [c for c in names if c in wide2.columns]
        print("  年   " + "".join(f"{c[:12]:>14}" for c in cols2))
        for r in wide2.iter_rows(named=True):
            y = r["application_year"]
            if y % 5 and y != to_year:
                continue
            print(f"  {y}" + "".join(f"{r[c]:13.1f}%" for c in cols2)
                  + ("  ⚠打ち切り" if marks.get(y) else ""))
        print(f"\n  {p3}")

    print(f"\n  {p1}\n  {p2}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
