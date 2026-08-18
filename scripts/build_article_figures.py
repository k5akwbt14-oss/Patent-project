"""記事用の図版を作る（入稿品質: PNG 300dpi + SVG + 対応CSV）。

    set PATENTPIPE_SETTINGS=config\\settings.real.yaml
    python scripts/build_article_figures.py                 # 既定(グループ含む)で全図
    python scripts/build_article_figures.py --only G1 G5    # 図を選ぶ
    python scripts/build_article_figures.py --scope solo    # 単体のみ
    python scripts/build_article_figures.py --rebuild       # フレームを作り直す(60-90秒)
    python scripts/build_article_figures.py --unmapped      # 対応表を育てる材料を出す

出力: output/article/<slug>/{figures,csv}/ と index.html
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from patentpipe.article import build as ab  # noqa: E402
from patentpipe.article.context import NITTO_DENKO  # noqa: E402

ARTICLES = {"nitto-denko": NITTO_DENKO}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--article", default="nitto-denko", choices=sorted(ARTICLES))
    ap.add_argument("--scope", default="group", choices=["group", "solo"],
                    help="出願人の範囲。group=グループ会社を含む（既定）")
    ap.add_argument("--only", nargs="+", metavar="G1",
                    help="作る図を指定（例 --only G1 G2 G5）")
    ap.add_argument("--rebuild", action="store_true", help="フレームを作り直す")
    ap.add_argument("--unmapped", action="store_true",
                    help="対応表に無いサブクラスを件数順に出して終わる")
    a = ap.parse_args(argv)

    cfg = ARTICLES[a.article]
    if a.unmapped:
        ab.report_unmapped(cfg, scope=a.scope)
        return 0
    ab.build(cfg, scope=a.scope, only=a.only, rebuild=a.rebuild)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
