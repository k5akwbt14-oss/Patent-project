"""`applications.final_disposition` を再パースせずに直す。

## 何が間違っていたか
`field_map` が `kind-of-final-decision-code` を `final_disposition` にマッピングしていた。
この要素の正式名称は **「査定種別」**（コード表 C0350: 0=査定無し / 1=登録査定 / 2=拒絶査定）で、
仕様書は「審査段階における査定の識別であり**最終処分とは異なる**」と明記している。

本来の最終処分は `disposition-in-exam/kind-of-disposition-in-exam`
（コード表 C0360 / 標準データ INDEX 01270 の A コード体系）:

    A01 登録 / A04 取下 / A05 放棄 / A09 未審査請求みなし取下 / A45 登録料未納却下

混同したまま登録率を出したところ 26–34% になった（決着ベースの正解は 62–71%）。

## なぜ再パースが要らないか
**明示マッピング以外を丸ごと拾う `attributes` 列**に、本来のAコードがそのまま残っている。
列挙方式にしていたら、ここで28時間の再変換が必要になっていた。

    set PATENTPIPE_SETTINGS=config\\settings.real.yaml
    python scripts/repair_final_disposition.py [--dry-run]
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import polars as pl  # noqa: E402

from patentpipe import schema as sch  # noqa: E402
from patentpipe.config import Settings  # noqa: E402

# attributes に入っているパス（世代で接頭辞が違う）
ATTR_KEYS = (
    "detail-of-application/disposition-in-exam/kind-of-disposition-in-exam",
    "jp:detail-of-application/jp:disposition-in-exam/jp:kind-of-disposition-in-exam",
    "jp:fundamental-article-info/jp:detail-of-application/"
    "jp:disposition-in-exam/jp:kind-of-disposition-in-exam",
)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    settings = Settings.load()
    tbl = sch.get("applications")
    cols = [c.name for c in tbl.columns]
    d = sch.table_dir(settings.ssd_work, "applications")
    parts = sorted(p for p in d.iterdir() if p.is_dir())
    print(f"パーティション {len(parts)} 個")

    moved = filled = total = 0
    t0 = time.time()
    for i, part in enumerate(parts, 1):
        f = part / "data.parquet"
        if not f.exists():
            continue
        df = pl.read_parquet(f)
        total += df.height
        if "attributes" not in df.columns:
            continue

        # 1) いま final_disposition に入っている「査定種別」を正しい列へ移す
        if "examination_decision" not in df.columns:
            df = df.with_columns(pl.lit(None, dtype=pl.Utf8).alias("examination_decision"))
        is_decision = pl.col("final_disposition").is_in(["0", "1", "2"])
        n_moved = df.filter(is_decision).height
        df = df.with_columns(
            pl.when(is_decision & pl.col("examination_decision").is_null())
              .then(pl.col("final_disposition"))
              .otherwise(pl.col("examination_decision")).alias("examination_decision"),
            pl.when(is_decision).then(None)
              .otherwise(pl.col("final_disposition")).alias("final_disposition"),
        )
        moved += n_moved

        # 2) attributes から本来のAコードを取り出して埋める
        expr = pl.lit(None, dtype=pl.Utf8)
        for key in ATTR_KEYS:
            idx = (pl.col("attributes").struct.field("keys")
                   .list.eval(pl.element() == key).list.arg_max())
            found = (pl.col("attributes").struct.field("keys")
                     .list.contains(key))
            expr = pl.when(found & expr.is_null()).then(
                pl.col("attributes").struct.field("values").list.get(idx, null_on_oob=True)
            ).otherwise(expr)
        df = df.with_columns(expr.alias("_a"))
        n_filled = df.filter(
            pl.col("final_disposition").is_null() & pl.col("_a").is_not_null()).height
        df = df.with_columns(
            pl.when(pl.col("final_disposition").is_null())
              .then(pl.col("_a")).otherwise(pl.col("final_disposition"))
              .alias("final_disposition")
        ).drop("_a").select(cols)
        filled += n_filled

        if not args.dry_run:
            tmp = f.with_suffix(".parquet.tmp")
            df.write_parquet(tmp, compression="zstd")
            tmp.replace(f)
        if i % 10 == 0 or i == len(parts):
            print(f"  {i}/{len(parts)}  移動 {moved:,} / 補填 {filled:,}  "
                  f"{time.time() - t0:,.0f}s", flush=True)

    print(f"\n{'（試算のみ）' if args.dry_run else ''}"
          f"対象 {total:,} 行 / 査定種別を移動 {moved:,} / 最終処分を補填 {filled:,}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
