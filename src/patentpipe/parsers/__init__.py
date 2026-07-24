"""生データローダ群。

各パーサは「生データのチャンク」を読み、正準スキーマの Polars DataFrame を
yield する共通インタフェース(base.BaseParser)を実装する。
実データ到着時に触るのは config/field_map.yaml のみ（コードは無改修が目標）。
"""

from .base import BaseParser
from .standard_data import StandardDataParser
from .seiri_hyojunka import SeiriHyojunkaParser

# source 名 → パーサクラス
PARSERS = {
    "standard_data": StandardDataParser,
    "seiri_hyojunka": SeiriHyojunkaParser,
}

__all__ = ["BaseParser", "StandardDataParser", "SeiriHyojunkaParser", "PARSERS"]
