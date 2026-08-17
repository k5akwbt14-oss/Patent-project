"""グラフ共通のデザインシステム（版面・色・インク・罫線・見出し）。

全chartはここだけを見て色と版面を決める。個別モジュールに色をベタ書きしない。

## 決めごと（崩さない）
- **色は企業に固定**（順位やソート順で塗り替えない）。company_color() が
  companies.yaml の並び順でスロットを配る。フィルタで社が減っても色は不変。
- カテゴリカル8色は検証済みパレット（`dataviz` skill の reference palette）。
  検証コマンド:
  `node <skill>/scripts/validate_palette.js "<hex,...>" --mode light --surface "#fcfcfb"`
  → 隣接ペア(線/棒/積み上げ)で全チェックPASS。3スロット(aqua/yellow/magenta)は
  対サーフェス3:1未満のため **relief rule**（凡例＋直接ラベル＋CSVの表）が必須。
  本プロジェクトは全グラフに対応するCSVを output/ に出すので条件を満たす。
- 線グラフは色に加えて**マーカー形状**でも系列を区別（CVD/白黒印刷の保険）。
  ただしマーカーは終点のみ。全点に打つと「Excelの折れ線(マーカー付き)」になる。
- 量(構成比)は単一色相ブルーのシーケンシャル、順序付きカテゴリ(1位/2〜3位…)は
  オーディナル(同一色相・明度差)、RTAのような正負は発散(青↔赤・中央グレー)で
  **中央1.0からの左右対称レンジ**（片側だけ濃く出ると強弱を誇張するため）。
- 罫線は実線ヘアラインのみ（破線は使わない）、枠線・目盛り線は出さない。
- **文字に系列色を着せない**。色は marks（線・棒・セル・点）だけが持ち、
  ラベル/凡例/軸は ink トークン。識別は「文字の隣の色付きマーク」で担保する。

## 版面（スプレッドシート感を消す本体）
全PNGが同じ用紙に載っているように見せるため、幅・余白・見出し位置・
フッター位置を固定する。matplotlib の tight_layout / bbox_inches="tight" は
図ごとに余白が変わり「その場しのぎの出力」に見えるので使わない。

    page()            単票の版面（左=プロット / 右=ラベル用レール）
    page_multiples()  small multiples の版面（パネル格子＋空きスロット）
    header()          題・副題・その下の区切りヘアライン（位置固定）
    footer()          対象範囲などの注記（位置固定）
    rail_labels()     右レールへの直接ラベル（重なりは引き出し線で解消）
    series_key()      右レール/空きスロットの凡例（色チップ＋副インク文字）
    color_key()       連続量スケールの凡例（ヒートマップ用）
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import numpy as np
import matplotlib.pyplot as plt
from matplotlib.colors import LinearSegmentedColormap
from matplotlib.lines import Line2D

# ---- サーフェス / インク -------------------------------------------------
SURFACE = "#fcfcfb"      # グラフ面
INK = "#0b0b0b"          # 主インク（タイトル）
INK_SECONDARY = "#52514e"  # 副インク（軸ラベル・値・凡例）
INK_MUTED = "#898781"    # 目盛り・注記
INK_ON_FILL = "#ffffff"  # 濃い塗りの上の文字
GRID = "#e1e0d9"         # ヘアライン罫線
BASELINE = "#c3c2b7"     # 基線

# ---- カテゴリカル（識別）: 固定順。9色目は作らず「その他」へ畳む --------
CATEGORICAL = [
    "#2a78d6",  # 1 blue
    "#eb6834",  # 2 orange
    "#1baf7a",  # 3 aqua
    "#eda100",  # 4 yellow
    "#e87ba4",  # 5 magenta
    "#008300",  # 6 green
    "#4a3aa7",  # 7 violet
    "#e34948",  # 8 red
]
OTHER = "#c3c2b7"  # 9社目以降のフォールバック。系列色としては使わない
MUTED_FILL = "#dcdad2"  # 「その他」「残り」の塗り。主役(色付き)を前に出すため後退させる
MARKERS = ["o", "s", "^", "D", "v", "P", "X", "*"]  # 色と対で使う副次エンコード

# ---- シーケンシャル（量）: 単一色相ブルー 明→暗 -------------------------
SEQ_BLUE_STEPS = [
    "#cde2fb", "#b7d3f6", "#9ec5f4", "#86b6ef", "#6da7ec", "#5598e7", "#3987e5",
    "#2a78d6", "#256abf", "#1c5cab", "#184f95", "#104281", "#0d366b",
]
SEQ_BLUE = LinearSegmentedColormap.from_list("seq_blue", SEQ_BLUE_STEPS)
# 表示用は最暗端を #1c5cab で止める。真っ黒に近い紺の大ブロックは
# 「条件付き書式のExcel表」に見え、かつ隣接セルの差も潰れるため。
SEQ_BLUE_SOFT = LinearSegmentedColormap.from_list("seq_blue_soft", SEQ_BLUE_STEPS[:6])

# ---- オーディナル（順序付きカテゴリ）: 明るい端も 2:1 を確保 ------------
# 検証: node validate_palette.js "#1c5cab,#2a78d6,#6da7ec" --ordinal --mode light → PASS
ORDINAL_BLUE = ["#1c5cab", "#2a78d6", "#6da7ec"]

# ---- 発散（正負・中心1.0） 青 ↔ グレー ↔ 赤 -----------------------------
DIVERGING = LinearSegmentedColormap.from_list(
    "div_blue_red", ["#184f95", "#2a78d6", "#9ec5f4", "#f0efec", "#f0a58f", "#d03b3b", "#a32020"]
)

DPI = 160

# ---- 版面（インチ）: 全PNGで共通。ここを変えると全図が一斉に動く -------
PAGE_W = 10.0    # 用紙幅（単票・small multiples 共通）
PAD_L = 0.98     # 左余白（y目盛りラベルの居場所）
PAD_R = 0.34     # 右余白
PAD_T = 1.16     # 見出しブロック（題・副題・区切り線）
PAD_B = 0.82     # x目盛り＋フッター
RAIL = 1.95      # 右レール（直接ラベル・凡例・スケール凡例の居場所）
RULE_Y = 0.86    # 区切りヘアラインの位置（上端からのインチ）
TITLE_Y = 0.30   # 題の上端位置
SUB_Y = 0.58     # 副題の上端位置
FOOT_Y = 0.24    # フッターのベースライン位置（下端から）
STAMP_Y = 0.09   # 来歴スタンプのベースライン（フッターより下・右寄せ。注記と衝突させない）
_RIGHT_RESERVE = 0.34   # フッター行の右側は x軸の単位注記の指定席として空ける

# ヒートマップのセル寸法（2枚の見た目を揃えるため共通定数にする）
HEAT_CELL_W = 1.46
HEAT_CELL_H = 0.66

# small multiples の格子
MP_PAD_L = 0.86
MP_GUT_X = 0.76
MP_GUT_Y = 0.74


# ---- 企業 → 色（順位ではなく企業に固定） --------------------------------
@lru_cache(maxsize=1)
def _company_order() -> tuple[str, ...]:
    """companies.yaml の並び順。読めない場合は空（初出順のフォールバックに委ねる）。"""
    try:
        from ..config import load_companies

        return tuple(c.company_id for c in load_companies())
    except Exception:
        return ()


_fallback_order: list[str] = []
_explicit_order: tuple[str, ...] = ()


def set_company_order(ids) -> None:
    """この描画で使う系列の並びを**明示的に**決める（検索式アプリ用）。

    companies.yaml の5社でスロット0〜4が埋まっているので、任意の会社を
    分析すると6社目以降が灰色(`OTHER`)に落ちる。しかもフォールバックは
    初出順の**プロセス内グローバル**なので、式を変えるたびに色が入れ替わる。
    アプリは毎回この関数で並びを宣言し、色を系列に固定する。

    `set_company_order([])` で従来（companies.yaml基準）に戻る。
    """
    global _explicit_order
    _explicit_order = tuple(ids)
    _fallback_order.clear()


def company_slot(company_id: str) -> int:
    """企業IDに固定のスロット番号を返す（設定ファイルの並び順が基準）。"""
    order = _explicit_order or _company_order()
    if company_id in order:
        return order.index(company_id)
    if company_id not in _fallback_order:
        _fallback_order.append(company_id)
    return len(order) + _fallback_order.index(company_id)


def company_color(company_id: str) -> str:
    slot = company_slot(company_id)
    return CATEGORICAL[slot] if slot < len(CATEGORICAL) else OTHER


def company_marker(company_id: str) -> str:
    slot = company_slot(company_id)
    return MARKERS[slot % len(MARKERS)]


# ---- 塗りの上の文字色（背景輝度で自動切替） ------------------------------
def ink_on(rgba) -> str:
    r, g, b = rgba[0], rgba[1], rgba[2]
    lum = 0.299 * r + 0.587 * g + 0.114 * b
    return INK_ON_FILL if lum < 0.55 else INK


# ---- rcParams / 軸まわり -------------------------------------------------
def apply_base_rc() -> None:
    """全chart共通のrcParams。※font.family は触らない（日本語設定が上書きされるため）。"""
    plt.rcParams.update({
        "figure.facecolor": SURFACE,
        "savefig.facecolor": SURFACE,
        "axes.facecolor": SURFACE,
        "axes.edgecolor": BASELINE,
        "axes.labelcolor": INK_SECONDARY,
        "axes.labelsize": 9,
        "axes.titlesize": 12,
        "axes.grid": False,
        "grid.color": GRID,
        "grid.linewidth": 0.7,
        "grid.linestyle": "-",
        "text.color": INK,
        "xtick.color": INK_MUTED,
        "ytick.color": INK_MUTED,
        "xtick.labelsize": 9,
        "ytick.labelsize": 9,
        "legend.frameon": False,
        "legend.fontsize": 9,
        "lines.linewidth": 1.8,
        "lines.markersize": 5,
        "lines.solid_capstyle": "round",
        "lines.solid_joinstyle": "round",
        "figure.dpi": 110,
    })


def style_axes(ax, grid: str | None = "y", baseline: str | None = "bottom") -> None:
    """枠線・目盛り線を落とし、罫線はヘアライン実線、基線だけ残す。

    grid     : "y" | "x" | None（罫線を引く方向）
    baseline : "bottom" | "left" | "both" | None（残す基線）
    """
    for name, sp in ax.spines.items():
        keep = baseline == "both" and name in ("bottom", "left") or name == baseline
        sp.set_visible(bool(keep))
        if keep:
            sp.set_color(BASELINE)
            sp.set_linewidth(0.8)
    ax.tick_params(length=0, colors=INK_MUTED, pad=5)
    if grid:
        ax.set_axisbelow(True)
        ax.grid(True, axis=grid, color=GRID, linewidth=0.7, linestyle="-")


# ---- 版面 ---------------------------------------------------------------
def _page_meta(fig, width, height, pad_l, pad_t, pad_b, plot_w):
    fig._page = {
        "width": width, "height": height,
        "pad_l": pad_l, "pad_t": pad_t, "pad_b": pad_b, "plot_w": plot_w,
    }
    return fig._page


def page(height: float, plot_w: float | None = None, rail: bool = True,
         width: float = PAGE_W, pad_l: float = PAD_L, pad_b: float = PAD_B):
    """単票の版面を作る。戻り値 (fig, ax)。

    height : 用紙の高さ（インチ）。幅は全図共通 PAGE_W。
    plot_w : プロット幅を明示したい場合（ヒートマップのセル幅固定など）。
             既定は「幅 − 左余白 − レール − 右余白」。
    rail   : 右レール（直接ラベル・凡例）を確保するか。
    """
    fig = plt.figure(figsize=(width, height))
    fig.patch.set_facecolor(SURFACE)
    avail = width - pad_l - PAD_R - (RAIL if rail else 0.0)
    w = min(plot_w, avail) if plot_w else avail
    h = height - PAD_T - pad_b
    ax = fig.add_axes([pad_l / width, pad_b / height, w / width, h / height])
    ax.set_facecolor(SURFACE)
    _page_meta(fig, width, height, pad_l, PAD_T, pad_b, w)
    return fig, ax


def page_multiples(n: int, ncols: int = 2, panel_h: float = 1.95,
                   width: float = PAGE_W, pad_b: float = 0.72):
    """small multiples の版面。戻り値 (fig, axes, free_slots)。

    パネルは等幅・等高で厳密に整列させる（tight_layout は使わない）。
    free_slots は余ったスロットの矩形 [x, y, w, h]（figure座標）。凡例を置く。
    """
    nrows = (n + ncols - 1) // ncols
    panel_w = (width - MP_PAD_L - PAD_R - MP_GUT_X * (ncols - 1)) / ncols
    height = PAD_T + panel_h * nrows + MP_GUT_Y * (nrows - 1) + pad_b
    fig = plt.figure(figsize=(width, height))
    fig.patch.set_facecolor(SURFACE)

    def rect(i):
        r, c = divmod(i, ncols)
        x = MP_PAD_L + c * (panel_w + MP_GUT_X)
        y = height - PAD_T - panel_h - r * (panel_h + MP_GUT_Y)
        return [x / width, y / height, panel_w / width, panel_h / height]

    axes = []
    for i in range(n):
        ax = fig.add_axes(rect(i))
        ax.set_facecolor(SURFACE)
        axes.append(ax)
    free = [rect(i) for i in range(n, nrows * ncols)]
    _page_meta(fig, width, height, MP_PAD_L, PAD_T, pad_b, width - MP_PAD_L - PAD_R)
    fig._grid = {"ncols": ncols, "nrows": nrows, "n": n}
    return fig, axes, free


def is_bottom_panel(fig, i: int) -> bool:
    """small multiples で、その列の最下段パネルか（x目盛りを出す段か）。"""
    g = fig._grid
    return i + g["ncols"] >= g["n"]


def is_left_panel(fig, i: int) -> bool:
    return i % fig._grid["ncols"] == 0


def header(fig, text: str, sub: str = "", size: int = 15) -> None:
    """題・副題・区切りヘアライン。位置は全図で固定（版面の統一）。"""
    p = fig._page
    W, H = p["width"], p["height"]
    x = p["pad_l"] / W
    fig.text(x, 1 - TITLE_Y / H, text, ha="left", va="top",
             fontsize=size, fontweight="bold", color=INK)
    if sub:
        fig.text(x, 1 - SUB_Y / H, sub, ha="left", va="top",
                 fontsize=10, color=INK_SECONDARY)
    y = 1 - RULE_Y / H
    fig.add_artist(Line2D([x, (W - PAD_R) / W], [y, y], transform=fig.transFigure,
                          color=GRID, linewidth=0.9, solid_capstyle="butt"))


# 図に刻む来歴（run_id 等）。generate_figures が実行ごとに差し替える。
# PNGだけ切り出して人に見せたときも「どのデータのどの条件か」が図の中に残るようにする。
_STAMP = ""


def set_stamp(text: str) -> None:
    """全図のフッター末尾に付ける来歴スタンプを設定する（空なら付けない）。"""
    global _STAMP
    _STAMP = text or ""


def _text_width_pt(s: str, fontsize: float) -> float:
    """テキスト幅の概算（全角≒fontsize pt / 半角≒その半分）。"""
    return sum(fontsize if ord(c) > 0x2E80 else fontsize * 0.52 for c in s)


def _fit_lines(text: str, max_pt: float, fontsize: float, max_lines: int = 2) -> list[str]:
    """注記を版面幅に収まる行へ分ける（全角≒fontsize pt / 半角≒その半分で概算）。

    はみ出した注記は用紙の外へ流れて**読めないまま消える**（実際に消えた）。
    区切り「 ・ 」を優先して折り、それでも入らない最終行だけ省略記号で切る。
    """
    def width(s: str) -> float:
        return _text_width_pt(s, fontsize)

    if width(text) <= max_pt:
        return [text]
    lines: list[str] = []
    current = ""
    for part in text.split(" ・ "):
        cand = part if not current else f"{current} ・ {part}"
        if width(cand) <= max_pt or not current:
            current = cand
        else:
            lines.append(current)
            current = part
            if len(lines) == max_lines - 1:
                break
    if current:
        lines.append(current)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
    # 最終行がまだ長ければ切り詰める（無音で消えるより「…」が見えた方がよい）
    while lines and width(lines[-1]) > max_pt and len(lines[-1]) > 4:
        lines[-1] = lines[-1][:-2] + "…"
    return lines


def footer(fig, text: str, max_lines: int = 2) -> None:
    """対象範囲・読み方の注記。左下・muted・8pt で固定。

    幅に収まらない場合は2行へ折り返す（1行目を上げ、2行目を既定位置に置く）。
    `max_lines` を増やすと行数を伸ばせる（記事図版は「母集団＋n＋分母の性質」を
    必ず載せる契約なので3行要ることがある）。行は下から 0.13inch 間隔で積むので、
    3行なら下端から 0.50inch まで使う。**版面の `pad_b` がそれ未満だと
    x目盛りラベルと衝突する**ので、増やす側が余白も確保すること。
    来歴スタンプ(set_stamp)があれば、フッターより一段下の右端に小さく置く。
    フッターと同じ行に置くと x軸の単位注記(axis_note)と衝突するため、行を分ける。
    版面の高さは変えない（PAD_B の余白内に収める）。
    """
    p = fig._page
    x = p["pad_l"] / p["width"]
    # 右端は x軸の単位注記(axis_note)の指定席。ここへ食い込ませない
    # （同じベースラインに置かれるため、長い注記と必ず重なる）。
    max_pt = (p["width"] - p["pad_l"] - PAD_R) * 72.0 * (1.0 - _RIGHT_RESERVE)
    lines = _fit_lines(text, max_pt, fontsize=8, max_lines=max_lines)
    for i, line in enumerate(reversed(lines)):
        y = (FOOT_Y + i * 0.13) / p["height"]
        fig.text(x, y, line, ha="left", va="baseline", fontsize=8, color=INK_MUTED)
    if _STAMP:
        fig.text((p["width"] - PAD_R) / p["width"], STAMP_Y / p["height"], _STAMP,
                 ha="right", va="baseline", fontsize=7, color=INK_MUTED)


def year_ticks(years, ax=None, label_pt: float = 9.0) -> list[int]:
    """年軸の目盛りを**軸の実幅とラベル寸法**から決める（全chart共通の規則）。

    かつては step 固定(2年刻み)で、15年前後の窓では読めたが、53年分の実データでは
    27本の4桁ラベルが密着して**黒い帯**になった（実際になった）。
    - 軸幅から置けるラベル本数の上限を求め、1/2/5/10…のキリのよい刻みへ丸める
    - 刻みの起点もキリのよい年（刻みの倍数）に合わせる
    - 最終年は必ず出す（直近の値を読むのが主目的）。直前の目盛りと近すぎて
      重なるときだけ直前を落とす
    ax を渡すとそのAxesの実幅で計算する。省略時は単票の既定プロット幅。
    """
    ys = sorted({int(y) for y in years})
    if len(ys) < 2:
        return ys
    span = ys[-1] - ys[0]
    if ax is not None:
        w_in = ax.get_position().width * ax.figure.get_figwidth()
    else:
        w_in = PAGE_W - PAD_L - PAD_R - RAIL
    # '2025' 級の4桁ラベル幅 + 最低の空き。これ以上詰めると帯に見え始める
    slot_pt = 4 * label_pt * 0.62 + 14.0
    max_labels = max(int(w_in * 72.0 / slot_pt), 2)
    step = next((s for s in (1, 2, 5, 10, 20, 25, 50) if span // s + 1 <= max_labels), 100)
    start = ys[0] + (-ys[0]) % step  # キリのよい年から刻む（1973→1975など）
    ticks = [y for y in range(start, ys[-1] + 1, step)]
    if not ticks or ticks[-1] != ys[-1]:
        pt_per_year = w_in * 72.0 / span
        if ticks and (ys[-1] - ticks[-1]) * pt_per_year < slot_pt:
            ticks.pop()
        ticks.append(ys[-1])
    return ticks


def wrap_cjk(text: str, max_pt: float, fontsize: float = 9.0, max_lines: int = 3) -> str:
    """カテゴリ軸の長いラベルを幅に収まるよう折り返す（「・」優先、最後は文字単位）。

    分野名などは今後もっと長い名前が増える前提。隣のラベルに食い込ませない。
    """
    if _text_width_pt(text, fontsize) <= max_pt:
        return text
    lines: list[str] = []
    current = ""
    # 「・」の区切りを保ったまま折る（区切り記号は前の行末に残す）
    parts: list[str] = []
    buf = ""
    for ch in text:
        buf += ch
        if ch == "・":
            parts.append(buf)
            buf = ""
    if buf:
        parts.append(buf)
    for part in parts:
        cand = current + part
        if _text_width_pt(cand, fontsize) <= max_pt or not current:
            current = cand
        else:
            lines.append(current)
            current = part
    if current:
        lines.append(current)
    # 区切りが無い/1区切りが長すぎる場合は文字単位で折る
    fixed: list[str] = []
    for line in lines:
        while _text_width_pt(line, fontsize) > max_pt and len(line) > 1:
            n = len(line)
            while n > 1 and _text_width_pt(line[:n], fontsize) > max_pt:
                n -= 1
            fixed.append(line[:n])
            line = line[n:]
        fixed.append(line)
    if len(fixed) > max_lines:
        fixed = fixed[:max_lines]
        fixed[-1] = fixed[-1][:-1] + "…"
    return "\n".join(fixed)


def axis_note(ax, y_text: str = "", x_text: str = "") -> None:
    """軸の単位を「回転させずに」置く。y=プロット左上、x=軸の右端下。

    回転した縦書きの軸ラベルは Excel 感の最大要因なので使わない。
    x側は、その軸が用紙の最下段にあるときフッターと同じベースラインに揃える
    （注記の行が2本に割れて見えるのを防ぐ）。
    """
    if y_text:
        ax.annotate(y_text, xy=(0, 1), xycoords="axes fraction",
                    xytext=(-2, 10), textcoords="offset points",
                    ha="left", va="bottom", fontsize=9, color=INK_MUTED,
                    annotation_clip=False)
    if x_text:
        p = getattr(ax.figure, "_page", None)
        dy, va = -26.0, "top"
        if p is not None:
            bottom_in = ax.get_position().y0 * p["height"]
            if abs(bottom_in - p["pad_b"]) < 0.03:  # 用紙最下段の軸
                dy, va = -(p["pad_b"] - FOOT_Y) * 72.0, "baseline"
        ax.annotate(x_text, xy=(1, 0), xycoords="axes fraction",
                    xytext=(0, dy), textcoords="offset points",
                    ha="right", va=va, fontsize=9, color=INK_MUTED,
                    annotation_clip=False)


def percent_axis(ax, which: str = "y", decimals: int = 0) -> None:
    """0〜1の値を % 目盛りで表示する（0.35 ではなく 35%）。"""
    from matplotlib.ticker import FuncFormatter

    fmt = FuncFormatter(lambda v, _: f"{v * 100:.{decimals}f}%")
    (ax.yaxis if which == "y" else ax.xaxis).set_major_formatter(fmt)


# ---- 右レールへの直接ラベル ---------------------------------------------
def rail_labels(ax, entries: list[tuple[float, str, str]], fontsize: float = 9.5,
                min_gap_pt: float = 15.0) -> None:
    """線の終点から右レールへ直接ラベル（凡例箱を廃してレールに逃がす）。

    entries : [(y値, ラベル, 系列色), ...]
    - 文字は副インク固定（系列色を文字に着せない）。identity は線の終点マーク。
    - 重なるときは縦にずらし、離れた分だけ引き出し線（ヘアライン実線）で結ぶ。
    - x=1.0（プロット右端）を基準にするので、呼ぶ側は最終点が右端に来るよう
      xlim を締めておくこと（ax.margins(x=0) 相当）。
    """
    if not entries:
        return
    p = getattr(ax.figure, "_page", None)
    plot_h_pt = ((p["height"] - p["pad_t"] - p["pad_b"]) if p else 3.0) * 72.0
    lo, hi = ax.get_ylim()
    span = (hi - lo) or 1.0
    ordered = sorted(entries, key=lambda e: e[0])
    orig = [(e[0] - lo) / span * plot_h_pt for e in ordered]
    pos = list(orig)
    for i in range(1, len(pos)):  # 下から順に最低間隔を確保
        if pos[i] - pos[i - 1] < min_gap_pt:
            pos[i] = pos[i - 1] + min_gap_pt
    over = pos[-1] - plot_h_pt
    if over > 0:  # 上にはみ出したら全体を下げる（下端は0で止める）
        shift = min(over, pos[0])
        pos = [v - shift for v in pos]
    for (yv, text, color), p0, p1 in zip(ordered, orig, pos):
        dy = p1 - p0
        arrow = (dict(arrowstyle="-", color=BASELINE, linewidth=0.7,
                      shrinkA=0, shrinkB=3) if abs(dy) > 2.0 else None)
        ax.annotate(text, xy=(1.0, (yv - lo) / span), xycoords="axes fraction",
                    xytext=(13, dy), textcoords="offset points",
                    ha="left", va="center", fontsize=fontsize, color=INK_SECONDARY,
                    annotation_clip=False, arrowprops=arrow)


def line_end(ax, x, y, color: str, marker: str = "o", size: float = 6.5) -> None:
    """折れ線の終点マーク（サーフェス色のリング付き）。全点には打たない。"""
    ax.plot([x], [y], marker=marker, markersize=size, color=color,
            markeredgecolor=SURFACE, markeredgewidth=1.6, linestyle="none",
            zorder=5, clip_on=False)


# ---- 凡例（レール／空きスロットに置くキー） -----------------------------
def rail_origin(fig) -> float:
    """右レールの左端（figure座標x）。"""
    p = fig._page
    return (p["pad_l"] + p["plot_w"] + 0.34) / p["width"]


def series_key(fig, entries: list[tuple[str, str]], top: float | None = None,
               x: float | None = None, title: str = "", fontsize: float = 9.5,
               line_h: float = 0.235) -> None:
    """色チップ＋名前の縦積み凡例。figure座標に直接置く（レール／空きスロット）。

    entries : [(ラベル, 色), ...]　top は上端（figure座標y）。
    """
    p = fig._page
    W, H = p["width"], p["height"]
    x = rail_origin(fig) if x is None else x
    y = (1 - PAD_T / H) if top is None else top
    if title:
        fig.text(x, y, title, ha="left", va="top", fontsize=9, color=INK_MUTED)
        y -= 0.30 / H
    chip_w, chip_h = 0.135 / W, 0.085 / H
    for label, color in entries:
        fig.add_artist(plt.Rectangle((x, y - chip_h * 1.55), chip_w, chip_h,
                                     transform=fig.transFigure, facecolor=color,
                                     edgecolor="none"))
        fig.text(x + chip_w + 0.075 / W, y - chip_h * 1.1, label, ha="left", va="baseline",
                 fontsize=fontsize, color=INK_SECONDARY)
        y -= line_h / H


def color_key(fig, cmap, vmin: float, vmax: float, ticks: list[tuple[float, str]],
              norm=None, title: str = "", top: float | None = None,
              x: float | None = None, height_in: float = 1.55,
              width_in: float = 0.16) -> None:
    """連続量スケールの凡例（縦の細いグラデーション帯＋2〜3点の目盛り）。"""
    p = fig._page
    W, H = p["width"], p["height"]
    x = rail_origin(fig) if x is None else x
    top_y = (1 - PAD_T / H) if top is None else top
    if title:
        fig.text(x, top_y, title, ha="left", va="top", fontsize=9, color=INK_MUTED)
        top_y -= 0.30 / H
    bar_top = top_y
    cax = fig.add_axes([x, bar_top - height_in / H, width_in / W, height_in / H])
    grad = np.linspace(vmax, vmin, 256).reshape(-1, 1)
    if norm is not None:
        cax.imshow(grad, aspect="auto", cmap=cmap, norm=norm)
    else:
        cax.imshow(grad, aspect="auto", cmap=cmap, vmin=vmin, vmax=vmax)
    cax.set_xticks([])
    cax.set_yticks([])
    for sp in cax.spines.values():
        sp.set_visible(False)
    for value, label in ticks:
        f = norm(value) if norm is not None else (value - vmin) / ((vmax - vmin) or 1.0)
        f = float(min(max(f, 0.0), 1.0))
        fig.text(x + (width_in + 0.09) / W, bar_top - height_in / H + f * height_in / H,
                 label, ha="left", va="center", fontsize=8.5, color=INK_MUTED)


# ---- ヒートマップ（2枚の見た目を1関数に集約して統一） -------------------
def draw_heatmap(ax, mat, row_labels: list[str], col_labels: list[str], cmap,
                 norm=None, vmin: float | None = None, vmax: float | None = None,
                 fmt=None, fontsize: float = 10.0, text_color: str | None = None) -> None:
    """セル間はサーフェス色の隙間（枠線は引かない）。値はセル内に置く。

    text_color を渡すと全セル同じ文字色にする。値が近いセル同士で白/黒が
    入れ替わるとチラつくため、レンジが浅いヒートマップでは固定した方がよい。
    """
    arr = np.ma.masked_invalid(np.array(mat, dtype=float))
    kw = dict(cmap=cmap, edgecolors=SURFACE, linewidth=2.6)
    if norm is not None:
        kw["norm"] = norm
    else:
        kw["vmin"], kw["vmax"] = vmin, vmax
    ax.pcolormesh(arr, **kw)
    ax.invert_yaxis()
    ax.set_aspect("auto")
    ax.set_xticks([j + 0.5 for j in range(len(col_labels))])
    ax.set_xticklabels(col_labels, fontsize=9, color=INK_SECONDARY)
    ax.set_yticks([i + 0.5 for i in range(len(row_labels))])
    ax.set_yticklabels(row_labels, fontsize=9.5, color=INK_SECONDARY)
    ax.tick_params(length=0, pad=7)
    for sp in ax.spines.values():
        sp.set_visible(False)
    if fmt is None:
        return
    for i in range(len(row_labels)):
        for j in range(len(col_labels)):
            v = mat[i][j]
            if v != v:  # NaN
                continue
            f = norm(v) if norm is not None else (
                (v - (vmin or 0.0)) / (((vmax or 1.0) - (vmin or 0.0)) or 1.0))
            color = text_color or ink_on(cmap(float(min(max(f, 0), 1))))
            ax.text(j + 0.5, i + 0.5, fmt(v), ha="center", va="center",
                    fontsize=fontsize, color=color)


# ---- 旧API（既存chart・並行開発中のchartが参照するので残す） ------------
def title(ax, text: str, sub: str = "", size: int = 13, y: float | None = None) -> None:
    """[旧] プロット左上に題を積む。新規chartは header() を使うこと。"""
    y = y if y is not None else (1.085 if sub else 1.03)
    ax.text(0, y, text, transform=ax.transAxes, ha="left", va="bottom",
            fontsize=size, fontweight="bold", color=INK)
    if sub:
        ax.text(0, y - 0.06, sub, transform=ax.transAxes, ha="left", va="bottom",
                fontsize=9, color=INK_SECONDARY)


def fig_title(fig, text: str, sub: str = "", size: int = 13) -> None:
    """[旧] small multiples 用の全体題。新規chartは header() を使うこと。"""
    fig.suptitle(text, x=0.012, y=0.995, ha="left", va="top",
                 fontsize=size, fontweight="bold", color=INK)
    if sub:
        fig.text(0.012, 0.958, sub, ha="left", va="top", fontsize=9, color=INK_SECONDARY)


def legend_above(ax, ncol: int = 4, y: float = 1.02, **kw):
    """[旧] 凡例をプロット上に横並びで置く。"""
    lg = ax.legend(loc="lower left", bbox_to_anchor=(0, y), ncol=ncol,
                   frameon=False, handletextpad=0.5, columnspacing=1.6,
                   borderaxespad=0, **kw)
    for t in lg.get_texts():
        t.set_color(INK_SECONDARY)
    return lg


def end_labels(ax, entries: list[tuple[float, str, str]], x: float, gap_ratio: float = 0.055) -> None:
    """[旧] 線の終点に系列名を直接ラベル。新規chartは rail_labels() を使うこと。"""
    if not entries:
        return
    lo, hi = ax.get_ylim()
    min_gap = (hi - lo) * gap_ratio
    ordered = sorted(entries, key=lambda e: e[0])
    ys = [e[0] for e in ordered]
    for i in range(1, len(ys)):
        if ys[i] - ys[i - 1] < min_gap:
            ys[i] = ys[i - 1] + min_gap
    for (_, text, _color), y_adj in zip(ordered, ys):
        ax.annotate(text, (x, y_adj), xytext=(8, 0), textcoords="offset points",
                    fontsize=9, color=INK_SECONDARY, va="center", annotation_clip=False)


def legend(ax_or_fig, *args, ncol: int = 1, loc: str = "best", **kw):
    """凡例は枠なし・副インク。2系列以上では必ず出す。"""
    lg = ax_or_fig.legend(*args, ncol=ncol, loc=loc, frameon=False, **kw)
    for t in lg.get_texts():
        t.set_color(INK_SECONDARY)
    return lg


def save(fig, path: Path, tight: bool = False) -> Path:
    """保存。版面を固定するため既定では bbox_inches="tight" を使わない。"""
    if tight:
        fig.savefig(path, dpi=DPI, facecolor=SURFACE, bbox_inches="tight", pad_inches=0.25)
    else:
        fig.savefig(path, dpi=DPI, facecolor=SURFACE)
    plt.close(fig)
    return path


# ---- 記事入稿用の保存（PNG 300dpi + SVG） --------------------------------
ARTICLE_DPI = 300


def save_article(fig, path: Path) -> list[Path]:
    """記事入稿用に **同じ図を PNG(300dpi) と SVG の2形式**で書き出す。

    確認用の `save()` (160dpi PNG) とは別物。印刷・拡大に耐える解像度と、
    後から文字を触れるベクタの両方を残す。`path` の拡張子は無視して
    `<stem>.png` / `<stem>.svg` を作る（呼び出し側が形式を選ばなくてよい）。

    ※`bbox_inches="tight"` は使わない。図ごとに余白が変わって
      「その場しのぎの出力」に見えるため（このモジュール冒頭の決めごと）。
    """
    out: list[Path] = []
    png = path.with_suffix(".png")
    fig.savefig(png, dpi=ARTICLE_DPI, facecolor=SURFACE)
    out.append(png)
    svg = path.with_suffix(".svg")
    # SVGの文字をパス化しない（後から編集・検索できるようにする）
    fig.savefig(svg, format="svg", facecolor=SURFACE,
                metadata={"Creator": "patentpipe"})
    out.append(svg)
    plt.close(fig)
    return out


# ---- 「直近はデータが揃っていない」を図の上で宣言する --------------------
# 公開まで最長18ヶ月のラグがある。出願年で見ると**直近2年は必ず少なく出る**。
# ここを実線のまま描くと「出願が減った」に読めてしまう（記事では致命的）。
INCOMPLETE_YEARS = 2
INCOMPLETE_FILL = "#ebe9e1"
INCOMPLETE_HATCH = "////"


def incomplete_from(latest_year: int, span: int = INCOMPLETE_YEARS) -> int:
    """未確定として扱う最初の年。`latest_year` を含めて `span` 年ぶん。"""
    return latest_year - span + 1


def incomplete_band(ax, first_year: int, last_year: int, label: str = "未確定",
                    label_y: float = 0.97) -> None:
    """未確定区間に網掛けを敷き、そこに「未確定」と書く。

    区間は `first_year - 0.5` から `last_year + 0.5`（棒・面のセル境界に合わせる）。
    塗りは薄い地色＋斜線で、系列色と競合させない。
    """
    if first_year > last_year:
        return
    ax.axvspan(first_year - 0.5, last_year + 0.5, facecolor=INCOMPLETE_FILL,
               edgecolor=GRID, hatch=INCOMPLETE_HATCH, linewidth=0.0, zorder=0)
    if label:
        ax.text((first_year + last_year) / 2.0, label_y, label,
                transform=ax.get_xaxis_transform(), ha="center", va="top",
                fontsize=8, color=INK_MUTED, zorder=6)


def dim_after(ax, year: int) -> None:
    """未確定区間の線・面を薄くする（網掛けだけでは実線が目立ちすぎる場合）。

    面グラフには効かないので、折れ線でだけ使う。`year` 以降の点を再描画するのではなく、
    上から地色を半透明でかぶせて「確定していない」ことを視覚的に落とす。
    """
    lo, hi = ax.get_xlim()
    if year >= hi:
        return
    ax.axvspan(max(year - 0.5, lo), hi, facecolor=SURFACE, alpha=0.45,
               edgecolor="none", zorder=5)
