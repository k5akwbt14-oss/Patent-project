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
from ..provenance import _period_text  # noqa: E402
from . import style  # noqa: E402
from .registry import VizContext, all_charts, register_chart  # noqa: E402

# chart モジュールを import して登録を発火（新グラフはここに1行足すだけ）
from . import timeseries_chart  # noqa: F401,E402
from . import ipc_chart  # noqa: F401,E402
from . import lead_time_chart  # noqa: F401,E402
from . import grant_lead_time_chart  # noqa: F401,E402
from . import portfolio  # noqa: F401,E402
from . import inventor_chart  # noqa: F401,E402
from . import problem_solution_chart  # noqa: F401,E402
from . import lifecycle_chart  # noqa: F401,E402

_JP_FONT_CANDIDATES = ["BIZ UDPGothic", "Yu Gothic", "Meiryo", "MS Gothic", "Noto Sans CJK JP", "IPAexGothic"]

# レビュー用一覧(index.html)の見出しと並び。ここに無いPNGは末尾にファイル名で並ぶ
# （新グラフを足しても一覧から漏れない）。full=横1枚使う図。
_FIGURE_INDEX: list[tuple[str, str, bool]] = [
    ("timeseries_application.png", "出願年別 出願件数", False),
    ("timeseries_index.png", "出願件数の推移（起点年=100の指数）", False),
    ("timeseries_publication.png", "公開年別 件数", False),
    ("ipc_heatmap.png", "筆頭IPC構成比 ヒートマップ", False),
    ("ipc_stacked_by_company.png", "企業別 IPC構成比の推移（積み上げ棒）", True),
    ("ipc_section_trend.png", "主戦場セクションの構成比推移", False),
    ("lead_time_median.png", "出願→公開 リードタイム中央値", False),
    ("grant_lead_time_by_field.png", "権利化リードタイム（事業別の速さ×通す率）", True),
    ("grant_lead_time_censoring.png", "権利化リードタイム 打ち切り診断", True),
    ("portfolio_rta_heatmap.png", "技術強みマップ（RTA）", False),
    ("portfolio_growth_dots.png", "技術別 伸び率くらべ（ドットプロット）", True),
    ("inventor_dependence_stacked.png", "上位発明者への依存度", False),
    ("inventor_cr3_ranking.png", "CR3（全社平均との差）", False),
    ("inventor_pareto_nitto_denko.png", "発明者の集中カーブ（パレート）", True),
    ("tech_lifecycle.png", "技術ライフサイクル（分野の段階）", True),
    ("rights_lifecycle.png", "権利のライフサイクル（到達曲線）", True),
    ("problem_solution_map.png", "課題×解決手段マップ", True),
]

_EN_LABEL = {
    "sumitomo_chemical": "Sumitomo Chem.",
    "nitto_denko": "Nitto Denko",
    "toray": "Toray",
    "fujifilm": "FUJIFILM",
    "mitsui_chemicals": "Mitsui Chem.",
}


# 会社ごとに1枚出る図は、ファイル名の末尾が会社で変わる。接頭辞で見出しを引く。
_TITLE_PREFIX: list[tuple[str, str]] = [
    ("inventor_pareto_", "発明者の集中カーブ（パレート）"),
]


def figure_title(name: str) -> str:
    """PNGファイル名 → 人が読む見出し（一覧・アプリで共通の呼び名にする）。"""
    for n, title, _ in _FIGURE_INDEX:
        if n == name:
            return title
    for prefix, title in _TITLE_PREFIX:
        if name.startswith(prefix):
            return title
    return Path(name).stem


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


_INDEX_CSS = """
  :root { --surface:#fcfcfb; --ink:#0b0b0b; --ink2:#52514e; --line:#e1e0d9; }
  body { margin:0; padding:32px; background:#f9f9f7; color:var(--ink);
         font-family:"BIZ UDPGothic","Yu Gothic UI","Segoe UI",system-ui,sans-serif; }
  h1 { font-size:20px; margin:0 0 4px; }
  p.lead { color:var(--ink2); font-size:13px; margin:0 0 8px; }
  .meta { color:var(--ink2); font-size:12px; margin:0 0 24px; line-height:1.7; }
  .meta code { background:#efeee9; padding:1px 5px; border-radius:4px; }
  .warn { background:#fdf1ea; border:1px solid #eb6834; color:#8a3a12;
          padding:10px 14px; border-radius:8px; font-size:13px; margin:0 0 24px; }
  .grid { display:grid; gap:24px; grid-template-columns:repeat(auto-fit,minmax(520px,1fr)); }
  figure { margin:0; background:var(--surface); border:1px solid var(--line);
           border-radius:10px; padding:16px; }
  figcaption { font-size:13px; font-weight:700; margin-bottom:10px; }
  figcaption span { display:block; font-weight:400; color:var(--ink2); font-size:12px; margin-top:2px; }
  img { width:100%; height:auto; display:block; }
  .full { grid-column:1/-1; }
"""


def _write_index(fig_dir: Path, paths: list[Path], field_name: str, prov) -> Path:
    """生成したPNGのレビュー用一覧を書き出す（毎回作り直すので取りこぼさない）。

    手書きの index.html は新しいグラフを足すたびに古くなるため、viz が作る。
    来歴(run_id)も載せるので、「どの実行の図を見ているか」がブラウザ上で分かる。
    """
    made = {p.name for p in paths}
    ordered = [(n, t, f) for n, t, f in _FIGURE_INDEX if n in made]
    known = {n for n, _, _ in _FIGURE_INDEX}
    ordered += [(p.name, p.stem, False) for p in paths if p.name not in known]

    ver = prov.run_id if prov is not None else "1"
    cards = []
    for i, (name, title, full) in enumerate(ordered, 1):
        cls = ' class="full"' if full else ""
        cards.append(
            f'  <figure{cls}><figcaption>{i}. {title}<span>{name}</span></figcaption>'
            f'<img src="{name}?v={ver}" alt="{title}"></figure>'
        )

    meta = ""
    warn = ""
    if prov is not None:
        src = "合成データ" if prov.is_synthetic else "特許庁バルクデータ"
        meta = (
            f'<p class="meta">対象: {field_name} ／ {_period_text(prov.filters)}'
            f' ／ 出所: {src}<br>'
            f'来歴: <code>{prov.run_id}</code> データ版 <code>{prov.dataset_version}</code>'
            f' ／ 生成 {prov.generated_at[:19]}Z ／ コード {prov.code_version}<br>'
            f'数値の突合は <code>python -m patentpipe.cli audit</code>、'
            f'元データは同フォルダの CSV と run_manifest.json。</p>'
        )
        if prov.is_synthetic:
            warn = ('<p class="warn">⚠ これは<strong>合成（ダミー）データ</strong>の図です。'
                    '見た目のレビュー専用で、数値に意味はありません。記事には使えません。</p>')

    html = f"""<!doctype html>
<html lang="ja">
<head>
<meta charset="utf-8">
<title>特許分析 グラフ一覧（{field_name}）</title>
<style>{_INDEX_CSS}</style>
</head>
<body>
<h1>特許分析 グラフ一覧（{field_name}）</h1>
<p class="lead">viz を実行するたびに作り直されます。修正コメントはこの番号と名前で指示してください。</p>
{meta}
{warn}
<div class="grid">
{chr(10).join(cards)}
</div>
</body>
</html>
"""
    path = fig_dir / "index.html"
    path.write_text(html, encoding="utf-8")
    return path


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

    if out:
        index = _write_index(fig_dir, out, field_name, prov)
        print(f"[viz] 一覧: {index}  ← ブラウザで開くと全図をまとめて確認できます")
    return out


__all__ = ["generate_figures", "register_chart", "VizContext", "all_charts", "figure_title"]
