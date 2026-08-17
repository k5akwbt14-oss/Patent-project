"""記事図版の実体。1ファイル = 1図。`_MODULES` に名前を1つ足すと登録される。

命名は記事の指示の記号に合わせる（`g01_...` = G1）。指示と実装を突き合わせやすくするため。

読み込みは1本ずつ try で囲む。**1枚の図が壊れても他の11枚は出す**。
記事の締切前に「G7のtypoで全部出ない」が一番困る。
"""
from __future__ import annotations

import importlib
import warnings

_MODULES = [
    "g00_revenue_share",
    "g01_segment_share",
    "g02_profit_vs_patent",
    "g03_polarizing_resurgence",
    "g05_national_share",
    "g06_revenue_vs_profit",
    "g07_shifting_fields",
    "c01_competitors",
]

for _name in _MODULES:
    try:
        importlib.import_module(f"{__name__}.{_name}")
    except Exception as _e:  # noqa: BLE001
        warnings.warn(f"記事図版 {_name} を読み込めなかった: {type(_e).__name__}: {_e}",
                      stacklevel=2)
