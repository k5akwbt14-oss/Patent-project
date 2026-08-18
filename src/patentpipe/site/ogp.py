"""OGP画像（SNSシェア用カード・1200×630px）の生成。

記事ページの ``<meta property="og:image">`` に張る1枚を matplotlib で描く。
色と余白は viz/style.py のトークンだけで組む（ベタ書きしない）。グラフPNGと
同じ紙・同じ青に見えることが目的で、装飾は左端の青帯と罫線1本に留める。

## 決めごと
- **フォントが無ければ生成しない**（例外で止める）。豆腐のOGPは一度SNS側に
  キャッシュされると差し替えが効きにくく、「無い」方がまだ安全なため。
- タイトルは 64pt から 46pt まで**縮めながら**折り返す。46pt を下限にするのは
  タイムライン上で幅600px程度に縮小されても読める最小サイズだから。
  下限でも入らないときだけ末尾を「…」で切る（最後の手段）。
"""
from __future__ import annotations

from pathlib import Path

# viz を先に import する（viz/__init__ が matplotlib.use("Agg") を宣言するので、
# ここで pyplot を先に触ると画面ありバックエンドが確定してしまう環境がある）
from ..viz import _setup_font
from ..viz import style

import matplotlib.pyplot as plt

# ---- 寸法（OGP標準 1200×630px を dpi=100 で厳密に出す） -------------------
# 版面計算は全て pt で行う（style._text_width_pt が pt 基準のため）。
_PX_W, _PX_H = 1200, 630
_DPI = 100
_W_IN, _H_IN = _PX_W / _DPI, _PX_H / _DPI
_W_PT, _H_PT = _W_IN * 72.0, _H_IN * 72.0

_BAR_PX = 12          # 左端の青帯。グラフ群と「同じサイトの図版」に見せる目印
_PAD_L_PT = 64.0      # 帯からの逃げも兼ねた左余白（≒89px）
_PAD_R_PT = 52.0      # 右余白。禁則処理の追い出しで1文字はみ得るぶんの保険も兼ねる
_TOP_PT = 60.0        # 上余白
_LINE_H = 1.32        # タイトルの行送り（fontsize比）

_TITLE_MIN = 46       # タイトルの最小サイズ（SNS縮小の下限）
_KICKER_FS = 17.0
_KICKER_GAP = 20.0    # キッカーとタイトルの間
_SUB_FS = 20.0
_SUB_GAP = 24.0       # タイトルと副題の間
_SUB_LINE_H = 1.45
_FOOTER_FS = 16.0
_RULE_Y_PT = 66.0     # サイト名の上の罫線（グラフの header() の区切り線に相当）
_FOOTER_Y_PT = 38.0

# 行頭に来ると素人っぽく見える文字。wrap_cjk は禁則を知らないので、ここで
# 前の行の末尾文字ごと次行へ送る（追い出し）。行が1文字伸びるが右余白で吸収する。
_KINSOKU_HEAD = "、。，．）」』】〉》・！？…ー"


def _kinsoku(lines: list[str]) -> list[str]:
    # 数字の連なりの途中で改行しない（実際に「2万29┃56件」と割れた）。
    # 前行末の数字列を次行頭の数字列へ送って合流させる。数字は半角幅なので
    # 3桁までなら右余白の保険内に収まる（それ以上は諦めて割れたままにする）。
    for i in range(1, len(lines)):
        if lines[i] and lines[i][0].isascii() and lines[i][0].isdigit():
            prev = lines[i - 1]
            n = len(prev)
            while n > 1 and prev[n - 1].isascii() and prev[n - 1].isdigit():
                n -= 1
            run = prev[n:]
            if 0 < len(run) <= 3 and n >= 1:
                lines[i] = run + lines[i]
                lines[i - 1] = prev[:n]
    for i in range(1, len(lines)):
        while lines[i] and lines[i][0] in _KINSOKU_HEAD and len(lines[i - 1]) > 1:
            lines[i] = lines[i - 1][-1] + lines[i]
            lines[i - 1] = lines[i - 1][:-1]
    return lines


def _fit_title(text: str, max_pt: float, avail_h_pt: float, fs_max: int) -> tuple[int, list[str]]:
    """タイトルの (フォントサイズ, 行リスト) を決める。

    大きいサイズから試し、折り返した行数が高さに収まる最初のサイズを採る。
    「…」で切るのは下限サイズでも行数が入らないときだけ
    （wrap_cjk の max_lines 打ち切りに委ねる）。
    """
    # _text_width_pt は概算（太字やプロポーショナル数字で実測より細く出る）なので
    # 3% 詰めて測り、はみ出し側に倒れないようにする。
    w = max_pt * 0.97
    for fs in range(fs_max, _TITLE_MIN - 1, -2):
        lines = style.wrap_cjk(text, w, fontsize=fs, max_lines=99).split("\n")
        if len(lines) * fs * _LINE_H <= avail_h_pt:
            return fs, _kinsoku(lines)
    fs = _TITLE_MIN
    allowed = max(int(avail_h_pt // (fs * _LINE_H)), 1)
    return fs, _kinsoku(style.wrap_cjk(text, w, fontsize=fs, max_lines=allowed).split("\n"))


def _render_card(*, kicker: str, title: str, subtitle: str, footer: str,
                 out_path: Path, title_fs_max: int) -> Path:
    style.apply_base_rc()  # サーフェス色など共通rc。※font.family はここでは触らない
    if not _setup_font():
        # viz は英語フォールバックで描き続けるが、OGPは「タイトルそのもの」が絵に
        # なるので代替が無い。黙って豆腐を出すよりビルドを止める。
        raise RuntimeError(
            "日本語フォントが見つからないため OGP 画像を生成できません"
            "（豆腐のカードがSNS側にキャッシュされるのを防ぐため中断）")

    fig = plt.figure(figsize=(_W_IN, _H_IN), dpi=_DPI)
    fig.patch.set_facecolor(style.SURFACE)
    # 左端の青帯（figure座標で全高に敷く）
    fig.add_artist(plt.Rectangle((0, 0), _BAR_PX / _PX_W, 1.0, transform=fig.transFigure,
                                 facecolor=style.CATEGORICAL[0], edgecolor="none"))

    x = _PAD_L_PT / _W_PT
    max_w_pt = _W_PT - _PAD_L_PT - _PAD_R_PT

    # ---- ブロック（キッカー＋タイトル＋副題）の高さを先に確定 ----
    kicker_h = (_KICKER_FS + _KICKER_GAP) if kicker else 0.0
    sub_lines: list[str] = []
    sub_h = 0.0
    if subtitle:
        sub_lines = style.wrap_cjk(subtitle, max_w_pt * 0.97,
                                   fontsize=_SUB_FS, max_lines=2).split("\n")
        sub_h = _SUB_GAP + len(sub_lines) * _SUB_FS * _SUB_LINE_H

    region_top = _H_PT - _TOP_PT
    region_bottom = 96.0 if footer else 72.0  # フッターが無い分は下まで使う
    fs, lines = _fit_title(title, max_w_pt,
                           region_top - region_bottom - kicker_h - sub_h, title_fs_max)
    title_h = len(lines) * fs * _LINE_H
    block_h = kicker_h + title_h + sub_h

    # 縦は余った空間の中央に置く（短い題で下がスカスカに見えないように）。
    # +8pt は視覚重心の補正（幾何学的中央だと下寄りに見える）。
    y = region_bottom + (region_top - region_bottom - block_h) / 2.0 + block_h + 8.0
    y = min(y, region_top)

    if kicker:
        fig.text(x, y / _H_PT, kicker, ha="left", va="top",
                 fontsize=_KICKER_FS, fontweight="bold", color=style.CATEGORICAL[1])
        y -= kicker_h
    for line in lines:
        fig.text(x, y / _H_PT, line, ha="left", va="top",
                 fontsize=fs, fontweight="bold", color=style.INK)
        y -= fs * _LINE_H
    if sub_lines:
        y -= _SUB_GAP
        for line in sub_lines:
            fig.text(x, y / _H_PT, line, ha="left", va="top",
                     fontsize=_SUB_FS, color=style.INK_SECONDARY)
            y -= _SUB_FS * _SUB_LINE_H

    if footer:
        # サイト名の上に罫線1本（グラフの見出し下ヘアラインと同じ役割・同じ色）
        fig.add_artist(plt.Line2D([x, 1 - _PAD_R_PT / _W_PT],
                                  [_RULE_Y_PT / _H_PT] * 2, transform=fig.transFigure,
                                  color=style.GRID, linewidth=1.2, solid_capstyle="butt"))
        fig.text(x, _FOOTER_Y_PT / _H_PT, footer, ha="left", va="baseline",
                 fontsize=_FOOTER_FS, color=style.INK_MUTED)

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=_DPI, facecolor=style.SURFACE)
    plt.close(fig)
    return out_path


def generate_ogp(title: str, kicker: str, site_name: str, out_path: Path,
                 subtitle: str = "") -> Path:
    """記事用のOGPカード（1200×630 PNG）を out_path に書いて返す。

    kicker（例「発明の地図 ／ 第1回」）を小さく上に、title を大きく、
    site_name を下端に置く。subtitle は任意（title の下に副インクで2行まで）。
    """
    return _render_card(kicker=kicker, title=title, subtitle=subtitle,
                        footer=site_name, out_path=out_path, title_fs_max=64)


def generate_ogp_site(site_name: str, tagline: str, out_path: Path) -> Path:
    """トップページ用のOGPカード。サイト名を主役に、タグラインを副題に置く。

    下端のサイト名表記は重複するので出さない（そのぶん縦中央に大きく組む）。
    """
    return _render_card(kicker="", title=site_name, subtitle=tagline,
                        footer="", out_path=out_path, title_fs_max=72)
