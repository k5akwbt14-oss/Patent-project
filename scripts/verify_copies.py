"""HDD→SSDの生コピーをハッシュで照合する（P0）。

**robocopy はコピー後のハッシュ検証をしない。** サイズと日時が一致すれば成功として扱うので、
USB経由のビット化けは "FAILED 0" のまま素通りする。HDDは変換後に保管して二度と触らない前提なので、
**片付ける前にここで1回だけ全バイトを突き合わせておく**（後から気づいても原本がもう手元にない）。

対象は生コピー済みの3組（合計22.16GB）:
- 特許情報標準データ（15.tar.gz は商標見本のため除外＝コピー時と同じ条件）
- 公報高精度テキスト（本文）
- 補完データ

## 判定
- `OK` ........ 両側のSHA-256が一致
- `MISMATCH` .. サイズは同じでも中身が違う。**再コピー必須**
- `MISSING` ... コピー先に無い
- `EXTRA` ..... コピー先にだけある（原本に無い）

結果は `data/inventory/copy_verify.csv` に残す。1ファイルごとに追記フラッシュするので、
途中で電源が落ちても次回は続きから走る。
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import sys
import time
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "data" / "inventory" / "copy_verify.csv"

# (組名, 原本, コピー先, 除外ファイル名)
PAIRS: list[tuple[str, Path, Path, set[str]]] = [
    ("standard_data",
     Path(r"D:\【特許情報標準データ（日次・週次データ）】"),
     Path(r"E:\patent-master\raw\standard_data"),
     {"15.tar.gz"}),  # 商標見本63GB。コピー時に除外したので照合対象からも外す
    ("fulltext",
     Path(r"D:\【公報情報】\【公報高精度テキストデータ（特許・実用新案）】"),
     Path(r"E:\patent-master\raw\fulltext_src"),
     set()),
    ("supplement",
     Path(r"D:\【補完データ】"),
     Path(r"E:\patent-master\raw\supplement"),
     set()),
]

FIELDS = ["group", "rel_path", "status", "size_src", "size_dst", "sha256"]
CHUNK = 8 << 20  # 8MB。USB HDDはシークが高いので大きめに読む


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(CHUNK):
            h.update(chunk)
    return h.hexdigest()


def _files(root: Path, exclude: set[str]) -> dict[str, Path]:
    return {
        p.relative_to(root).as_posix(): p
        for p in root.rglob("*")
        if p.is_file() and p.name not in exclude
    }


def _load_done(out: Path) -> set[tuple[str, str]]:
    if not out.exists():
        return set()
    with out.open(encoding="utf-8", newline="") as fh:
        return {(r["group"], r["rel_path"]) for r in csv.DictReader(fh)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--group", help="1組だけ照合する（standard_data / fulltext / supplement）")
    args = ap.parse_args()

    pairs = [p for p in PAIRS if not args.group or p[0] == args.group]
    OUT.parent.mkdir(parents=True, exist_ok=True)
    done = _load_done(OUT)
    new = not OUT.exists()

    tally: dict[str, int] = {}
    t0 = time.time()
    done_bytes = 0

    with OUT.open("a", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS)
        if new:
            w.writeheader()

        for group, src_root, dst_root, exclude in pairs:
            if not src_root.exists():
                print(f"★原本が見つからない（HDD未接続?）: {src_root}")
                return 2
            if not dst_root.exists():
                print(f"★コピー先が見つからない（SSD未接続?）: {dst_root}")
                return 2

            src = _files(src_root, exclude)
            dst = _files(dst_root, exclude)
            total = sum(p.stat().st_size for p in src.values())
            print(f"\n[{group}] 原本 {len(src):,}件 / {total / 1e9:.2f}GB  "
                  f"コピー先 {len(dst):,}件", flush=True)

            for i, (rel, sp) in enumerate(sorted(src.items()), 1):
                if (group, rel) in done:
                    continue
                dp = dst.get(rel)
                if dp is None:
                    row = {"group": group, "rel_path": rel, "status": "MISSING",
                           "size_src": sp.stat().st_size, "size_dst": "", "sha256": ""}
                else:
                    hs, hd = sha256_of(sp), sha256_of(dp)
                    row = {
                        "group": group, "rel_path": rel,
                        "status": "OK" if hs == hd else "MISMATCH",
                        "size_src": sp.stat().st_size, "size_dst": dp.stat().st_size,
                        "sha256": hs,
                    }
                    done_bytes += sp.stat().st_size
                w.writerow(row)
                fh.flush()  # 電源断に備える
                tally[row["status"]] = tally.get(row["status"], 0) + 1

                if i % 20 == 0 or i == len(src):
                    el = time.time() - t0
                    rate = done_bytes / el / 1e6 if el else 0
                    print(f"  {i:,}/{len(src):,}  {done_bytes / 1e9:.2f}GB  "
                          f"{rate:,.0f}MB/s  {el:,.0f}s", flush=True)

            # 原本に無いのにコピー先にあるもの（コピー時の取り違え検知）
            for rel in sorted(set(dst) - set(src)):
                if (group, rel) in done:
                    continue
                w.writerow({"group": group, "rel_path": rel, "status": "EXTRA",
                            "size_src": "", "size_dst": dst[rel].stat().st_size, "sha256": ""})
                fh.flush()
                tally["EXTRA"] = tally.get("EXTRA", 0) + 1

    print("\n=== 照合結果 ===")
    for k in ("OK", "MISMATCH", "MISSING", "EXTRA"):
        if tally.get(k):
            print(f"  {k}: {tally[k]:,} 件")
    print(f"  → {OUT}")
    bad = tally.get("MISMATCH", 0) + tally.get("MISSING", 0)
    if bad:
        print(f"\n★{bad} 件が不一致／欠落。HDDを保管する前に再コピーすること")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
