"""標準データ最大ファイル `01/upd_pmab_gr_appl_case_biblog.tsv` の行構造を確かめる。

377,038,283行・展開30.5GB。**設計を誤ると377M行を読み直す**ことになるので、
実装前に「1パスで書けるのか、二段構えが要るのか」を実データで決める。

確かめること:
1. `article_id` の値の分布（＝どの行が出願人・発明者・優先権・指定国か）
2. 出願人の識別番号と**名前が同じ行にあるか**（別行なら対応番号での突合が要る）
3. `repeat_num` が出願内の連番か（＝我々の `seq` に使えるか）

gzはシークできないので**1回の通しで先頭N行だけ**見る（全部は読まない）。
"""
from __future__ import annotations

import argparse
import collections
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from patentpipe import tar_reader as tr  # noqa: E402

RAW = Path(r"E:\patent-master\raw\standard_data")
MEMBER = "01/upd_pmab_gr_appl_case_biblog.tsv"
OUT = Path(__file__).resolve().parents[1] / "data" / "inventory" / "pmab_gr_probe.json"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rows", type=int, default=400_000)
    args = ap.parse_args()

    arc = next(a for a in tr.list_archives(RAW) if a.name == "01.tar.gz")
    print(f"{arc.name} を1回通しで読み、{MEMBER} の先頭 {args.rows:,} 行を見る", flush=True)

    t0 = time.time()
    header: list[str] = []
    kinds: collections.Counter = collections.Counter()
    # article_id ごとに「値が入っている列」を数える（どの行に何が載るかを見る）
    filled: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    samples: dict[str, list[dict]] = collections.defaultdict(list)
    by_app: dict[str, list[dict]] = {}
    repeat_seen: dict[str, set] = collections.defaultdict(set)
    n = 0

    for mem, fh in tr.iter_selected(arc, [MEMBER]):
        for row in tr.iter_rows(fh):
            if not header:
                header = list(row)
            n += 1
            aid = (row.get("article_id") or "").strip()
            kinds[aid] += 1
            for k, v in row.items():
                if v and v.strip():
                    filled[aid][k] += 1
            if len(samples[aid]) < 2:
                samples[aid].append({k: v for k, v in row.items() if v and v.strip()})
            app = (row.get("app_num") or "").strip()
            if app and len(by_app) < 3 and (app in by_app or len(by_app) < 3):
                by_app.setdefault(app, [])
                if len(by_app[app]) < 12:
                    by_app[app].append({
                        "article_id": aid,
                        "repeat_num": row.get("repeat_num"),
                        **{k: v for k, v in row.items()
                           if v and v.strip() and k.startswith(("abaa", "abii", "abpp", "abds"))},
                    })
            repeat_seen[aid].add((row.get("repeat_num") or "").strip())
            if n >= args.rows:
                break
        break

    el = time.time() - t0
    print(f"読了 {n:,} 行 / {el:,.0f}s\n", flush=True)

    print("=== article_id の分布 ===")
    for aid, c in kinds.most_common():
        print(f"  {aid or '(空)':<6} {c:>9,} 行 ({c/n:5.1%})")

    print("\n=== article_id ごとに値が入る主な列 ===")
    for aid, _ in kinds.most_common(8):
        cols = [k for k, c in filled[aid].most_common()
                if c / kinds[aid] > 0.2 and k not in ("law_cd", "app_num", "article_id", "repeat_num")]
        print(f"  {aid or '(空)':<6} {', '.join(cols[:8]) or '(共通列のみ)'}")

    print("\n=== 出願単位の並び（先頭3出願）===")
    for app, rows in list(by_app.items())[:3]:
        print(f"  app_num={app}")
        for r in rows[:8]:
            extra = {k: v for k, v in r.items() if k not in ("article_id", "repeat_num")}
            print(f"    article_id={r['article_id']} repeat={r['repeat_num']} {extra}")

    OUT.write_text(json.dumps({
        "rows_sampled": n, "seconds": round(el, 1), "header": header,
        "article_id_counts": dict(kinds),
        "filled_columns": {k: dict(v) for k, v in filled.items()},
        "samples": {k: v for k, v in samples.items()},
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n→ {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
