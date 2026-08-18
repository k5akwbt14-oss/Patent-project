"""G6 売上と利益の構成比（同じ年・同じセグメントで並べる横棒）。

記事②「売上比率」の1枚。**売上はそこそこ分散しているのに、利益は1つに寄っている**
という一点だけを見せる図なので、余計な系列を足さない。

## 100%積み上げにしない理由
ヒューマンライフとその他は**営業赤字**で、100%積み上げ帯に負の値は載らない。
G2 では赤字を構成比から外しているが（時系列で比べるため）、この図は単年なので
**負のまま描く**方が正確。ゼロ線を挟んだ横棒にして、赤字は左へ伸ばす。

## 分母
売上・利益とも**連結の合計**（調整額を含む）。セグメント合計で割ると
赤字セグメントぶんだけ分母が縮み、オプトロニクスの比率が過大に出る。
どちらで割るかで数字が変わる（81.6% と 76.3%）ので、図の注記に分母を書く。
"""
from __future__ import annotations

import polars as pl

from ...viz import style
from ..registry import FigureResult, register_figure
from .g01_segment_share import _COLORS, _STACK_ORDER, _color

# 報告セグメント以外（「その他」「調整額」）はまとめて1行にする。
# 別々に出すと、本題（3事業の対比）より会計処理の行が目立つ。
_RESIDUAL = ("その他", "調整額")
_RESIDUAL_LABEL = "その他・全社調整"
BAR_H = 0.34


@register_figure("G6", "売上と利益の構成比", priority=6)
def g6(ctx) -> FigureResult | None:
    if ctx.ir is None:
        return None
    year = int(ctx.ir.get_column("fiscal_year").max())
    df = ctx.ir.filter(pl.col("fiscal_year") == year)
    if df.height == 0:
        return None

    rev_total = float(df.get_column("revenue_million_jpy").sum())
    prof_total = float(df.get_column("operating_profit_million_jpy").sum())
    if not rev_total or not prof_total:
        return None

    # 対応表の priority 順（＝他の図と同じ並び）。残余は最後にまとめる
    name2id = {s.name: s.id for s in ctx.smap.segments}
    order = [s.name for s in sorted(ctx.smap.segments,
                                    key=lambda s: _order(s.id))
             if s.name in set(df.get_column("segment").to_list())]

    rows: list[dict] = []
    for name in order:
        r = df.filter(pl.col("segment") == name)
        rows.append({
            "segment": name,
            "revenue": float(r.get_column("revenue_million_jpy").sum()),
            "profit": float(r.get_column("operating_profit_million_jpy").sum()),
            "sid": name2id.get(name, ""),
        })
    res = df.filter(pl.col("segment").is_in(_RESIDUAL))
    if res.height:
        rows.append({
            "segment": _RESIDUAL_LABEL,
            "revenue": float(res.get_column("revenue_million_jpy").sum()),
            "profit": float(res.get_column("operating_profit_million_jpy").sum()),
            "sid": "",
        })
    if not rows:
        return None

    # 利益の大きい順に上から。読者は上から読むので、主役が一番上に来る
    rows.sort(key=lambda r: r["profit"], reverse=True)
    for r in rows:
        r["rev_share"] = r["revenue"] / rev_total
        r["prof_share"] = r["profit"] / prof_total

    # ---- 版面 --------------------------------------------------------------
    # 左余白はセグメント名の長さで決まる。既定のままだと
    # 「インダストリアルテープ」が用紙の外へ出て頭が切れる（実際に切れた）。
    fig, ax = style.page(height=3.5, rail=False, pad_l=1.95)
    ys = list(range(len(rows)))[::-1]      # 上から順に描くため反転
    for y, r in zip(ys, rows):
        col = _color(r["sid"], 0) if r["sid"] else style.MUTED_FILL
        ax.barh(y + BAR_H / 2 + 0.03, r["rev_share"], height=BAR_H,
                color=style.MUTED_FILL, zorder=2)
        ax.barh(y - BAR_H / 2 - 0.03, r["prof_share"], height=BAR_H,
                color=col, zorder=2)
        _end_label(ax, r["rev_share"], y + BAR_H / 2 + 0.03)
        _end_label(ax, r["prof_share"], y - BAR_H / 2 - 0.03)

    lo = min(0.0, min(r["prof_share"] for r in rows)) - 0.06
    hi = max(max(r["rev_share"] for r in rows),
             max(r["prof_share"] for r in rows)) + 0.10
    ax.set_xlim(lo, hi)
    ax.set_ylim(-0.75, len(rows) - 0.25)
    ax.set_yticks(ys)
    ax.set_yticklabels([r["segment"] for r in rows], fontsize=10)
    # 目盛りは**描画範囲の中にあるものだけ**にする（範囲外の目盛りを渡すと
    # 軸が伸びて、左に空白の25%幅ができる）
    ticks = [t for t in range(-100, 101, 25) if lo <= t / 100 <= hi]
    ax.set_xticks([t / 100 for t in ticks])
    ax.set_xticklabels([f"{t}%" if t else "0" for t in ticks], fontsize=9)
    style.style_axes(ax, grid="x", baseline=None)
    ax.axvline(0, color=style.BASELINE, linewidth=0.8, zorder=3)

    # 上下どちらが何かは、一番上の行の棒の中に直接書く。
    # 凡例に逃がすと「どっちが売上だったか」を毎回読み直すことになる。
    import matplotlib.colors as mc

    top = rows[0]
    top_col = _color(top["sid"], 0) if top["sid"] else style.MUTED_FILL
    for y, txt, fill in ((len(rows) - 1 + BAR_H / 2 + 0.03, "売上", style.MUTED_FILL),
                         (len(rows) - 1 - BAR_H / 2 - 0.03, "営業利益", top_col)):
        ax.text(0.008, y, txt, ha="left", va="center", fontsize=8.5,
                color=style.ink_on(mc.to_rgba(fill)), zorder=4)

    style.header(
        fig, f"{ctx.config.company}｜売上は分かれているが、利益は分かれていない",
        f"{year + 1}年3月期。連結合計に対する構成比（上=売上／下=営業利益）")
    style.footer(
        fig,
        f"出所: 有価証券報告書のセグメント情報 ・ "
        f"分母は連結合計（売上 {rev_total:,.0f}百万円 ／ 営業利益 {prof_total:,.0f}百万円） ・ "
        f"赤字は0より左へ伸ばしている", max_lines=3)

    paths = style.save_article(fig, ctx.fig_dir() / "g06_revenue_vs_profit")

    table = pl.DataFrame([
        {"fiscal_year": year, "segment": r["segment"],
         "revenue_million_jpy": r["revenue"], "revenue_share": r["rev_share"],
         "operating_profit_million_jpy": r["profit"], "profit_share": r["prof_share"]}
        for r in rows])

    lead = rows[0]
    caption = (f"{year + 1}年3月期の売上と営業利益を、同じ物差し（連結合計に対する構成比）で"
               f"並べた。{lead['segment']}は売上の{lead['rev_share'] * 100:.0f}%に対して"
               f"営業利益の{lead['prof_share'] * 100:.0f}%を占める。")
    warnings = []
    neg = [r["segment"] for r in rows if r["profit"] < 0]
    if neg:
        warnings.append(f"営業赤字のセグメント: {', '.join(neg)}。"
                        f"構成比は負の値のまま描いている（合計は100%になる）")
    warnings.append("分母を「3セグメントの合計」に変えると比率が変わる"
                    "（赤字ぶん分母が縮むため）。この図は連結合計で割っている")
    return FigureResult(paths=paths, table=table, caption=caption, warnings=warnings)


def _order(sid: str) -> int:
    return _STACK_ORDER.index(sid) if sid in _STACK_ORDER else 90


def _end_label(ax, v: float, y: float) -> None:
    """棒の先に数値を置く。負の棒は左端に出す。"""
    ha = "left" if v >= 0 else "right"
    dx = 0.008 if v >= 0 else -0.008
    ax.text(v + dx, y, f"{v * 100:.1f}%", ha=ha, va="center",
            fontsize=8.8, color=style.INK, zorder=4)
