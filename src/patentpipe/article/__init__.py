"""記事用の図版パイプライン（1記事 = 1設定 + 図版レジストリ）。

確認用の `viz/` とは目的が違う。あちらは「17指標を全部並べて眺める」ためのもので、
こちらは**特定の記事のために、その記事の主張を支える図だけを入稿品質で出す**。

## 確認用(`viz/`)との違い
|                | `viz/`                    | `article/`                          |
|----------------|---------------------------|-------------------------------------|
| 出力           | PNG 160dpi                | **PNG 300dpi + SVG**                |
| 対象           | 登録済み指標を全部        | 記事ごとに選んだ図だけ              |
| 期間           | 指標まかせ                | **記事設定で固定**（比較可能にする）|
| 未確定区間     | 図ごと                    | **全図で共通に網掛け**              |
| 対応表         | `config/fields.yaml`      | `config/segments/<company>.yaml`    |

## 共通仕様（記事の全図に必ず効かせる）
- **出願日ベースで統一**。公開日・登録日と混ぜない
- **直近2年は網掛け＋「未確定」**。公開まで最長18ヶ月あるので実線で描くと
  「出願が減った」に読める（記事では致命的な誤読になる）
- **全図に対応CSVを出す**。母集団の定義と n を注記に書く
- IPC粒度は**サブクラス(4桁)**。60年スパンで改訂に耐えるのはここまで
"""
from __future__ import annotations

from .context import ArticleConfig, ArticleContext, build_context
from .registry import ArticleFigure, all_figures, register_figure

__all__ = [
    "ArticleConfig", "ArticleContext", "build_context",
    "ArticleFigure", "all_figures", "register_figure",
]
