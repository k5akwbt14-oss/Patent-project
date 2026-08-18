"""検索式 → 横持ちフレームの構築時間を実測する。

アプリの体感を決めるのはここ。「式を打ち直すたびに何分待つか」が分からないと、
索引をどこまで持つか・キャッシュが要るかを決められない。

    python scripts/probe_frame_build.py "富士フイルム -ビジネスイノベーション" "日東電工"
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from patentpipe import applicant_index as ai  # noqa: E402
from patentpipe import views  # noqa: E402
from patentpipe.config import Settings  # noqa: E402


def main(argv: list[str]) -> int:
    exprs = argv or ["富士フイルム -ビジネスイノベーション", "日東電工", "住友化学 -園芸"]
    st = Settings.load()
    idx = ai.load(st)

    pairs: list[tuple[str, str]] = []
    names: dict[str, str] = {}
    for k, expr in enumerate(exprs, start=1):
        sid = f"q{k}"
        hit = idx.search(expr)
        names[sid] = expr
        pairs += [(n, sid) for n in hit.get_column("applicant_name").to_list()]
        print(f"q{k} 『{expr}』 → {hit.height} 名 / 出願 {hit.get_column('n_apps').sum():,}")

    t0 = time.time()
    frame = views.build_company_frame_for_names(st, pairs, names)
    dt = time.time() - t0
    print(f"\nフレーム {frame.height:,} 行 × {frame.width} 列 / {dt:.1f}s")
    print(frame.select("company_id", "company_name", "application_number",
                       "application_year", "ipc_primary", "applicant_count",
                       "is_joint").head(5))
    print(frame.group_by("company_id").len().sort("company_id"))
    nulls = {c: frame.get_column(c).null_count() for c in frame.columns}
    print("null件数:", {k: v for k, v in nulls.items() if v})
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
