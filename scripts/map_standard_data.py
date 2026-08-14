"""特許情報標準データ 16本のtarballに何が入っているかを実測する（P1の前提）。

## なぜ要るか
`docs/MASTER_PLAN.md` は「`02`＝出願人・代理人」と書いていたが、**実際に開いたら
意匠(yonpo_code=3)・商標(=4)の案件データ**だった。項目名からの推測で書かれた記述が
他にも混ざっている可能性がある。パーサを書く前に、**現物のファイル名と行数で地図を作る**。

これは `docs/JPO_ACCESS.md` の教訓（項目名だけで中身を判断しない）の繰り返しを防ぐため。

## やること
各tarballのメンバー名・サイズと、TSVの1行目（＝列名）を記録する。
先頭データ行の `yonpo_code` も拾い、四法のどれかを判定する（列がある場合のみ）。
中身は展開せず、ヘッダ数行だけ読む。

結果 → `data/inventory/standard_data_map.csv`
"""
from __future__ import annotations

import csv
import sys
import tarfile
import time
from pathlib import Path

RAW = Path(r"E:\patent-master\raw\standard_data\【出願マスタ・出願マスタ（20260228版）】\Daily_Update_To_20260228")
OUT = Path(__file__).resolve().parents[1] / "data" / "inventory" / "standard_data_map.csv"

LAW = {"1": "特許", "2": "実用新案", "3": "意匠", "4": "商標"}
FIELDS = ["tarball", "member", "size_mb", "columns", "yonpo_first_row", "column_count"]


def probe(tar_path: Path) -> list[dict]:
    rows: list[dict] = []
    # ストリーム読み。全メンバーを1回通しで舐める（gzはシークできない）
    with tarfile.open(tar_path, "r|gz") as t:
        for m in t:
            if not m.isfile():
                continue
            fh = t.extractfile(m)
            header = fh.readline().decode("utf-8", "replace").rstrip("\r\n")
            first = fh.readline().decode("utf-8", "replace").rstrip("\r\n")
            cols = header.split("\t")
            yonpo = ""
            if cols and cols[0] == "yonpo_code" and first:
                code = first.split("\t")[0]
                yonpo = LAW.get(code, code)
            rows.append({
                "tarball": tar_path.name,
                "member": m.name,
                "size_mb": round(m.size / 1e6, 1),
                "columns": header[:2000],
                "yonpo_first_row": yonpo,
                "column_count": len(cols),
            })
    return rows


def main() -> int:
    if not RAW.exists():
        print(f"SSDが見つからない: {RAW}")
        return 2

    tars = sorted(RAW.glob("*.tar.gz"))
    print(f"tarball {len(tars)} 本を調べる", flush=True)

    OUT.parent.mkdir(parents=True, exist_ok=True)
    all_rows: list[dict] = []
    t0 = time.time()
    for i, p in enumerate(tars, 1):
        try:
            rows = probe(p)
        except Exception as e:  # noqa: BLE001 - 1本壊れていても他を捨てない
            print(f"  [{i}/{len(tars)}] {p.name}: 失敗 {e!r}", flush=True)
            continue
        all_rows.extend(rows)
        laws = sorted({r["yonpo_first_row"] for r in rows if r["yonpo_first_row"]})
        print(f"  [{i}/{len(tars)}] {p.name}: {len(rows):2d}ファイル"
              f"{'  四法=' + '/'.join(laws) if laws else ''}"
              f"  ({time.time() - t0:,.0f}s)", flush=True)

    with OUT.open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(all_rows)
    print(f"\n{len(all_rows)} ファイル → {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
