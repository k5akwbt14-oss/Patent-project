"""chart: 権利化リードタイム（出願→登録）。「どの事業にどれだけ力を入れているか」。

2枚出す。役割を分けてあるので、どちらか片方だけ見ても誤読しないようにしてある。

1. ``grant_lead_time_by_field.png`` ── **答えの図**
   1行=1事業の small multiples。左列=権利化リードタイム中央値(短い＝速い)、
   右列=権利化率(高い＝通している)。**2軸グラフにせず列を分ける**ことで、
   スケールの違う2つの量を同じ行で読ませる。速いだけ／通すだけでは本気度と言えないので、
   この2つは必ず並べる。使うのは打ち切りでない出願年を通算した ``cohort="pooled"`` 行のみ。
   企業名はy軸目盛りに出るので凡例箱は置かない（色は企業固定の identity 補強）。

2. ``grant_lead_time_censoring.png`` ── **注意書きの図**
   出願年を横軸に、①中央値 ②権利化率 ③36ヶ月以内登録率 を縦に3段（x軸共有）。
   打ち切り域を網掛けし、その区間の線は淡くする。①だけ見ると「最近ほど速い」と読めるが、
   ②が同時に落ちている＝まだ登録が出揃っていないだけ、と一目で分かる。年次比較に
   使ってよいのは観測窓を固定した③だけ、というのがこの図の主張。

デザイン方針（版面・色・インク・見出しは style.py のトークンのみ）:
 - 版面は ``style.page`` / ``style.page_multiples``（用紙幅・余白・見出し位置を全図で共通化）。
 - 色は企業に固定（``company_color``）。事業でも順位でも塗り替えない。
 - 2軸グラフは使わない。罫線は実線ヘアライン。マーカーは終点のみ。
 - 数値ラベルは全点には振らない。各事業の「最速」1本だけ直接ラベルする。
"""
from __future__ import annotations

from pathlib import Path

import polars as pl
from matplotlib.ticker import MaxNLocator

from . import style as st
from .registry import VizContext, register_chart

# 1社ぶんの行の高さ(1.0)に対する棒の太さ。残りは surface の余白＝棒の区切り（枠線は引かない）。
_BAR = 0.58
_MAX_BAR_PX = 24  # 棒の実寸上限（太い塗りブロックにしない）


def _panel_label(ax, text: str) -> None:
    """パネル左上の見出し（small multiples の各段が何かを示す）。

    style.axis_note と同じ位置・同じ余白に置き、色だけ主インクにして
    「単位の注記」ではなく「そのパネルの主語」だと分かるようにする。
    """
    ax.annotate(text, xy=(0, 1), xycoords="axes fraction",
                xytext=(-2, 10), textcoords="offset points",
                ha="left", va="bottom", fontsize=10, fontweight="bold",
                color=st.INK, annotation_clip=False)


def _bar_height(panel_h_in: float, n_rows: int) -> float:
    """棒の太さ（データ座標）。実寸で _MAX_BAR_PX を超えないように抑える。"""
    in_per_unit = panel_h_in / max(n_rows, 1)
    if in_per_unit <= 0:
        return _BAR
    return min(_BAR, (_MAX_BAR_PX / st.DPI) / in_per_unit)


def _segments_in_order(df: pl.DataFrame) -> list[tuple[str, str]]:
    """(segment_id, segment_name) を CSV の並び順（all が先頭）で返す。"""
    seen: dict[str, str] = {}
    for sid, sname in df.select(["segment_id", "segment_name"]).iter_rows():
        seen.setdefault(sid, sname)
    return list(seen.items())


def _companies_in_order(df: pl.DataFrame) -> list[tuple[str, str]]:
    """(company_id, company_name) を企業の固定スロット順で返す（色と順序を一致させる）。"""
    pairs = {cid: nm for cid, nm in df.select(["company_id", "company_name"]).unique().iter_rows()}
    return [(cid, pairs[cid]) for cid in sorted(pairs, key=st.company_slot)]


@register_chart("grant_lead_time")
def grant_lead_time(ctx: VizContext) -> list[Path]:
    glt = ctx.results.get("grant_lead_time")
    if glt is None or glt.height == 0:
        return []
    paths: list[Path] = []
    for fn in (_by_field, _censoring):
        p = fn(ctx, glt)
        if p:
            paths.append(p)
    return paths


# ---------------------------------------------------------------- 1枚目 ----
def _by_field(ctx: VizContext, glt: pl.DataFrame) -> Path | None:
    """事業別 企業比較（1行=1事業 / 左列=リードタイム中央値・右列=権利化率）。"""
    jp = ctx.jp_ok
    pooled = glt.filter((pl.col("cohort") == "pooled") & pl.col("grant_months_median").is_not_null())
    if pooled.height == 0:
        return None

    segments = _segments_in_order(pooled)
    companies = _companies_in_order(pooled)
    if not segments or not companies:
        return None

    panel_h = max(0.26 * len(companies), 0.95)
    fig, axes, _free = st.page_multiples(2 * len(segments), ncols=2, panel_h=panel_h)
    bar = _bar_height(panel_h, len(companies))

    lookup = {(r["segment_id"], r["company_id"]): r for r in pooled.iter_rows(named=True)}
    labels = [ctx.label(cid, cname) for cid, cname in companies]
    # y座標は上から企業スロット順（matplotlib は下が原点なので反転して置く）
    ypos = list(range(len(companies)))[::-1]

    x_month = float(pooled.get_column("grant_months_median").max() or 1.0) * 1.18
    x_rate = min(1.0, float(pooled.get_column("grant_rate").max() or 1.0) * 1.20)

    for si, (sid, sname) in enumerate(segments):
        ax_m, ax_r = axes[2 * si], axes[2 * si + 1]
        best: tuple[float, float] | None = None  # (months, y)
        for (cid, _cn), yy in zip(companies, ypos):
            rec = lookup.get((sid, cid))
            if rec is None:
                continue
            color = st.company_color(cid)
            if rec["grant_months_median"] is not None:
                m = rec["grant_months_median"]
                ax_m.barh(yy, m, height=bar, color=color)
                if best is None or m < best[0]:
                    best = (m, yy)
            if rec["grant_rate"] is not None:
                ax_r.barh(yy, rec["grant_rate"], height=bar, color=color)

        # 各事業の「最速」1本だけ値を直接ラベル（全点には振らない）。社名は
        # y軸目盛りが担うので繰り返さない。棒の外側に置き、文字を棒に被せない。
        if best is not None:
            ax_m.annotate(f"{best[0]:.0f}" + ("ヶ月" if jp else "mo"), (best[0], best[1]),
                          xytext=(6, 0), textcoords="offset points", va="center", ha="left",
                          fontsize=9, color=st.INK_SECONDARY, annotation_clip=False)

        for ax, xmax in ((ax_m, x_month), (ax_r, x_rate)):
            ax.set_ylim(-0.7, len(companies) - 0.3)
            ax.set_xlim(0, xmax)
            st.style_axes(ax, grid="x", baseline="left")
        ax_m.set_yticks(ypos)
        ax_m.set_yticklabels(labels, fontsize=9, color=st.INK_SECONDARY)
        ax_m.xaxis.set_major_locator(MaxNLocator(nbins=4, integer=True, steps=[1, 2, 5, 10]))
        ax_r.set_yticks([])
        st.percent_axis(ax_r, "x")
        ax_r.xaxis.set_major_locator(MaxNLocator(nbins=4))
        # 事業が1つだけ（--field 実行）のときは題に事業名が入るのでパネル見出しは省く
        if len(segments) > 1:
            _panel_label(ax_m, sname if jp else sid)

        # x目盛りは最下段だけ（各段に出すと目盛りの帯が5本走って読みにくい）。
        # 列の意味は副題で説明する（軸注記にすると左下でフッターと衝突する）。
        if not st.is_bottom_panel(fig, 2 * si):
            ax_m.set_xticklabels([])
            ax_r.set_xticklabels([])

    as_of = glt.get_column("as_of_date")[0]
    yr_lo = pooled.get_column("year_from").min()
    yr_hi = pooled.get_column("year_to").max()
    many = len(segments) > 1
    if jp:
        head = ("事業別 " if many else "") + "権利化スピードと権利化率（出願→登録）"
        sub = "左＝リードタイム中央値（月・短いほど速い）／ 右＝権利化率（登録済み÷出願件数・高いほど通している）"
        foot = f"出願年 {yr_lo}–{yr_hi}（打ち切り年は除外）・基準日 {as_of} ・ CSV grant_lead_time.csv"
    else:
        head = "Time-to-grant and grant rate" + (" by business" if many else "")
        sub = "left = median months to grant (shorter is faster) / right = grant rate (higher is better)"
        foot = f"application years {yr_lo}-{yr_hi}, as of {as_of}"
    st.header(fig, head + ctx.title_suffix, sub=sub)
    st.footer(fig, foot)

    p = ctx.fig_dir / "grant_lead_time_by_field.png"
    p.parent.mkdir(parents=True, exist_ok=True)
    return st.save(fig, p)


# ---------------------------------------------------------------- 2枚目 ----
def _censoring(ctx: VizContext, glt: pl.DataFrame) -> Path | None:
    """打ち切り診断（出願年×3指標、x軸共有の3段）。"""
    jp = ctx.jp_ok
    seg_ids = glt.get_column("segment_id").to_list()
    seg = "all" if "all" in seg_ids else seg_ids[0]
    yr = glt.filter((pl.col("segment_id") == seg) & (pl.col("cohort") == "year")).sort("application_year")
    if yr.height == 0:
        return None

    hz_col = next((c for c in ("granted_within_36m", "granted_within_60m") if c in yr.columns), None)
    panels: list[tuple[str, str, bool]] = [
        ("grant_months_median", "①権利化リードタイム中央値（月）" if jp else "1. median months to grant", False),
        ("grant_rate", "②権利化率（登録済み÷出願件数）" if jp else "2. grant rate", True),
    ]
    if hz_col:
        n = hz_col.removeprefix("granted_within_").removesuffix("m")
        panels.append((hz_col, f"③{n}ヶ月以内に登録された割合" if jp else f"3. granted within {n} months", True))

    companies = _companies_in_order(yr)

    # 版面: style.page の用紙（右レール付き）を借り、プロット領域を3段に分ける。
    # x軸を共有した縦3段は page_multiples(ncols=1) では作れないので、page の
    # 余白・レール定義をそのまま使って段組みだけ自前で切る。
    panel_h, gap, pad_b = 1.55, 0.42, st.PAD_B
    height = st.PAD_T + panel_h * len(panels) + gap * (len(panels) - 1) + pad_b
    fig, ax0 = st.page(height=height, rail=True, pad_b=pad_b)
    meta = fig._page
    x0, w = meta["pad_l"] / meta["width"], meta["plot_w"] / meta["width"]
    fig.delaxes(ax0)
    axes = []
    for i in range(len(panels)):
        y0 = (height - st.PAD_T - panel_h - i * (panel_h + gap)) / height
        ax = fig.add_axes([x0, y0, w, panel_h / height])
        ax.set_facecolor(st.SURFACE)
        axes.append(ax)

    years = yr.get_column("application_year").unique().to_list()
    x_lo, x_hi = min(years), max(years)
    cens_years = yr.filter(pl.col("censored")).get_column("application_year").to_list()
    cens_from = min(cens_years) if cens_years else None

    for ax, (col, ylab, is_pct) in zip(axes, panels):
        if cens_from is not None:
            ax.axvspan(cens_from - 0.5, x_hi + 0.5, color=st.GRID, alpha=0.5, zorder=0, linewidth=0)
        for cid, cname in companies:
            cdf = yr.filter(pl.col("company_id") == cid).sort("application_year")
            xs = cdf.get_column("application_year").to_list()
            ys = cdf.get_column(col).to_list()
            cens = cdf.get_column("censored").to_list()
            color = st.company_color(cid)
            solid = [(x, v) for x, v, c in zip(xs, ys, cens) if not c and v is not None]
            # 打ち切り域は淡く（破線は使わない）。境界の1点を両方に入れて線を繋ぐ。
            first = next((i for i, c in enumerate(cens) if c), None)
            faint = ([(xs[i], ys[i]) for i in range(max(first - 1, 0), len(xs)) if ys[i] is not None]
                     if first is not None else [])
            if solid:
                ax.plot([p[0] for p in solid], [p[1] for p in solid],
                        color=color, linewidth=1.8, solid_capstyle="round")
            if faint:
                ax.plot([p[0] for p in faint], [p[1] for p in faint],
                        color=color, linewidth=1.8, alpha=0.28, solid_capstyle="round")
            # マーカーは終点のみ（全点に打つと「Excelのマーカー付き折れ線」になる）
            last = (faint or solid)
            if last:
                st.line_end(ax, last[-1][0], last[-1][1], color, st.company_marker(cid))
        ax.set_xlim(x_lo - 0.4, x_hi + 0.5)
        if is_pct:
            st.percent_axis(ax, "y")
            ax.set_ylim(0, 1.03)
        else:
            ax.margins(y=0.18)
            ax.yaxis.set_major_locator(MaxNLocator(nbins=4, integer=True, steps=[1, 2, 5, 10]))
        st.style_axes(ax, grid="y")
        _panel_label(ax, ylab)

    step = 2 if (x_hi - x_lo) > 8 else 1
    ticks = [y for y in range(x_lo, x_hi + 1) if (y - x_lo) % step == 0]
    for i, ax in enumerate(axes):
        ax.set_xticks(ticks)
        if i < len(axes) - 1:
            ax.set_xticklabels([])
    st.axis_note(axes[-1], x_text=("出願年" if jp else "application year"))

    if cens_from is not None:
        axes[0].annotate(
            ("打ち切り域" if jp else "censored"),
            xy=(cens_from, 1), xycoords=("data", "axes fraction"),
            xytext=(4, -10), textcoords="offset points",
            fontsize=8.5, color=st.INK_MUTED, ha="left", va="top",
        )
    # 凡例は右レールへ（枠付きの凡例箱は置かない）
    st.series_key(fig, [(ctx.label(cid, cn), st.company_color(cid)) for cid, cn in companies])

    hz = glt.get_column("censor_horizon_months")[0]
    as_of = glt.get_column("as_of_date")[0]
    st.header(
        fig,
        ("「最近ほど速い」は錯覚 ─ 権利化リードタイムの打ち切り診断" if jp
         else "Right-censoring check for time-to-grant") + ctx.title_suffix,
        sub=("①が近年ほど短く見えるのは②がまだ埋まっていないから。年次比較に使えるのは③だけ" if jp
             else "panel 1 dips only because panel 2 is incomplete; compare years with panel 3"),
    )
    st.footer(fig, (
        f"網掛け＝打ち切り域（出願から{hz:.0f}ヶ月の観測が済んでいない年）・基準日 {as_of}" if jp
        else f"shaded = censored (less than {hz:.0f} months observed), as of {as_of}"
    ))

    p = ctx.fig_dir / "grant_lead_time_censoring.png"
    p.parent.mkdir(parents=True, exist_ok=True)
    return st.save(fig, p)
