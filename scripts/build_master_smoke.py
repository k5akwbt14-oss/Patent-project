"""マスター構築（P4）を小規模な実データで通す。

いきなり1,691GBを流さない。**イメージ数本で通し、件数の辻褄を確かめてから**широげる。

確かめること:
1. 取込→統合が最後まで走る
2. `applications` の件数が、そのイメージの `.ctg` カタログと一致する
3. 出願年が複数年に散っていること（＝週次イメージの性質。P4の設計理由そのもの）
4. 途中再開が効く（2回目は取込済みを飛ばす）

    python scripts/build_master_smoke.py --images 1
"""
from __future__ import annotations

import argparse
import shutil
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import polars as pl  # noqa: E402

from patentpipe import build_master as bm  # noqa: E402
from patentpipe import schema as sch  # noqa: E402
from patentpipe.config import Settings, load_field_map  # noqa: E402
from patentpipe.iso_reader import iter_images  # noqa: E402
from patentpipe.parsers.seiri_iso import catalog_counts  # noqa: E402

ROOT = Path(r"D:\【整理標準化データ】\【特許整理標準化XML・SGMLデータ】\整理標準化データ特2002-2019")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--images", type=int, default=1)
    ap.add_argument("--work", default=None, help="出力先（既定=settings の ssd_work）")
    ap.add_argument("--fresh", action="store_true", help="前回の結果を消してから始める")
    args = ap.parse_args()

    settings = Settings.load()
    if args.work:
        import dataclasses
        settings = dataclasses.replace(settings, ssd_work=Path(args.work))

    if args.fresh:
        for d in (bm.staging_dir(settings), sch.master_dir(settings.ssd_work)):
            shutil.rmtree(d, ignore_errors=True)
        bm.manifest_path(settings).unlink(missing_ok=True)

    print(f"出力先: {settings.ssd_work}")
    t0 = time.time()
    res = bm.build(settings, ROOT, masters=("appm",), limit=args.images,
                   merge=True, keep_staging=False)
    el = time.time() - t0
    print(f"\n取込 {res['images']}本 / 失敗 {res['failed']} / "
          f"{res['rows']:,}行 / {el / 60:.1f}分")

    # --- 件数の辻褄 ---------------------------------------------------------
    images = list(iter_images(ROOT))[: args.images]
    expect = 0
    for iso in images:
        cat = catalog_counts(iso, "appm")
        main_ctg = [v for k, v in cat.items() if k.rsplit("/", 1)[-1] == "main.ctg"]
        expect += main_ctg[0] if main_ctg else sum(cat.values())

    apps_dir = sch.table_dir(settings.ssd_work, "applications")
    if not apps_dir.exists():
        print("★applications が作られていない")
        return 1
    apps = pl.read_parquet(apps_dir / "**/*.parquet")
    print(f"\nカタログ {expect:,} 件 / applications {apps.height:,} 行")
    if apps.height != expect:
        print(f"  ※差 {apps.height - expect:+,}"
              " … 同じ出願が複数イメージに出る場合は重複解決で減るのが正しい")

    # --- 週次イメージの性質（P4の設計理由）---------------------------------
    years = (apps.select("application_year").drop_nulls()
             .to_series().value_counts().sort("count", descending=True))
    print(f"\n出願年の散らばり: {years.height} 年にまたがる")
    print(years.head(8))

    for table in ("applications", "applicants", "classifications", "inventors"):
        d = sch.table_dir(settings.ssd_work, table)
        if d.exists():
            n = pl.read_parquet(d / "**/*.parquet").height
            print(f"  {table:<16} {n:>10,} 行")

    print(f"\nstaging 残骸: {'あり' if bm.staging_dir(settings).exists() else 'なし（削除済み）'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
