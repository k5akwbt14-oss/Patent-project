"""グループ会社の提案を実データで見る。

    python scripts/try_group.py "=パナソニック" "トヨタ自動車" "id:000003964"
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from patentpipe import applicant_index as ai  # noqa: E402
from patentpipe.config import Settings  # noqa: E402

DEFAULTS = ["=パナソニック", "=トヨタ自動車", "=日東電工", "=富士フイルム",
            "=ソニー", "=東レ", "=信越化学工業"]


def main(argv: list[str]) -> int:
    idx = ai.load(Settings.load())
    for expr in (argv or DEFAULTS):
        t0 = time.time()
        hit = idx.search(expr)
        names = hit.get_column("applicant_name").to_list()
        cand = idx.group_candidates(names)
        ms = (time.time() - t0) * 1000
        print(f"『{expr}』 当たり {len(names)}名 → 候補 {cand.height}名 ({ms:.0f}ms)")
        for n in names[:3]:
            print(f"    ● {n}")
        for r in cand.iter_rows(named=True):
            print(f"    ○ {r['n_apps']:>8,}  {r['applicant_name']}"
                  f"   〔{r['reason']}〕")
        print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
