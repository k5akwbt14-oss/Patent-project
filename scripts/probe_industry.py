"""業種を変えて「IPCメイングループ=製品群」仮説を検証する（観測専用）。

probe_grouping.py の結論（化学・素材5社）が他業種で崩れないかを見る。
親タスクの `output/_frame_cache.parquet` は触らず、業種ごとに
`output/_probe_cache_<tag>.parquet` へ保存する。

  set PATENTPIPE_SETTINGS=config\\settings.real.yaml
  python scripts/probe_industry.py --build auto "[トヨタ] id:000003207" "[デンソー] id:000004260"
  python scripts/probe_industry.py --report auto elec pharma mach chem
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

import polars as pl  # noqa: E402

OUT = Path("output")


def cache_path(tag: str) -> Path:
    return OUT / f"_probe_cache_{tag}.parquet"


def build(tag: str, lines: list[str]) -> None:
    from patentpipe import views, webapp
    from patentpipe.config import Settings

    st = Settings.load()
    webapp._STATE.update(webapp._load())
    series = [s for s in webapp.resolve(lines, suggest=False) if s.names]
    for s in series:
        print(f"  {s.label}: {len(s.names)}名義 / {s.n_apps:,}出願")
    frame = views.build_company_frame_for_names(
        st, [(n, s.sid) for s in series for n in s.names],
        {s.sid: s.label for s in series})
    OUT.mkdir(parents=True, exist_ok=True)
    frame.write_parquet(cache_path(tag))
    print(f"[{tag}] フレーム {frame.height:,} 行 -> {cache_path(tag)}")


# ---------------------------------------------------------------- 集計側

MATERIAL_SUFFIX = ("組成物", "樹脂", "材料", "重合体", "ポリマー", "化合物",
                   "誘導体", "共重合体", "モノマー", "混合物", "粒子", "剤")


def add_keys(frame: pl.DataFrame) -> pl.DataFrame:
    ipc = (pl.coalesce(pl.col("ipc_primary"), pl.col("ipc_codes").list.first())
           .str.replace_all(r"\s", ""))
    return frame.with_columns(
        ipc.str.slice(0, 4).alias("k_sub"),
        ipc.str.extract(r"^([A-Z]\d{2}[A-Z]\d+)").alias("k_main"),
        ipc.alias("k_full"),
    )


def level_stats(df: pl.DataFrame, key: str) -> dict:
    total = df.drop_nulls(key).height
    g = df.drop_nulls(key).group_by(key).len().sort("len", descending=True)
    counts = g.get_column("len").to_list()
    def cov(k: int) -> float:
        return sum(counts[:k]) / total if total else 0.0
    # 80%を覆うのに要する群数
    acc, need80 = 0, 0
    for i, c in enumerate(counts, 1):
        acc += c
        if acc / total >= 0.80:
            need80 = i
            break
    return {"n_groups": len(counts), "top10": cov(10), "top20": cov(20),
            "top30": cov(30), "need80": need80, "total": total}


def top_titles(df: pl.DataFrame, key: str, n_groups: int, n_titles: int = 3) -> pl.DataFrame:
    """群ごとの件数と、最頻の発明の名称（=群名候補）上位n_titles件。"""
    top = (df.drop_nulls(key).group_by(key).len().sort("len", descending=True)
             .head(n_groups))
    tt = (df.drop_nulls(key).drop_nulls("invention_title")
            .group_by([key, "invention_title"]).len()
            .sort("len", descending=True)
            .group_by(key, maintain_order=True)
            .agg(pl.col("invention_title").head(n_titles).alias("titles"),
                 pl.col("len").head(n_titles).alias("title_n")))
    return top.join(tt, on=key, how="left")


def report(tag: str) -> None:
    p = cache_path(tag)
    if tag == "chem" and not p.exists() and Path("output/_frame_cache.parquet").exists():
        p = Path("output/_frame_cache.parquet")
    frame = add_keys(pl.read_parquet(p))
    total = frame.height
    print("\n" + "=" * 78)
    print(f"■ 業種 [{tag}]  全 {total:,} 行  ({p.name})")
    for r in frame.group_by("company_name").len().sort("len", descending=True).iter_rows(named=True):
        print(f"    {r['company_name']}: {r['len']:,}")

    # --- 粒度ごとのカバー率 ---
    print(f"  {'水準':<14}{'群数':>7}{'top10':>8}{'top20':>8}{'top30':>8}{'80%に要る群数':>12}")
    for label, key in [("サブクラス", "k_sub"), ("メイングループ", "k_main"), ("サブグループ", "k_full")]:
        s = level_stats(frame, key)
        print(f"  {label:<13}{s['n_groups']:>7,}{s['top10']:>8.1%}{s['top20']:>8.1%}"
              f"{s['top30']:>8.1%}{s['need80']:>12,}")

    # --- 会社別: メイングループのtop20カバー率 ---
    print("  [会社別 メイングループ top20カバー率 / 群数]")
    for cname in frame.get_column("company_name").unique().sort().to_list():
        sub = frame.filter(pl.col("company_name") == cname)
        s = level_stats(sub, "k_main")
        print(f"    {cname:<14} 群数 {s['n_groups']:>5,}  top20 {s['top20']:6.1%}  "
              f"80%に {s['need80']:,} 群 (n={s['total']:,})")

    # --- Fターム ---
    with_ft = frame.filter(pl.col("fterm_codes").list.len() > 0).height
    themes = (frame.explode("fterm_codes").drop_nulls("fterm_codes")
                   .with_columns(pl.col("fterm_codes").str.slice(0, 5))
                   .unique(["application_number", "fterm_codes"]).height)
    print(f"  Fターム付与率 {with_ft / total:.1%} / 出願あたり平均テーマ数 "
          f"{themes / with_ft if with_ft else 0:.2f}（付与ありの中で）")

    # --- メイングループ上位20と群名候補 ---
    print("  [メイングループ上位20  件数(シェア)  群名候補=最頻の発明の名称]")
    mat = 0
    for r in top_titles(frame, "k_main", 20).iter_rows(named=True):
        titles = r["titles"] or []
        tn = r["title_n"] or []
        name = titles[0] if titles else "(名称なし)"
        flag = ""
        if name.endswith(MATERIAL_SUFFIX):
            flag = " ◆材料語"
            mat += 1
        alt = " ／ ".join(f"{t}({n})" for t, n in list(zip(titles, tn))[1:3])
        print(f"    {r['k_main']:<11}{r['len']:>7,} ({r['len']/total:5.1%})  {name}"
              f"({tn[0] if tn else 0}){flag}")
        if alt:
            print(f"    {'':11}{'':17}└ {alt}")
    print(f"  ◆材料語で終わる群名候補: {mat}/20")

    # --- 最大メイングループをサブグループに割ると何群になるか ---
    top1 = (frame.drop_nulls("k_main").group_by("k_main").len()
                 .sort("len", descending=True).head(1))
    if top1.height:
        code = top1.item(0, 0)
        sub = frame.filter(pl.col("k_main") == code)
        s = level_stats(sub, "k_full")
        print(f"  [最大群 {code} をサブグループに割ると] {s['n_groups']:,} 群 / "
              f"top10で {s['top10']:.1%}")
        for r in top_titles(sub, "k_full", 6).iter_rows(named=True):
            t = (r["titles"] or ["(名称なし)"])[0]
            print(f"      {r['k_full']:<16}{r['len']:>6,}  {t[:46]}")


def main(argv: list[str]) -> int:
    if argv and argv[0] == "--build":
        tag, lines = argv[1], argv[2:]
        build(tag, lines)
        return 0
    if argv and argv[0] == "--report":
        for tag in argv[1:]:
            report(tag)
        return 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
