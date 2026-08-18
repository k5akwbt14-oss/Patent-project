"""検索式を実データで試す（アプリに載せる前の手触り確認）。

    python scripts/try_query.py "富士フイルム NOT ビジネスイノベーション"
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from patentpipe import applicant_index as ai  # noqa: E402
from patentpipe import query as q  # noqa: E402
from patentpipe.config import Settings  # noqa: E402

DEFAULTS = [
    "富士フイルム",
    "富士フイルム NOT ビジネスイノベーション",
    "=富士フイルム",
    "富士フイルム*",
    "日東電工 OR nitto denko",
    "id:000005821",
    "住友化学 AND 園芸",
    "(日東電工 OR 日東電工ベースマテリアル) NOT 上海",
]


def main(argv: list[str]) -> int:
    st = Settings.load()
    t0 = time.time()
    idx = ai.load(st)
    print(f"索引 {idx.height:,} 名 / キー {idx.keys.height:,} 件 "
          f"（読み込み {time.time() - t0:.1f}s）\n")

    for expr in (argv or DEFAULTS):
        t0 = time.time()
        try:
            node = q.parse(expr)
            hit = idx.search(expr)
        except q.QueryError as e:
            print(f"『{expr}』 → 構文エラー: {e}\n")
            continue
        ms = (time.time() - t0) * 1000
        total = hit.get_column("n_apps").sum()
        print(f"『{expr}』")
        print(f"  解釈 {q.to_text(node)}")
        print(f"  {hit.height} 名 / 出願 {total:,} 件 / {ms:.0f}ms")
        for r in hit.head(6).iter_rows(named=True):
            print(f"    {r['n_apps']:>8,}  {r['applicant_name']}  "
                  f"[{r['applicant_id']}] {r['y0']}–{r['y1']}")
        print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
