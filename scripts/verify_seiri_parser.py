"""整理標準化パーサを実イメージに当て、`.ctg` カタログと件数突合する（P3の受入テスト）。

**受入判定は目視でやらない。** 各データディレクトリに同梱の `NNNN.ctg` は
36バイト固定長×レコード数のカタログで、行数がそのデータファイルの件数と一致する。
パーサが読めた件数がこれと合わなければ、取りこぼしか二重取りが起きている。

使い方:
    python scripts/verify_seiri_parser.py --master appm --images 1
    python scripts/verify_seiri_parser.py --master appealm --images 2
"""
from __future__ import annotations

import argparse
import csv
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from patentpipe.config import load_field_map  # noqa: E402
from patentpipe.parsers.seiri_iso import (  # noqa: E402
    SeiriIsoParser,
    catalog_counts,
)

INVENTORY = Path(__file__).resolve().parents[1] / "data" / "inventory" / "iso_contents.csv"
OUT = Path(__file__).resolve().parents[1] / "data" / "inventory" / "seiri_parser_check.txt"


def pick_images(master: str, fmt: str | None, n: int) -> list[str]:
    seen: list[str] = []
    with INVENTORY.open(encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            if r["master"] != master:
                continue
            if fmt and r["label_fmt"] != fmt:
                continue
            if r["iso_path"] not in seen:
                seen.append(r["iso_path"])
            if len(seen) >= n:
                break
    return seen


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--master", default="appm")
    ap.add_argument("--fmt", choices=["SGML", "XML"], default=None)
    ap.add_argument("--images", type=int, default=1, help="検証するイメージ本数")
    ap.add_argument("--files", type=int, default=3, help="1イメージあたり検証するデータファイル数")
    args = ap.parse_args()

    parser = SeiriIsoParser(load_field_map())
    lines: list[str] = []

    def emit(s: str = "") -> None:
        print(s, flush=True)
        lines.append(s)

    total_ok = total_ng = 0
    for iso in pick_images(args.master, args.fmt, args.images):
        emit(f"# {Path(iso).name}  master={args.master}")
        cat = catalog_counts(iso, args.master)
        # .ctg → 同じディレクトリのデータファイル（拡張子違い）
        targets = sorted(cat)[: args.files]

        parsed: Counter = Counter()
        filled: Counter = Counter()
        want = {t.rsplit(".", 1)[0] for t in targets}
        n_seen = 0
        for rec in parser.iter_records(iso, args.master):
            stem = rec.source.rsplit(".", 1)[0]
            if stem not in want:
                continue
            parsed[stem] += 1
            n_seen += 1
            for k, v in rec.fields.items():
                if v:
                    filled[k] += 1
            if rec.applicants:
                filled["applicants"] += 1
            if rec.ipc:
                filled["ipc"] += 1

        emit("")
        emit("## カタログ(.ctg)との件数突合")
        for ctg in targets:
            stem = ctg.rsplit(".", 1)[0]
            expect = cat[ctg]
            got = parsed.get(stem, 0)
            ok = expect == got
            total_ok += ok
            total_ng += (not ok)
            mark = "OK " if ok else "★NG"
            emit(f"  {mark} {stem.rsplit('/', 1)[-1]:<10} カタログ {expect:>5} / 読めた {got:>5}"
                 + ("" if ok else f"   差 {got - expect:+}"))

        if n_seen:
            emit("")
            emit(f"## 項目の充足率（{n_seen}レコード）")
            for k, c in filled.most_common():
                emit(f"  {k:<26} {c:>6}  {c / n_seen:6.1%}")
        emit("")

    emit(f"=== 突合結果: 一致 {total_ok} / 不一致 {total_ng} ===")
    OUT.write_text("\n".join(lines), encoding="utf-8")
    print(f"→ {OUT}")
    return 1 if total_ng else 0


if __name__ == "__main__":
    sys.exit(main())
