"""確認用グラフ(PNG)のテンプレ生成（LLM不使用・matplotlib・プラグイン方式）。

生成物は output/figures/ に保存。あくまでローカル確認用で、将来は本番Web
(Chart.js / Cloudflare Pages)で描画する（このパッケージは移行の叩き台）。

グラフはプラグイン方式: viz/ に 1グラフ=1関数のモジュールを足して @register_chart するだけ。
日本語フォントは自動設定、未検出時は警告＋英語ラベルにフォールバック（豆腐化回避）。
"""
from __future__ import annotations

import warnings
from pathlib import Path

import matplotlib

matplotlib.use("Agg")  # 画面なし環境でPNG保存
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib import font_manager  # noqa: E402

import polars as pl  # noqa: E402

from ..config import Settings  # noqa: E402
from . import style  # noqa: E402
from .registry import VizContext, all_charts, register_chart  # noqa: E402

# chart モジュールを import して登録を発火（新グラフはここに1行足すだけ）
from . import timeseries_chart  # noqa: F401,E402
from . import ipc_chart  # noqa: F401,E402
from . import lead_time_chart  # noqa: F401,E402
from . import grant_lead_time_chart  # noqa: F401,E402
from . import portfolio  # noqa: F401,E402
from . import inventor_chart  # noqa: F401,E402

_JP_FONT_CANDIDATES = ["BIZ UDPGothic", "Yu Gothic", "Meiryo", "MS Gothic", "Noto Sans CJK JP", "IPAexGothic"]

_EN_LABEL = {
    "sumitomo_chemical": "Sumitomo Chem.",
    "nitto_denko": "Nitto Denko",
    "toray": "Toray",
    "fujifilm": "FUJIFILM",
    "mitsui_chemicals": "Mitsui Chem.",
}


def _setup_font() -> bool:
    available = {f.name for f in font_manager.fontManager.ttflist}
    for name in _JP_FONT_CANDIDATES:
        if name in available:
            plt.rcParams["font.family"] = name
            plt.rcParams["axes.unicode_minus"] = False
            return True
    warnings.warn("日本語フォント未検出。ラベルを英語にフォールバックします。", stacklevel=2)
    return False


def _make_label(jp_ok: bool):
    def label(company_id: str, company_name: str) -> str:
        if jp_ok and company_name:
            return company_name
        return _EN_LABEL.get(company_id, company_id)

    return label


def generate_figures(
    results: dict[str, pl.DataFrame],
    settings: Settings,
    out_base: Path | None = None,
    field_id: str = "all",
    field_name: str = "全分野",
    prov=None,
) -> list[Path]:
    """登録済みの全chartを実行し、生成したPNGパス一覧を返す。

    out_base を指定すると <out_base>/figures/ に保存（分野別出力の隔離に使う）。
    field_name はグラフ題への付記に使う。
    prov (RunProvenance) を渡すと、全図のフッター右端に来歴スタンプを刻む。
    """
    style.apply_base_rc()  # 共通デザイン（色・罫線・凡例）。※font.family は触らない
    # 図単体で出回っても出所が分かるように。合成データの図には警告を出す。
    if prov is not None:
        mark = "【合成データ】" if getattr(prov, "is_synthetic", False) else ""
        style.set_stamp(f"{mark}{prov.run_id} · {prov.dataset_version}")
    else:
        style.set_stamp("")
    jp_ok = _setup_font()  # 日本語フォント設定は rcParams 適用後に行う
    base = out_base or settings.output
    fig_dir = base / "figures"
    fig_dir.mkdir(parents=True, exist_ok=True)
    suffix = f"【{field_name}】" if field_id and field_id != "all" else ""
    ctx = VizContext(
        results=results,
        fig_dir=fig_dir,
        jp_ok=jp_ok,
        label=_make_label(jp_ok),
        field_id=field_id,
        field_name=field_name,
        title_suffix=suffix,
        settings=settings,
    )

    out: list[Path] = []
    for name, fn in all_charts().items():
        try:
            paths = fn(ctx) or []
        except Exception as e:  # 1グラフの失敗が全体を止めないように
            warnings.warn(f"chart '{name}' の生成に失敗: {e}", stacklevel=2)
            paths = []
        for p in paths:
            print(f"[viz] {name}: {p}")
        out += paths
    return out


__all__ = ["generate_figures", "register_chart", "VizContext", "all_charts"]
