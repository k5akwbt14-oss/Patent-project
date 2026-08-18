"""列数が揃わない行の原因を特定する。

`verify_standard_data.py` が 21.5億行中 1,081行の列数ズレを検出した。
**壊れているのか、それとも自由記述にタブや改行が入っているだけなのか**で
対処がまったく違う:

- 途中で切れている → 再コピーが必要（原本の問題）
- タブ混入        → 列がずれる。区切りの扱いを決める必要がある
- 改行混入        → 1レコードが2行に割れる。行単位で読むと破綻する

実物を数行見て判断する。
"""
from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from patentpipe import tar_reader as tr  # noqa: E402

RAW = Path(r"E:\patent-master\raw\standard_data")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tarball", default="08.tar.gz")
    ap.add_argument("--member", default="08/upd_non_p_bib.tsv")
    ap.add_argument("--show", type=int, default=3)
    args = ap.parse_args()

    arc = next(a for a in tr.list_archives(RAW) if a.name == args.tarball)
    shown = 0
    header: list[str] = []
    counts: dict[int, int] = {}

    with tr.open_member(arc, args.member) as fh:
        for i, line in enumerate(tr._decoded_lines(fh)):
            row = line.rstrip("\r").split("\t")
            if i == 0:
                header = row
                print(f"ヘッダ {len(header)} 列: {header}\n")
                continue
            if len(row) == len(header):
                continue
            counts[len(row)] = counts.get(len(row), 0) + 1
            if shown < args.show:
                shown += 1
                print(f"--- 異常行 {shown}（行番号 {i}、{len(row)} 列）---")
                for name, val in zip(header, row):
                    if val.strip():
                        print(f"    {name:<28} {val[:70]}")
                if len(row) > len(header):
                    print(f"    ★余った列: {row[len(header):][:4]}")
                else:
                    print(f"    ★足りない列: {header[len(row):]}")
                print()
            if shown >= args.show and len(counts) >= 3:
                break

    print("列数の分布（正常 = ヘッダと同数）:")
    for k in sorted(counts):
        print(f"  {k} 列: {counts[k]:,} 行")
    return 0


if __name__ == "__main__":
    sys.exit(main())
