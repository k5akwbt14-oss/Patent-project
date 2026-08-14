"""特許情報標準データ（tar.gz）の健全性を機械的に確かめる（P3）。

## 整理標準化と違い、件数の正解表が無い
ISO側には `.ctg` カタログがあり件数突合ができる。標準データのTSVには相当物が無いので、
**構造の不変条件**で代替する。壊れ方の実害が大きい順に:

1. **列数が揃わない行** … 途中で切れた／タブや改行がデータに混入した証拠。
   `csv.DictReader` はこれを黙って None で埋めるので**気づけない**。生の列数で見る
2. **四法コードが想定外の値** … 列がずれている可能性。1/2/3/4 以外が出たら疑う
3. **行数** … 正解は無いが、**基準として記録**する。
   2026-03以降の週次差分を足したときに、増減が説明できるかの土台になる

## 実行コスト
展開後で約175GB。全部舐めると1時間前後かかるので、既定は小さいものだけ。
`--all` で全15本。バックグラウンド実行を想定。

出力: `data/inventory/standard_data_verify.csv`
"""
from __future__ import annotations

import argparse
import csv
import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from patentpipe import tar_reader as tr  # noqa: E402

RAW = Path(r"E:\patent-master\raw\standard_data")
OUT = Path(__file__).resolve().parents[1] / "data" / "inventory" / "standard_data_verify.csv"

# 四法コード。標準データの先頭列（law_cd / yonpo_code）に入る想定値
LAW_OK = {"1", "2", "3", "4"}

# 既定で見る小さめのtarball（通しの動作確認用）
SMALL = ("03.tar.gz", "10.tar.gz", "11.tar.gz", "16.tar.gz", "09.tar.gz")

FIELDS = ["tarball", "member", "columns", "rows", "ragged", "law_column",
          "law_values", "bad_law_rows", "seconds", "status"]


def check_member(fh, name: str) -> dict:
    """1つのTSVを舐めて、列数のズレと四法コードの異常を数える。"""
    rows = ragged = bad_law = 0
    header: list[str] = []
    law_idx = -1
    laws: Counter = Counter()

    # ★クォート解釈は必ず無効（tar_reader._reader と同じ理由。既定だと16%消える）
    reader = tr._reader(tr._decoded_lines(fh))
    for i, row in enumerate(reader):
        if i == 0:
            header = row
            if header and header[0] in ("law_cd", "yonpo_code"):
                law_idx = 0
            continue
        rows += 1
        if len(row) != len(header):
            ragged += 1
        if law_idx >= 0 and law_idx < len(row):
            v = row[law_idx].strip()
            laws[v] += 1
            if v not in LAW_OK:
                bad_law += 1

    return {
        "member": name,
        "columns": len(header),
        "rows": rows,
        "ragged": ragged,
        "law_column": header[0] if law_idx >= 0 else "",
        "law_values": "|".join(f"{k}:{v}" for k, v in sorted(laws.items())[:8]),
        "bad_law_rows": bad_law,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--all", action="store_true", help="全15本（約175GB・1時間前後）")
    ap.add_argument("--tarball", action="append", help="対象を明示（複数可）")
    args = ap.parse_args()

    archives = tr.list_archives(RAW)
    if not archives:
        print(f"tar.gz が見つかりません: {RAW}")
        return 2
    if args.tarball:
        archives = [a for a in archives if a.name in set(args.tarball)]
    elif not args.all:
        archives = [a for a in archives if a.name in SMALL]

    print(f"対象 {len(archives)} 本", flush=True)
    out_rows: list[dict] = []
    bad_total = 0
    t_all = time.time()

    for i, arc in enumerate(archives, 1):
        print(f"[{i}/{len(archives)}] {arc.name}", flush=True)
        for mem, fh in tr.iter_selected(arc, lambda m: m.ext == "tsv"):
            t0 = time.time()
            res = check_member(fh, mem.name)
            res["tarball"] = arc.name
            res["seconds"] = round(time.time() - t0, 1)
            bad = res["ragged"] + res["bad_law_rows"]
            res["status"] = "OK" if bad == 0 else "NG"
            bad_total += bad
            out_rows.append(res)
            mark = "  " if bad == 0 else "★"
            print(f"  {mark}{mem.stem:<44} {res['rows']:>12,}行 "
                  f"列{res['columns']:>3}  列数ズレ{res['ragged']:>4}  "
                  f"四法異常{res['bad_law_rows']:>4}  {res['seconds']:>6.1f}s", flush=True)

    OUT.parent.mkdir(parents=True, exist_ok=True)
    with OUT.open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(out_rows)

    total_rows = sum(r["rows"] for r in out_rows)
    print(f"\n{len(out_rows)} ファイル / {total_rows:,} 行 / "
          f"{time.time() - t_all:,.0f}s")
    print(f"異常（列数ズレ＋四法コード異常）: {bad_total:,} 行")
    print(f"→ {OUT}")
    return 1 if bad_total else 0


if __name__ == "__main__":
    sys.exit(main())
