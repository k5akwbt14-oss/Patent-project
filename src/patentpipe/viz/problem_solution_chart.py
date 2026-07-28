"""chart: 課題×解決手段マップ（バブルマトリクス）。

参考: 特許流通支援チャート「課題×解決手段マップ」（図88）。
行=解決手段 / 列=課題 / 円の面積=件数、という構造はそのまま踏襲し、
見た目は本プロジェクトの版面に合わせて次を変えている。

  参考図                          本プロジェクト
  ─────────────────────────────────────────────────────
  太い黒枠＋格子で囲う            枠なし。ヘアラインの薄い格子だけ
  灰色の立体的な円                単一色相ブルーの平面。件数で明度も上げる
  全部の円に数字                  上位の円だけ数字（小さい円はCSVで引く）
  列ラベルが縦書き                横書き（縦書き回転ラベルは全図で禁止）
  凡例なし（大きさの基準が不明）  右レールにサイズ凡例（何件でこの大きさか）

円の**面積**を件数に比例させる（半径に比例させると差を過大に見せる）。
"""
from __future__ import annotations

import math
from pathlib import Path

import polars as pl

from . import style as st
from .registry import VizContext, register_chart

_MAX_BUBBLE_AREA = 620.0   # 最大バブルの面積（points^2）。セル間隔に収まる上限。
_MIN_BUBBLE_AREA = 26.0    # 1件でも「在る」ことが見える下限
_LABEL_MIN_RATIO = 0.45    # 最大件数のこの割合以上の円にだけ数値を置く


def _wrap(text: str, width: int = 6, max_lines: int = 3) -> str:
    """日本語ラベルを固定文字数で折り返す（回転させないための代替）。"""
    if not text:
        return ""
    lines = [text[i:i + width] for i in range(0, len(text), width)]
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = lines[-1][:max(1, width - 1)] + "…"
    return "\n".join(lines)


def _top_theme(ps: pl.DataFrame, defined: list[str]) -> str:
    """描くテーマを1つ選ぶ（テーマを跨いで混ぜると観点の意味が変わるため）。

    優先順位: ①config で観点/ラベルを明示したテーマのうち最大 ②全体の最大。
    定義済みを優先するのは、軸ラベルがコード(AA01)のままの図を出さないため。
    """
    agg = (
        ps.filter(pl.col("company_id") == "all")
        .group_by("theme_code")
        .agg(pl.col("count").sum().alias("n"))
        .sort("n", descending=True)
    )
    if agg.height == 0:
        agg = ps.group_by("theme_code").agg(pl.col("count").sum().alias("n")).sort("n", descending=True)
    named = agg.filter(pl.col("theme_code").is_in(defined))
    return (named if named.height else agg).get_column("theme_code")[0]


def _axis_order(df: pl.DataFrame, code_col: str, label_col: str, limit: int):
    """件数合計の多い順に軸を並べ、上位 limit 件へ絞る。戻り値 (codes, labels, 切捨て数)。"""
    agg = (
        df.group_by([code_col, label_col])
        .agg(pl.col("count").sum().alias("n"))
        .sort("n", descending=True)
    )
    total = agg.height
    agg = agg.head(limit)
    return (
        agg.get_column(code_col).to_list(),
        agg.get_column(label_col).to_list(),
        max(0, total - agg.height),
    )


def _bubble_area(n: int, vmax: int) -> float:
    return _MIN_BUBBLE_AREA + (_MAX_BUBBLE_AREA - _MIN_BUBBLE_AREA) * (n / (vmax or 1))


def _size_key(fig, vmax: int, steps: list[int], title: str = "件数") -> None:
    """バブルサイズの凡例。専用の小さな軸を置き、その中で描く。

    figure座標へ直接円を置くと縦横比で歪むため、必ず軸の中で scatter する。
    """
    p = fig._page
    W, H = p["width"], p["height"]
    x = st.rail_origin(fig)
    top = 1 - st.PAD_T / H
    fig.text(x, top, title, ha="left", va="top", fontsize=9, color=st.INK_MUTED)

    h_in = 0.42 * len(steps) + 0.35
    cax = fig.add_axes([x, top - (h_in + 0.30) / H, 1.20 / W, h_in / H])
    cax.set_xlim(0, 1.20)
    cax.set_ylim(0, h_in)
    cax.set_xticks([])
    cax.set_yticks([])
    cax.set_facecolor("none")
    for sp in cax.spines.values():
        sp.set_visible(False)
    for i, n in enumerate(reversed(steps)):
        y = h_in - 0.30 - i * 0.42
        area = _bubble_area(n, vmax)
        cax.scatter([0.26], [y], s=area, c=[0.30 + 0.70 * (n / (vmax or 1))],
                    cmap=st.SEQ_BLUE_SOFT, vmin=0, vmax=1, linewidths=0)
        r_in = math.sqrt(area / math.pi) / 72.0
        cax.text(0.26 + r_in + 0.12, y, f"{n}", ha="left", va="center",
                 fontsize=8.5, color=st.INK_SECONDARY)


@register_chart("problem_solution")
def problem_solution_map(ctx: VizContext) -> list[Path]:
    ps = ctx.results.get("problem_solution")
    if ps is None or ps.height == 0:
        return []

    cfg = {}
    try:  # 軸数の上限は指標と同じ設定ファイルから読む
        from ..config import load_problem_solution

        cfg = load_problem_solution() or {}
    except Exception:
        cfg = {}
    max_p = int(cfg.get("max_problems", 9))
    max_s = int(cfg.get("max_solutions", 10))
    min_cell = int(cfg.get("min_cell_count", 1))

    theme = _top_theme(ps, list((cfg.get("themes") or {}).keys()))
    tdf = ps.filter((pl.col("theme_code") == theme) & (pl.col("company_id") == "all"))
    if tdf.height == 0:
        return []
    theme_name = tdf.get_column("theme_name")[0]
    # 定義の無いテーマは「（テーマ定義なし）」が題に出てしまうのでコードで示す
    if not (cfg.get("themes") or {}).get(theme):
        theme_name = f"Fターム {theme}"

    p_codes, p_labels, p_cut = _axis_order(tdf, "problem_code", "problem_label", max_p)
    s_codes, s_labels, s_cut = _axis_order(tdf, "solution_code", "solution_label", max_s)
    if not p_codes or not s_codes:
        return []

    # (課題, 解決手段) → 件数
    cell: dict[tuple[str, str], int] = {}
    for r in tdf.iter_rows(named=True):
        cell[(r["problem_code"], r["solution_code"])] = int(r["count"])
    vmax = max(cell.values()) if cell else 1

    ncol, nrow = len(p_codes), len(s_codes)
    # 版面: セルを正方形に近づける。列ラベルは折返し2〜3行ぶんの余白を下に確保。
    cell_w, cell_h = 1.10, 0.56
    pad_b = 1.35
    fig, ax = st.page(
        height=st.PAD_T + nrow * cell_h + pad_b,
        plot_w=ncol * cell_w,
        pad_l=2.35,          # 行ラベル（解決手段）が長いので左を広く取る
        pad_b=pad_b,
    )

    ax.set_xlim(-0.5, ncol - 0.5)
    ax.set_ylim(nrow - 0.5, -0.5)   # 上から下へ（行1が上）
    ax.set_xticks(range(ncol))
    ax.set_yticks(range(nrow))
    # 列ラベルは5文字で折返す（6文字だと隣の列の文字とくっつく）
    ax.set_xticklabels([_wrap(l, 5) for l in p_labels], fontsize=8, color=st.INK_SECONDARY)
    ax.set_yticklabels(s_labels, fontsize=9, color=st.INK_SECONDARY)
    ax.tick_params(length=0, pad=6)
    for sp in ax.spines.values():
        sp.set_visible(False)

    # 格子はヘアライン。参考図の太枠は使わない（マトリクスの構造だけ伝われば十分）
    for i in range(nrow):
        ax.axhline(i, color=st.GRID, linewidth=0.7, zorder=0)
    for j in range(ncol):
        ax.axvline(j, color=st.GRID, linewidth=0.7, zorder=0)

    xs, ys, areas, colors = [], [], [], []
    labels: list[tuple[int, int, int]] = []
    for i, sc in enumerate(s_codes):
        for j, pc in enumerate(p_codes):
            n = cell.get((pc, sc), 0)
            if n < min_cell:
                continue
            xs.append(j)
            ys.append(i)
            # 面積を件数に比例させる（半径比例は差を誇張する）
            areas.append(_bubble_area(n, vmax))
            colors.append(0.30 + 0.70 * (n / vmax))   # 件数が多いほど濃い（同一色相）
            if n >= vmax * _LABEL_MIN_RATIO:
                labels.append((j, i, n))
    if not xs:
        return []

    ax.scatter(xs, ys, s=areas, c=colors, cmap=st.SEQ_BLUE_SOFT, vmin=0, vmax=1,
               linewidths=0, zorder=3)
    for j, i, n in labels:
        f = 0.30 + 0.70 * (n / vmax)
        ax.text(j, i, f"{n}", ha="center", va="center", fontsize=8.5,
                color=st.ink_on(st.SEQ_BLUE_SOFT(f)), zorder=4)

    # ---- 右レール: バブルサイズの凡例（「何件でこの大きさか」を明示）----
    # 参考図には大きさの基準が無く、円の比較ができない。ここは必ず付ける。
    _size_key(fig, vmax, steps=sorted({max(1, vmax // 4), max(1, vmax // 2), vmax}))

    jp = ctx.jp_ok
    st.header(
        fig,
        (f"課題×解決手段マップ（{theme_name}）" if jp else f"Problem x Solution map ({theme})") + ctx.title_suffix,
        sub=("どの課題を、どの手段で解こうとしているか。円の面積＝件数（1出願に複数項目が付くため、セルの合計は出願件数より多い）"
             if jp else "bubble area = number of applications"),
    )
    # 注記は短く。「1出願に複数項目」の説明は副題側に置いた（フッターは幅が足りない）
    cut_note = ""
    if p_cut or s_cut:
        cut_note = f"（別に 課題{p_cut}・手段{s_cut}。CSVには全件）"
    st.footer(fig, (
        f"Fターム {theme} ・ 全社計 ・ 上位{ncol}×{nrow}を表示{cut_note} ・ "
        f"数値はCSV problem_solution.csv"
        if jp else f"F-term {theme}, all companies, top {ncol}x{nrow}"
    ))
    p = ctx.fig_dir / "problem_solution_map.png"
    st.save(fig, p)
    return [p]
