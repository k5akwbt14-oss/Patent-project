"""通し実行の抜け漏れを洗い出す（P4の完了確認）。

**「成功しました」を信じない**ための道具。台帳の status=ok と、実際に何行入ったかを
突き合わせる。今日だけで「黙って0件」を2回踏んでいる:

- `P2005-99*.BIN` 6本 … データを `/patent/<master>/` の**外**に置いているため、
  どのマスタ指定でも0件。ok で記録されると後から足すマスタで永久にスキップされる
- `appealm` / `ipcm` … 振り分けが未実装なので、読んでも0行

見るもの:
1. 台帳に無いイメージ（＝一度も触っていない）
2. status=ok なのに rows=0 のイメージ（＝黙って空）
3. status=failed のイメージとその理由
4. マスターに実際に入った行数とパーティション

    set PATENTPIPE_SETTINGS=config\\settings.real.yaml
    python scripts/check_build_coverage.py
    python scripts/check_build_coverage.py --clear-empty   # 0行のokを台帳から消す
"""
from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import polars as pl  # noqa: E402

from patentpipe import build_master as bm  # noqa: E402
from patentpipe import schema as sch  # noqa: E402
from patentpipe.config import Settings  # noqa: E402
from patentpipe.iso_reader import iter_images  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--clear-empty", action="store_true",
                    help="rows=0 の ok エントリを台帳から消して再訪できるようにする")
    args = ap.parse_args()

    settings = Settings.load()
    manifest = bm.load_manifest(settings)
    images = {p.stem: p for p in iter_images(settings.hdd_raw)}
    entries = manifest.get("images", {})

    status = Counter(v.get("status", "?") for v in entries.values())
    untouched = sorted(set(images) - set(entries))
    empty_ok = sorted(k for k, v in entries.items()
                      if v.get("status") == "ok" and not v.get("rows"))
    failed = {k: v.get("error", "") for k, v in entries.items()
              if v.get("status") != "ok"}

    print(f"イメージ {len(images):,} 本 / 台帳 {len(entries):,} 件")
    print("  台帳の内訳: " + ", ".join(f"{k}={v:,}" for k, v in status.most_common()))
    print()

    rc = 0
    if untouched:
        rc = 1
        print(f"★一度も触っていないイメージ: {len(untouched)} 本")
        for n in untouched[:10]:
            print(f"    {n}")
        if len(untouched) > 10:
            print(f"    …他 {len(untouched) - 10} 本")
        print()

    if empty_ok:
        rc = 1
        print(f"★status=ok なのに0行のイメージ: {len(empty_ok)} 本")
        print("  台帳に残ると、後からマスタを足したときに黙ってスキップされる")
        for n in empty_ok:
            print(f"    {n}")
        if args.clear_empty:
            for n in empty_ok:
                entries.pop(n, None)
            bm.save_manifest(settings, manifest)
            print(f"  → 台帳から {len(empty_ok)} 件を削除した（次回再訪される）")
        else:
            print("  → --clear-empty で削除できる")
        print()

    if failed:
        print(f"失敗したイメージ: {len(failed)} 本")
        for n, err in list(failed.items())[:10]:
            print(f"    {n}: {err[:100]}")
        print()

    print("=== マスターの中身 ===")
    total = 0
    for t in sch.TABLES:
        d = sch.table_dir(settings.ssd_work, t.name)
        if not d.exists() or not any(d.rglob("*.parquet")):
            continue
        n = pl.scan_parquet(d / "**/*.parquet").select(pl.len()).collect().item()
        parts = len([p for p in d.iterdir() if p.is_dir()]) or 1
        total += n
        print(f"  {t.name:<18} {n:>13,} 行 / {parts:>3} パーティション")
    print(f"  {'合計':<17} {total:>13,} 行")

    size = sum(f.stat().st_size for f in
               sch.master_dir(settings.ssd_work).rglob("*.parquet"))
    print(f"  容量 {size / 1e9:.2f} GB")
    return rc


if __name__ == "__main__":
    sys.exit(main())
