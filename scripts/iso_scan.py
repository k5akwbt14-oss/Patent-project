"""整理標準化イメージ 全1,135本の収録マスタを棚卸しする（P0）。

各イメージはマウントせずディレクトリ構造だけを読む（実データは読まないので1本あたり一瞬）。
`/patent/<master>/contents/dataNNNN/NNNN.<ext>` の <master> がそのイメージの収録内容。
結果を data/inventory/iso_contents.csv に書き出す。

読み取りは `patentpipe.iso_reader` の3段フォールバックを使う。
規格違反のイメージが2本あり、素の pycdlib だけだと**黙って2本欠けた棚卸し**になる
（しかもそれが「週次通番の欠番」として目録に誤って現れる）。
失敗は標準出力に流すだけでなく **CSVに残す**こと。HDDを保管した後では追跡不能になる。
"""
from __future__ import annotations

import argparse
import csv
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from patentpipe.iso_reader import IsoImage, iter_images  # noqa: E402

ROOT = Path(r"D:\【整理標準化データ】\【特許整理標準化XML・SGMLデータ】\整理標準化データ特2002-2019")
OUT = Path(__file__).resolve().parents[1] / "data" / "inventory" / "iso_contents.csv"
FAIL_OUT = Path(__file__).resolve().parents[1] / "data" / "inventory" / "iso_unreadable.csv"
NAME_RE = re.compile(r"^(?P<kind>[A-Z])(?P<year>\d{4})-(?P<seq>\d+)\((?P<vol>[^)]*)\)(?P<date>\d{8})(?P<fmt>-XML)?\.(ISO|BIN)$", re.I)


def scan_one(path: Path) -> list[dict]:
    """1本のイメージを開き、収録マスタごとに (ファイル数, バイト数, 拡張子) を返す。"""
    with IsoImage(path) as iso:
        agg: dict[str, dict] = {}
        for mem in iso.backend.members():
            master = mem.master or "(root)"
            a = agg.setdefault(master, {"files": 0, "bytes": 0, "exts": set()})
            a["files"] += 1
            a["bytes"] += max(mem.size, 0)
            if mem.ext:
                a["exts"].add(mem.ext)
        opened_by = iso.note
        m = NAME_RE.match(path.name)
        meta = {
            "iso_year": int(m.group("year")) if m else None,
            "seq": int(m.group("seq")) if m else None,
            "vol": m.group("vol") if m else "",
            "issue_date": m.group("date") if m else "",
            "label_fmt": ("XML" if m and m.group("fmt") else "SGML") if m else "",
        }
        rows = []
        for master, a in sorted(agg.items()):
            rows.append(
                {
                    "iso_path": str(path),
                    "iso_name": path.name,
                    "folder_year": path.parent.name,
                    **meta,
                    "master": master,
                    "files": a["files"],
                    "bytes": a["bytes"],
                    "exts": "|".join(sorted(e for e in a["exts"] if e)),
                    "opened_by": opened_by,
                }
            )
        return rows


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0, help="先頭N本だけ（0=全件）")
    args = ap.parse_args()

    isos = list(iter_images(ROOT))  # ★.ISO だけでなく .BIN も拾う
    if args.limit:
        isos = isos[: args.limit]
    print(f"scanning {len(isos):,} images...", flush=True)

    OUT.parent.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    rows: list[dict] = []
    failed: list[tuple[str, str]] = []
    for i, p in enumerate(isos, 1):
        try:
            rows.extend(scan_one(p))
        except Exception as e:  # noqa: BLE001 - 1本壊れていても全体を止めない
            failed.append((p.name, repr(e)))
        if i % 50 == 0 or i == len(isos):
            el = time.time() - t0
            eta = el / i * (len(isos) - i)
            print(f"  {i:,}/{len(isos):,}  {el:,.0f}s elapsed  ETA {eta:,.0f}s", flush=True)

    fields = ["iso_path", "iso_name", "folder_year", "iso_year", "seq", "vol", "issue_date",
              "label_fmt", "master", "files", "bytes", "exts", "opened_by"]
    with OUT.open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)
    print(f"wrote {OUT}  rows={len(rows):,}")

    # 開き方の内訳（2段目・3段目を要したイメージが何本あったかを必ず残す）
    by_note: dict[str, int] = {}
    for r in rows:
        key = r["opened_by"].split("(")[0]
        by_note[key] = by_note.get(key, 0) + 1
    seen: dict[str, set] = {}
    for r in rows:
        seen.setdefault(r["opened_by"].split("(")[0], set()).add(r["iso_name"])
    print("開き方の内訳: " + ", ".join(f"{k}={len(v)}本" for k, v in sorted(seen.items())))

    # 失敗は必ずファイルに落とす（標準出力だけだと保管後に追跡できない）
    with FAIL_OUT.open("w", encoding="utf-8", newline="") as fh:
        w2 = csv.DictWriter(fh, fieldnames=["iso_name", "error"])
        w2.writeheader()
        for name, err in failed:
            w2.writerow({"iso_name": name, "error": err})
    if failed:
        print(f"読めなかった {len(failed)} 本 → {FAIL_OUT}")
        for name, err in failed[:20]:
            print(f"  {name}: {err}")
    else:
        print(f"読めなかったイメージ: なし（{FAIL_OUT} は空）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
