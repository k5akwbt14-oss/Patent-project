"""「グループ会社の提案」に何が使えるかを実測する。

候補になりうる手がかりは4つ。**どれが実際に埋まっているか**を見てから設計する。
（項目名があることと、値が入っていることは別。このプロジェクトで何度も外している）

  1. applicant_id          同じ識別番号 ＝ 旧社名・表記ゆれ
  2. integrated_applicant_id  特許庁が管理した統合先（合併・商号変更）
  3. corporate_number      法人番号13桁（未突合なら全部null）
  4. applicant_addr        住所が同じ ＝ 同一グループの登記
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import polars as pl  # noqa: E402

from patentpipe import applicant_index as ai  # noqa: E402
from patentpipe.config import Settings  # noqa: E402


def main() -> int:
    st = Settings.load()
    idx = ai.load(st)
    df = idx.df
    n = df.height
    print(f"索引 {n:,} 名\n")

    for c in ("applicant_id", "integrated_applicant_id", "corporate_number",
              "master_name", "applicant_name_en", "applicant_kana"):
        filled = n - df.get_column(c).null_count()
        print(f"  {c:<26} {filled:>9,} / {n:,}  ({filled / n:.1%})")

    print("\n同じ識別番号を複数の名前が共有している例:")
    multi = (
        df.drop_nulls("applicant_id").group_by("applicant_id")
        .agg(pl.len().alias("names"), pl.col("applicant_name"),
             pl.col("n_apps").sum().alias("apps"))
        .filter(pl.col("names") > 1).sort("apps", descending=True)
    )
    print(f"  {multi.height:,} 番号が2名以上を抱える")
    for r in multi.head(5).iter_rows(named=True):
        print(f"    {r['applicant_id']} ({r['apps']:,}件): "
              f"{' / '.join(r['applicant_name'][:4])}")

    print("\n統合先が入っている例:")
    integ = df.drop_nulls("integrated_applicant_id").sort("n_apps", descending=True)
    print(f"  {integ.height:,} 名")
    for r in integ.head(5).iter_rows(named=True):
        tgt = df.filter(pl.col("applicant_id") == r["integrated_applicant_id"])
        name = tgt.get_column("applicant_name")[0] if tgt.height else "(索引に無し)"
        print(f"    {r['applicant_name']} [{r['applicant_id']}] "
              f"→ {r['integrated_applicant_id']} {name}")

    print("\n社名の前方一致でグループを拾えるか（正規化名の接頭辞）:")
    for stem in ("パナソニック", "富士フイルム", "日東電工", "トヨタ", "住友化学"):
        hit = (df.filter(pl.col("name_norm").str.starts_with(stem.lower()))
                 .sort("n_apps", descending=True))
        print(f"  『{stem}』 {hit.height} 名 / {hit.get_column('n_apps').sum():,}件")
        for r in hit.head(5).iter_rows(named=True):
            print(f"      {r['n_apps']:>8,}  {r['applicant_name']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
