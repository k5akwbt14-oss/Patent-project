"""chart: ライフサイクル2種。

(1) 技術ライフサイクル（軌跡図）
    x=出願件数 / y=参入企業数 を年で結んだ軌跡。分野ごとの small multiples。
    右上へ向かえば成長、右へ寝れば成熟、左下へ戻れば衰退。
    件数だけの折れ線では「成長」と「成熟」が区別できないので2軸で見る。

(2) 権利のライフサイクル（到達曲線）
    出願からの経過月数に対する「公開済み率」「登録済み率」。企業ごとの small multiples。
    分母は各時点で観測できている出願だけ（打ち切りを混ぜない）。
"""
from __future__ import annotations

from pathlib import Path

import polars as pl

from . import style as st
from .registry import VizContext, register_chart

_STAGE_NOTE = "成長期=件数も参入も増 / 成熟期=件数増・参入横ばい / 再編期=件数減・参入残 / 衰退期=両方減"


@register_chart("tech_lifecycle")
def tech_lifecycle_chart(ctx: VizContext) -> list[Path]:
    tl = ctx.results.get("tech_lifecycle")
    if tl is None or tl.height == 0:
        return []
    # 全分野(all)は業界合計なので軌跡としては情報が薄い。分野別だけを並べる。
    segs = [s for s in tl.get_column("segment_id").unique().to_list() if s != "all"]
    segs = sorted(segs, key=lambda s: -tl.filter(pl.col("segment_id") == s)
                  .get_column("applications").sum())
    if not segs:
        segs = ["all"]
    jp = ctx.jp_ok

    fig, axes, free = st.page_multiples(len(segs), ncols=2, panel_h=2.15)
    xs_all = tl.filter(pl.col("segment_id").is_in(segs)).get_column("applications").to_list()
    ys_all = tl.filter(pl.col("segment_id").is_in(segs)).get_column("applicants").to_list()
    xpad = (max(xs_all) - min(xs_all)) * 0.14 or 1.0
    ypad = (max(ys_all) - min(ys_all)) * 0.18 or 1.0
    xlim = (max(0, min(xs_all) - xpad), max(xs_all) + xpad)
    ylim = (max(0, min(ys_all) - ypad), max(ys_all) + ypad)

    color = st.CATEGORICAL[0]
    for idx, seg in enumerate(segs):
        ax = axes[idx]
        g = tl.filter(pl.col("segment_id") == seg).sort("year")
        ax.set_xlim(*xlim)
        ax.set_ylim(*ylim)
        xs = g.get_column("applications").to_list()
        ys = g.get_column("applicants").to_list()
        years = g.get_column("year").to_list()
        inc = g.get_column("incomplete").to_list()
        ax.plot(xs, ys, color=st.GRID, linewidth=1.4, zorder=1, solid_capstyle="round")
        for x, y, bad in zip(xs, ys, inc):
            # 未確定年(直近)は白抜き。塗り潰しと混ぜると「最近は縮小」と誤読される
            ax.plot([x], [y], marker="o", markersize=5.2, zorder=3, linestyle="none",
                    color=(st.SURFACE if bad else color),
                    markeredgecolor=(color if bad else st.SURFACE), markeredgewidth=1.3)
        # 始点と終点にだけ年を置く。同じ位置に戻ってくる分野があるので上下に振り分ける
        for i, dy in ((0, -11), (len(years) - 1, 8)):
            ax.annotate(str(years[i]), (xs[i], ys[i]), xytext=(6, dy),
                        textcoords="offset points", fontsize=8.5, color=st.INK_MUTED,
                        annotation_clip=False)
        stage = g.get_column("stage")[0]
        name = g.get_column("segment_name")[0] if jp else seg
        ax.text(0, 1.07, f"{name}", transform=ax.transAxes, ha="left", va="bottom",
                fontsize=10.5, fontweight="bold", color=st.INK)
        if stage:
            ax.text(1.0, 1.07, stage, transform=ax.transAxes, ha="right", va="bottom",
                    fontsize=9.5, color=st.INK_SECONDARY)
        st.style_axes(ax, grid="y")
        # small multiples では軸注記をパネルごとに置くと題と衝突する。
        # 軸の意味は副題に1回だけ書く（繰り返しは版面を汚す）。
        if not st.is_left_panel(fig, idx):
            ax.set_yticklabels([])
        if not st.is_bottom_panel(fig, idx):
            ax.set_xticklabels([])
    if free:
        x, y, w, h = free[0]
        fig.text(x, y + h * 1.05, ("読み方" if jp else "how to read"), ha="left", va="top",
                 fontsize=9, color=st.INK_MUTED)
        fig.text(x, y + h * 1.05 - 0.30 / fig.get_figheight(),
                 ("横=出願件数、縦=参入企業数。\n点は年、線は時間の順路。\n右上へ向かう＝成長。\n右へ寝る＝成熟（件数は\n増えるが顔ぶれは増えない）。\n白抜きの点は未確定年。"
                  if jp else "x = applications, y = distinct applicants"),
                 ha="left", va="top", fontsize=9, color=st.INK_SECONDARY, linespacing=1.65)
    st.header(
        fig,
        ("技術ライフサイクル（分野は今どの段階か）" if jp else "Technology life cycle") + ctx.title_suffix,
        sub=("横=出願件数 / 縦=参入企業数。点は年、線は時間の順路。件数だけでは成長と成熟が区別できない"
             if jp else "trajectory of applications x distinct applicants"),
    )
    st.footer(fig, (
        f"{_STAGE_NOTE} ・ 参入企業数は全出願人（対象5社に限らない） ・ 数値はCSV tech_lifecycle.csv"
        if jp else "distinct applicants across all companies"
    ))
    p = ctx.fig_dir / "tech_lifecycle.png"
    st.save(fig, p)
    return [p]


@register_chart("rights_lifecycle")
def rights_lifecycle_chart(ctx: VizContext) -> list[Path]:
    rl = ctx.results.get("rights_lifecycle")
    if rl is None or rl.height == 0:
        return []
    jp = ctx.jp_ok
    cids = sorted(rl.get_column("company_id").unique().to_list(), key=st.company_slot)
    id2name = {r[0]: r[1] for r in rl.select(["company_id", "company_name"]).unique().iter_rows()}

    fig, axes, free = st.page_multiples(len(cids), ncols=2, panel_h=1.95)
    xmax = rl.get_column("months").max()
    # 系列は「段階」であって企業ではないので、企業色ではなくオーディナル（濃淡）で示す
    c_pub, c_reg = st.ORDINAL_BLUE[2], st.ORDINAL_BLUE[0]
    # x軸の単位注記は「右列の最下段パネル」に1回だけ置く。ページ最下段（左列）の
    # パネルに置くと、フッターと同じベースラインの左寄り位置に来て長い注記と潰し合う
    # （フッターの右側予約はページ右端の注記を想定していて、左列の右端は守れない）。
    note_idx = max((i for i in range(len(cids))
                    if st.is_bottom_panel(fig, i) and not st.is_left_panel(fig, i)),
                   default=None)
    for idx, cid in enumerate(cids):
        ax = axes[idx]
        g = rl.filter(pl.col("company_id") == cid).sort("months")
        m = g.get_column("months").to_list()
        pub = g.get_column("published_rate").to_list()
        reg = g.get_column("granted_rate").to_list()
        ax.set_xlim(0, xmax)
        ax.set_ylim(0, 1.02)
        ax.fill_between(m, pub, color=c_pub, alpha=0.30, linewidth=0, zorder=1)
        ax.fill_between(m, reg, color=c_reg, alpha=0.45, linewidth=0, zorder=2)
        ax.plot(m, pub, color=c_pub, linewidth=1.6, zorder=3)
        ax.plot(m, reg, color=c_reg, linewidth=1.8, zorder=4)
        # 企業の識別は題の左のチップ（色は企業に固定というルールを崩さない）。
        # マークと文字を重ねないよう、文字は必ずマーク幅ぶん右から始める。
        ax.plot([0.006], [1.105], marker=st.company_marker(cid), markersize=6,
                color=st.company_color(cid), transform=ax.transAxes, clip_on=False,
                linestyle="none")
        ax.text(0.035, 1.06, ctx.label(cid, id2name.get(cid, cid)), transform=ax.transAxes,
                ha="left", va="bottom", fontsize=10.5, fontweight="bold", color=st.INK)
        st.percent_axis(ax, "y")
        st.style_axes(ax, grid="y")
        if not st.is_left_panel(fig, idx):
            ax.set_yticklabels([])
        if st.is_bottom_panel(fig, idx):
            if idx == note_idx:
                st.axis_note(ax, x_text=("出願からの経過月数" if jp else "months since filing"))
        else:
            ax.set_xticklabels([])
    if free:
        x, y, w, h = free[0]
        st.series_key(
            fig,
            [("公開済み" if jp else "published", c_pub), ("登録済み" if jp else "granted", c_reg)],
            top=y + h * 1.05, x=x, title=("到達段階" if jp else "stage"),
        )
        fig.text(x, y + h * 1.05 - 0.92 / fig.get_figheight(),
                 ("分母は各時点で\nその月数ぶん観測\nできている出願のみ。\n（まだ経っていない\n案件を『起きなかった』\nと数えない）"
                  if jp else "denominator = applications\nobserved for that long"),
                 ha="left", va="top", fontsize=9, color=st.INK_SECONDARY, linespacing=1.6)
    st.header(
        fig,
        ("権利のライフサイクル（出願はどこまで進むか）" if jp else "Rights life cycle") + ctx.title_suffix,
        sub=("出願からの経過月数に対する到達率。上の面=公開済み、濃い面=登録済み"
             if jp else "cumulative reach by months since filing"),
    )
    st.footer(fig, (
        "存続期間満了・年金不納による消滅は経過情報が未入手のため未描画 ・ "
        "数値はCSV rights_lifecycle.csv"
        if jp else "lapse/expiry not yet available"
    ))
    p = ctx.fig_dir / "rights_lifecycle.png"
    st.save(fig, p)
    return [p]
