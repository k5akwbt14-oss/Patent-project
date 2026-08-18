"""記事図版のレジストリ。1図 = 1関数、`@register_figure("G1", ...)` で登録する。

`viz/registry.py` と同じ思想（新しい図を足すとき既存を書き換えない）だが、
戻り値の契約が違う。記事図版は **PNG/SVG と対になるCSVを必ず返す**。
数字の出所を追えない図は記事に載せられないため、CSVは任意ではなく必須にしている。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import polars as pl


@dataclass
class FigureResult:
    """1つの図の成果物。

    paths : 書き出した PNG / SVG
    table : その図の元表（CSVに落とす）。**必須**
    caption: 記事に添える一文（母集団・期間・読み方）
    warnings: 図に載せきれなかった但し書き（実行ログと index.html に出る）
    """

    paths: list[Path]
    table: pl.DataFrame
    caption: str = ""
    warnings: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class ArticleFigure:
    key: str          # "G1" など。記事の指示と一対一で対応させる
    title: str
    fn: Callable
    priority: int = 99   # 小さいほど先に作る（最優先の3枚を先に出すため）


_REGISTRY: dict[str, ArticleFigure] = {}


def register_figure(key: str, title: str, priority: int = 99):
    def deco(fn: Callable):
        if key in _REGISTRY:
            raise ValueError(f"図版キーの重複: {key}")
        _REGISTRY[key] = ArticleFigure(key=key, title=title, fn=fn, priority=priority)
        return fn

    return deco


def all_figures() -> list[ArticleFigure]:
    """優先度順（同じならキー順）。"""
    return sorted(_REGISTRY.values(), key=lambda f: (f.priority, f.key))


def get_figure(key: str) -> ArticleFigure:
    if key not in _REGISTRY:
        raise LookupError(f"未登録の図版: {key}。一覧: {', '.join(sorted(_REGISTRY))}")
    return _REGISTRY[key]
