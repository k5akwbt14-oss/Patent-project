"""整理標準化パーサのどこで時間を使っているかを測る。

## なぜ測るか
実測 4.8〜5.0 MB/s。整理標準化 1,691.7GB を1プロセスで舐めると **93〜98時間**。
同じ機械で標準データ(TSV)は 170MB/s 出ているので、**34倍の差はディスクではなく処理側**。

ここを推測で直すと外す。`cProfile` で上位を見てから手を入れる。

    python scripts/profile_seiri_parser.py --top 25
"""
from __future__ import annotations

import argparse
import cProfile
import csv
import io
import pstats
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from patentpipe.config import load_field_map  # noqa: E402
from patentpipe.iso_reader import IsoImage  # noqa: E402
from patentpipe.parsers.seiri_iso import SeiriIsoParser  # noqa: E402

INVENTORY = Path(__file__).resolve().parents[1] / "data" / "inventory" / "iso_contents.csv"


def load_one_file(master: str, fmt: str) -> tuple[bytes, object, str]:
    """1データファイルぶんの生バイトを取ってくる（ISOのI/Oを計測から外すため）。"""
    with INVENTORY.open(encoding="utf-8") as fh:
        iso = next(r["iso_path"] for r in csv.DictReader(fh)
                   if r["master"] == master and r["label_fmt"] == fmt)
    with IsoImage(iso) as img:
        mem = sorted([m for m in img.members(master=master)
                      if m.ext in ("sgm", "xml")], key=lambda m: m.path)[0]
        with img.open_member(mem) as fh:
            raw = fh.read()
    return raw, mem, Path(iso).name


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--master", default="appm")
    ap.add_argument("--fmt", default="SGML", choices=["SGML", "XML"])
    ap.add_argument("--top", type=int, default=25)
    args = ap.parse_args()

    raw, mem, iso_name = load_one_file(args.master, args.fmt)
    parser = SeiriIsoParser(load_field_map())
    profile = {"sgm": "sgml", "xml": "xml"}[mem.ext]
    pcfg = parser.profiles_for(args.master)[profile]

    print(f"{iso_name}  {mem.path}  {len(raw) / 1e6:.1f}MB  profile={profile}")

    # まず素の時間（プロファイラのオーバーヘッド無し）
    t0 = time.perf_counter()
    n = sum(1 for _ in parser._parse_bytes(raw, pcfg, profile, mem))
    plain = time.perf_counter() - t0
    print(f"実時間: {plain:.2f}s  {n:,}レコード  "
          f"{len(raw) / 1e6 / plain:.1f} MB/s  {n / plain:,.0f} レコード/秒")

    # 参考: XMLを組み立てるだけ（＝抽出処理を除いた下限）
    from lxml import etree
    from patentpipe.parsers.seiri_iso import wrap_records
    t0 = time.perf_counter()
    ctx = etree.iterparse(io.BytesIO(wrap_records(raw, parser.encoding)),
                          events=("end",), recover=True, huge_tree=True)
    cnt = 0
    for _e, el in ctx:
        if etree.QName(el).localname == pcfg["record_tag"]:
            cnt += 1
            el.clear()
    bare = time.perf_counter() - t0
    print(f"パースのみ(抽出なし): {bare:.2f}s  {len(raw) / 1e6 / bare:.1f} MB/s")
    print(f"→ 抽出処理が占める割合: {(plain - bare) / plain:.0%}\n")

    prof = cProfile.Profile()
    prof.enable()
    for _ in parser._parse_bytes(raw, pcfg, profile, mem):
        pass
    prof.disable()
    stats = pstats.Stats(prof)
    stats.sort_stats("tottime").print_stats(args.top)
    return 0


if __name__ == "__main__":
    sys.exit(main())
