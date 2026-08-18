"""グラフ(chart)プラグインのレジストリ。

1グラフ=1関数。@register_chart("<name>") で登録するだけで増やせる。
各chart関数のシグネチャ: fn(ctx: VizContext) -> list[Path]（保存したPNGのパス）。
新グラフ追加時に既存を書き換えない（指標レジストリと同じ思想）。
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import polars as pl

_CHART_REGISTRY: dict[str, Callable] = {}


def register_chart(name: str):
    def deco(fn: Callable):
        _CHART_REGISTRY[name] = fn
        return fn

    return deco


def all_charts() -> dict[str, Callable]:
    return dict(_CHART_REGISTRY)


@dataclass
class VizContext:
    """chart関数へ渡す共通データ。

    results : 指標名 → 結果DataFrame（analyze.run_metrics の出力）
    fig_dir : PNG保存先ディレクトリ
    jp_ok   : 日本語フォントが使えるか（False なら英語ラベル）
    label   : (company_id, company_name) -> 表示ラベル
    """

    results: dict[str, pl.DataFrame]
    fig_dir: Path
    jp_ok: bool
    label: "Callable[[str, str], str]"
    # 分野軸。全分野なら "all"/"全分野"。title_suffix はグラフ題への付記（例 "【二次電池】"）。
    field_id: str = "all"
    field_name: str = "全分野"
    title_suffix: str = ""
    # 実行設定（一部chartがオプション参照する。例: パレート対象会社）。
    settings: "object | None" = None
