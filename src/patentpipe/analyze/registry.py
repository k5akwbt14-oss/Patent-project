"""指標プラグインのレジストリ。

1関数=1指標。@register("<name>") で登録すると、cli から名前で呼べる。
各指標関数のシグネチャ: fn(ctx: AnalysisContext) -> dict[str, polars.DataFrame]
（キー=出力CSVのベース名、値=出力する表）。後から指標を足すのが容易。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

import polars as pl

# name -> 指標関数
_REGISTRY: dict[str, Callable] = {}


def register(name: str):
    def deco(fn: Callable):
        _REGISTRY[name] = fn
        return fn

    return deco


def get_metric(name: str) -> Callable:
    if name not in _REGISTRY:
        # KeyError ではなく LookupError（KeyError は str() が引用符を足して読みにくい）
        from difflib import get_close_matches

        near = get_close_matches(name, list(_REGISTRY), n=3, cutoff=0.5)
        hint = f" もしかして: {' / '.join(near)}" if near else ""
        raise LookupError(
            f"未登録の指標: {name}。{hint}\n"
            f"  一覧: python -m patentpipe.cli list"
        )
    return _REGISTRY[name]


def all_metrics() -> dict[str, Callable]:
    return dict(_REGISTRY)


@dataclass
class AnalysisContext:
    """指標関数へ渡す共通データ。

    company_frame: 1行=(特許, company_id) に展開済みの企業帰属フレーム（Polars, in-memory）。
    settings: 実行設定
    tagged_parquet: タグ付きParquetの実パス。重い集計を DuckDB で直接SQL集計する経路が使う
        （8GB制約向けのアウトオブコア集計。全件をメモリ展開しない）。存在しなければ None。
    """

    company_frame: pl.DataFrame
    settings: object
    tagged_parquet: "object | None" = None
    # 分野（技術セグメント）軸の現在値。全分野なら "all"/"全分野"。
    field_id: str = "all"
    field_name: str = "全分野"
