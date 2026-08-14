"""`pmab_gr` の同一出願の行が連続しているかを大きめの標本で確かめる。

## なぜ確かめ直すか
先に3出願だけ見て「app_num でソート済み・同一出願は隣接」と判断し、
`docs/STANDARD_DATA_DESIGN.md` に「1パスで書ける」と書いた。
しかし独立調査が「出願の8.7%が分断、最大226万行にまたがる」と報告した。

**もし分断があるなら、逐次グループ化は8.7%の出願の行を取りこぼす**
（app_num が変わった時点で確定して吐くため、後から同じ app_num が再登場しても
 別の出願として扱われ、出願人が欠けたり seq が重複したりする）。

3件と数百万行では標本の重みが違う。**大きい方で決める。**
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from patentpipe import tar_reader as tr  # noqa: E402

RAW = Path(r"E:\patent-master\raw\standard_data")
MEMBER = "01/upd_pmab_gr_appl_case_biblog.tsv"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rows", type=int, default=4_000_000)
    args = ap.parse_args()

    arc = next(a for a in tr.list_archives(RAW) if a.name == "01.tar.gz")
    print(f"{MEMBER} の先頭 {args.rows:,} 行で連続性を検査", flush=True)

    t0 = time.time()
    first_seen: dict[str, int] = {}
    last_seen: dict[str, int] = {}
    closed: set[str] = set()      # 一度離れた後に再登場した出願
    prev = None
    n = 0
    monotonic_breaks = 0

    for mem, fh in tr.iter_selected(arc, [MEMBER]):
        for row in tr.iter_rows(fh):
            app = (row.get("app_num") or "").strip()
            if not app:
                continue
            n += 1
            if prev is not None and app != prev:
                # 直前と違う出願になった → 直前の出願は「閉じた」とみなす
                if app in first_seen:
                    closed.add(app)          # 再登場＝分断
                if prev.isdigit() and app.isdigit() and int(app) < int(prev):
                    monotonic_breaks += 1
            first_seen.setdefault(app, n)
            last_seen[app] = n
            prev = app
            if n >= args.rows:
                break
        break

    el = time.time() - t0
    apps = len(first_seen)
    spans = [last_seen[a] - first_seen[a] + 1 for a in closed]
    print(f"\n読了 {n:,} 行 / {apps:,} 出願 / {el:,.0f}s\n")
    print(f"分断された出願（一度離れて再登場）: {len(closed):,} 件"
          f" = 全出願の {len(closed)/apps:.2%}")
    if spans:
        spans.sort()
        print(f"  分断の幅（先頭〜末尾の行数）: 中央値 {spans[len(spans)//2]:,} / "
              f"最大 {spans[-1]:,}")
    print(f"app_num が減少した箇所（＝ソートされていない）: {monotonic_breaks:,}")

    print("\n=== 判定 ===")
    if closed:
        print("★逐次グループ化（app_num が変わったら確定）は使えない。")
        print("  分断された出願の行を取りこぼす。記事別に振り分けてから結合する二段構えが要る。")
        return 1
    print("同一出願の行は連続している。逐次グループ化で足りる。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
