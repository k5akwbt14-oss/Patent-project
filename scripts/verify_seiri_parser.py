"""整理標準化パーサをイメージ丸ごとに当て、`.ctg` カタログと件数突合する（P3）。

**受入判定は目視でやらない。** 各データディレクトリ同梱の `NNNN.ctg` は
36バイト固定長×レコード数のカタログで、行数がそのデータファイルの件数と一致する。
パーサの読めた件数がこれと合わなければ、取りこぼしか二重取りが起きている。

## あわせてスループットを測る
`docs/MASTER_PLAN.md` P4 は「再見積りは設計をやり直した後に出す。
現時点で十数時間と言い切る根拠はない」という状態。
ここで **1イメージあたりの実測（レコード数・秒・MB/s）** を残し、
1,691GB全体の見積りの土台にする。

## 使い方
    # 1本を全ファイル検証
    python scripts/verify_seiri_parser.py --master appm --fmt SGML --images 1
    # 規格違反イメージ2本を含めて確認
    python scripts/verify_seiri_parser.py --master appm --quirky
"""
from __future__ import annotations

import argparse
import csv
import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from patentpipe.config import load_field_map  # noqa: E402
from patentpipe.iso_reader import IsoImage  # noqa: E402
from patentpipe.parsers.seiri_iso import SeiriIsoParser, catalog_counts  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
INVENTORY = ROOT / "data" / "inventory" / "iso_contents.csv"
OUT_CSV = ROOT / "data" / "inventory" / "seiri_parser_check.csv"
OUT_TXT = ROOT / "data" / "inventory" / "seiri_parser_check.txt"

# 規格違反で pycdlib が素直に開けない2本（`docs/HDD_INVENTORY.md` §2）。
# 3段フォールバックで読めることは確認済みだが、**パースまで通るか**は別問題。
QUIRKY = ("P2015-34(01_01)20151125.ISO", "P2014-21(01_01)20150121.ISO")

FIELDS = ["iso_name", "master", "profile", "data_file", "catalog", "parsed",
          "diff", "status", "bytes", "seconds"]


def inventory_rows() -> list[dict]:
    with INVENTORY.open(encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def pick_images(master: str, fmt: str | None, n: int, quirky: bool) -> list[str]:
    rows = inventory_rows()
    if quirky:
        return [r["iso_path"] for r in rows
                if r["iso_name"] in QUIRKY and r["master"] == master]
    out: list[str] = []
    for r in rows:
        if r["master"] != master:
            continue
        if fmt and r["label_fmt"] != fmt:
            continue
        if r["iso_path"] not in out:
            out.append(r["iso_path"])
        if len(out) >= n:
            break
    return out


def member_sizes(iso_path: str, master: str) -> dict[str, int]:
    with IsoImage(iso_path) as iso:
        return {m.path: m.size for m in iso.members(master=master)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--master", default="appm")
    ap.add_argument("--fmt", choices=["SGML", "XML"], default=None)
    ap.add_argument("--images", type=int, default=1)
    ap.add_argument("--files", type=int, default=0, help="1イメージあたりの検証ファイル数（0=全部）")
    ap.add_argument("--quirky", action="store_true", help="規格違反イメージ2本を対象にする")
    args = ap.parse_args()

    parser = SeiriIsoParser(load_field_map())
    images = pick_images(args.master, args.fmt, args.images, args.quirky)
    if not images:
        print("対象イメージが見つかりません")
        return 2

    rows: list[dict] = []
    lines: list[str] = []
    grand_ok = grand_ng = 0
    grand_records = grand_bytes = 0
    grand_seconds = 0.0

    def emit(s: str = "") -> None:
        print(s, flush=True)
        lines.append(s)

    for iso in images:
        name = Path(iso).name
        emit(f"# {name}  master={args.master}")
        t0 = time.time()
        cat = catalog_counts(iso, args.master)
        sizes = member_sizes(iso, args.master)

        # ★カタログは2種類ある。
        #   contents/dataNNNN/NNNN.ctg … そのデータファイルの件数
        #   contents/main.ctg          … **イメージ全体**の件数（1レコード26バイト）
        #   main を個別ファイル用と誤認すると「1件も読めていない」に見える
        main_ctg = {k: v for k, v in cat.items() if k.rsplit("/", 1)[-1] == "main.ctg"}
        per_file = {k: v for k, v in cat.items() if k not in main_ctg}

        targets = sorted(per_file)
        if args.files:
            targets = targets[: args.files]
        want_stems = {t.rsplit(".", 1)[0] for t in targets}

        parsed: Counter = Counter()
        profiles: dict[str, str] = {}
        filled: Counter = Counter()
        n_seen = 0
        t_parse = time.time()
        for rec in parser.iter_records(iso, args.master):
            stem = rec.source.rsplit(".", 1)[0]
            if stem not in want_stems:
                continue
            parsed[stem] += 1
            profiles[stem] = rec.profile
            n_seen += 1
            for k, v in rec.fields.items():
                if v:
                    filled[k] += 1
            if rec.applicants:
                filled["applicants"] += 1
            if rec.ipc:
                filled["ipc"] += 1
        elapsed = time.time() - t_parse

        img_bytes = sum(sizes.get(t.rsplit(".", 1)[0] + ext, 0)
                        for t in targets for ext in (".sgm", ".xml"))
        ok = ng = 0
        for ctg in targets:
            stem = ctg.rsplit(".", 1)[0]
            expect, got = per_file[ctg], parsed.get(stem, 0)
            good = expect == got
            ok += good
            ng += (not good)
            rows.append({
                "iso_name": name, "master": args.master,
                "profile": profiles.get(stem, ""),
                "data_file": stem.rsplit("/", 1)[-1],
                "catalog": expect, "parsed": got, "diff": got - expect,
                "status": "OK" if good else "NG",
                "bytes": sizes.get(stem + ".sgm", 0) or sizes.get(stem + ".xml", 0),
                "seconds": "",
            })

        grand_ok += ok
        grand_ng += ng
        grand_records += n_seen
        grand_bytes += img_bytes
        grand_seconds += elapsed

        emit(f"  データファイル {len(targets)} 個 / レコード {n_seen:,} 件")
        emit(f"  カタログ突合（ファイル単位）: 一致 {ok} / 不一致 {ng}")

        # イメージ全体のカタログとも突合する（ファイル単位より強い検査。
        # 個々が合っていてもファイルを丸ごと1本読み落としていれば、ここで露見する）
        if main_ctg and not args.files:
            total_expect = sum(main_ctg.values())
            good = total_expect == n_seen
            grand_ok += good
            grand_ng += (not good)
            mark = "OK " if good else "★NG"
            emit(f"  カタログ突合（イメージ全体 main.ctg）: {mark} "
                 f"{total_expect:,} / 読めた {n_seen:,}"
                 + ("" if good else f"  差 {n_seen - total_expect:+,}"))
            rows.append({
                "iso_name": name, "master": args.master, "profile": "",
                "data_file": "(main.ctg = イメージ全体)",
                "catalog": total_expect, "parsed": n_seen,
                "diff": n_seen - total_expect,
                "status": "OK" if good else "NG", "bytes": "", "seconds": "",
            })
        if ng:
            for r in rows[-len(targets):]:
                if r["status"] == "NG":
                    emit(f"    ★NG {r['data_file']}: カタログ {r['catalog']} / "
                         f"読めた {r['parsed']}  差 {r['diff']:+}")
        if n_seen:
            rate = n_seen / elapsed if elapsed else 0
            mbps = img_bytes / 1e6 / elapsed if elapsed else 0
            emit(f"  所要 {elapsed:,.1f}s  {rate:,.0f} レコード/秒  {mbps:,.1f} MB/s"
                 f"  （読んだ量 {img_bytes / 1e9:.2f}GB）")
            emit("  充足率: " + " / ".join(
                f"{k}={filled[k] / n_seen:.0%}" for k in
                ("application_number", "publication_number", "registration_number",
                 "applicants", "ipc") if k in filled))
        emit(f"  イメージ全体の所要 {time.time() - t0:,.1f}s")
        emit("")

    emit("=" * 60)
    emit(f"突合結果: 一致 {grand_ok} / 不一致 {grand_ng}")
    if grand_seconds:
        mbps = grand_bytes / 1e6 / grand_seconds
        emit(f"実測スループット: {grand_records:,} レコード / "
             f"{grand_bytes / 1e9:.2f}GB / {grand_seconds:,.1f}s  = {mbps:,.1f} MB/s")
        # 1,691.7GB を1プロセスで通した場合の粗い目安（P4の再見積りの土台）
        hours = 1691.7 * 1000 / mbps / 3600 if mbps else 0
        emit(f"→ 整理標準化 1,691.7GB を1プロセスで舐めると **約 {hours:,.0f} 時間**"
             f"（並列化とパーティション書き込みは別途）")

    OUT_TXT.write_text("\n".join(lines), encoding="utf-8")
    with OUT_CSV.open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)
    print(f"→ {OUT_TXT}\n→ {OUT_CSV}")
    return 1 if grand_ng else 0


if __name__ == "__main__":
    sys.exit(main())
