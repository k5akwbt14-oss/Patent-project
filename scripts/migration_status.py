"""HDDの何をSSDへ移せて、何がまだかを実測で示す。

「HDD 4.4TB を全部移した」と誤解したまま進むと、後で
「あの分析ができない」と気づくことになる。**区分ごとに状態を出す。**
"""
from __future__ import annotations

import csv
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INV = ROOT / "data" / "inventory" / "hdd_files.csv"

# 区分 → いまの状態
STATUS = {
    "【整理標準化データ】": "一部",       # 特許のみ移管済み。商標/意匠/実用/2001以前は未
    "【特許情報標準データ（日次・週次データ）】": "一部",
    "【公報情報】": "一部",               # 本文のみ。商標/意匠/実用の公報は未
    "【補完データ】": "移管済み",
    "【翻訳データ】": "未着手",
    "【中国】": "未着手",
    "【韓国】": "未着手",
    "【インドネシア】": "未着手",
    "【オーストラリア】": "未着手",
    "【台湾】": "未着手",
}


def main() -> int:
    if not INV.exists():
        print(f"目録がありません: {INV}")
        return 2
    agg: Counter = Counter()
    with INV.open(encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        cols = reader.fieldnames or []
        path_col = next((c for c in ("path", "rel_path", "full_path") if c in cols), cols[0])
        size_col = next((c for c in ("bytes", "size", "size_bytes") if c in cols), None)
        for r in reader:
            p = r.get(path_col) or ""
            # パス中の最初の 【…】 を区分名とみなす（バックスラッシュを含まない）
            key = "(その他)"
            for seg in p.replace("/", chr(92)).split(chr(92)):
                if seg.startswith("【") and seg.endswith("】"):
                    key = seg
                    break
            try:
                agg[key] += int(r.get(size_col) or 0)
            except (TypeError, ValueError):
                pass

    total = sum(agg.values())
    done = sum(v for k, v in agg.items() if STATUS.get(k) == "移管済み")
    partial = sum(v for k, v in agg.items() if STATUS.get(k) == "一部")
    todo = total - done - partial

    print(f"HDD 合計 {total / 1e9:,.0f} GB\n")
    print(f"{'区分':<40} {'容量':>10}  状態")
    print("-" * 66)
    for k, v in sorted(agg.items(), key=lambda kv: -kv[1]):
        print(f"  {k:<38} {v / 1e9:>8,.1f} GB  {STATUS.get(k, '?')}")
    print("-" * 66)
    print(f"  {'移管済み':<38} {done / 1e9:>8,.1f} GB  ({done / total:.0%})")
    print(f"  {'一部移管':<38} {partial / 1e9:>8,.1f} GB  ({partial / total:.0%})")
    print(f"  {'未着手':<38} {todo / 1e9:>8,.1f} GB  ({todo / total:.0%})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
