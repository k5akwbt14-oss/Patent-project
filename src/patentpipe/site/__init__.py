"""静的サイトの生成（LLM不使用・テンプレート＋実データ）。

`content/articles/*.md`（人が書く本文）と `output/article/<slug>/`（機械が作る図とCSV）を
組んで `site/` を吐く。Cloudflare Pages にそのまま置ける素のHTML/CSSだけを出す。

## 憲法との対応
- **本番でLLMを叩かない**: 生成はテンプレート置換のみ。実行時にAPIを呼ぶ箇所はない
- **本文（全文）を配信しない**: 載るのは集計値と図。特許の本文はローカルのマスターに置いたまま
- **図とCSVは対で置く**: 記事の数字は必ず元データに戻れるようにする

## 使い方
    python scripts/build_site.py            # site/ を作り直す
    python scripts/build_site.py --serve    # 作ってからローカルで確認
"""
from __future__ import annotations

from .build import build_site

__all__ = ["build_site"]
