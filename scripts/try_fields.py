"""分野の提案を実データで見る（キャッシュ済みの指標ではなくフレームから作る）。

    set PATENTPIPE_SETTINGS=config\\settings.real.yaml
    python scripts/try_fields.py "id:000005821"
    python scripts/try_fields.py --codes        # 出てくるサブクラスの一覧だけ（命名作業用）
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import polars as pl  # noqa: E402

from patentpipe import fields_suggest as fs  # noqa: E402
from patentpipe import views, webapp  # noqa: E402
from patentpipe.config import Settings  # noqa: E402

DEFAULT = ["[富士フイルム] 富士フイルム -ビジネスイノベーション", "[日東電工] 日東電工",
           "[住友化学] =住友化学", "[東レ] 東レ -エンジニアリング", "[三井化学] 三井化学"]


def main(argv: list[str]) -> int:
    codes_only = "--codes" in argv
    lines = [a for a in argv if not a.startswith("--")] or DEFAULT
    st = Settings.load()
    webapp._STATE.update(webapp._load())
    series = [s for s in webapp.resolve(lines, suggest=False) if s.names]
    t0 = time.time()
    frame = views.build_company_frame_for_names(
        st, [(n, s.sid) for s in series for n in s.names],
        {s.sid: s.label for s in series})
    print(f"フレーム {frame.height:,} 行 / {time.time() - t0:.1f}s")

    cov = fs.coverage(frame)
    print(f"分類あり {cov['classified']:,} / {cov['rows']:,} "
          f"({cov['share']:.1%}) ・ 出願年 {cov['y0']}–{cov['y1']}\n")

    cand = fs.suggest(frame, top=40 if codes_only else fs.TOP_N)
    if codes_only:
        for r in cand.iter_rows(named=True):
            print(f"  {r['code']}: \"\"   # {r['n']:>7,}件  {r['examples'][:60]}")
        return 0

    for r in cand.iter_rows(named=True):
        tech = f"  〔{r['tech']}〕" if r["tech"] else ""
        print(f"■ {r['name']}  {r['code']}{tech}   "
              f"{r['n']:,}件 ({r['share']:.1%}) / {r['n_companies']}社")
        print(f"    {r['companies']}")
        print(f"    例: {r['examples'][:110]}")
    print()

    # 選んだ分野で絞れることの確認
    from patentpipe.analyze import apply_field_filter
    labels = dict(zip(cand.get_column("code"), cand.get_column("name")))
    top2 = cand.get_column("code").to_list()[:2]
    fld = fs.field_from_codes(top2, labels)
    print(fs.yaml_snippet(top2, "（ここに事業セグメント名）", labels))
    print()
    sub = apply_field_filter(frame, fld, "primary")
    print(f"『{fld.name}』で絞ると {sub.height:,} 行 "
          f"({sub.height / max(frame.height, 1):.1%})")
    print(sub.group_by("company_name").len().sort("len", descending=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
