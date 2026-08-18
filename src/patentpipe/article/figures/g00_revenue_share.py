"""G0 セグメント別 売上構成比の推移（折れ線3本）。記事の冒頭に置く。

「いま何で売っている会社か」を読者に最初に掴ませる図。特許側の図（G1以降）は
すべて事業セグメントを土俵にしているので、その土俵の**現在のかたち**を
先に見せておかないと、以降の構成比が読めない。

## 開始年はデータから決める（実質 FY2016）
第3セグメント（ライフサイエンス→ヒューマンライフ）が報告セグメントになったのは
FY2016。それ以前は2本しか引けないので、**全セグメントが揃う最初の年**から描く。
「2016」と年を決め打ちにはしない（別の会社・別のCSVに流用したとき嘘になる）。

## 会計基準の境界（今は跨がないが、将来伸ばすときの地雷）
FY2013以前はJGAAP、FY2014以降はIFRS（移行日 2013-04-01）。IFRS移行で
売上収益の定義自体が変わるので、**この境界を跨いだ連続線を引いてはいけない**
（`IFRS_FROM_FY` を見て警告を出す）。出典: data/ir/nitto_denko_segments.README.md §3。

## 組替（ここを黙ると「線が動いた＝事業が動いた」と誤読される）
日東電工はほぼ毎年セグメントを組み替えている。特に
  - FY2019: プロセス材料をオプトロニクス→インダストリアルテープへ移管
  - FY2022: ライフサイエンス→「ヒューマンライフ」へ改称・再編
            （メンブレン＋Mondi買収のパーソナルケア材料を統合）
の2つは線の段差として見える。CSVは**各年度の当初開示値**（遡及組替なし）なので、
段差には区分変更ぶんが混ざる。図では境界に縦ヘアラインを立て、脚注と warnings で
中身を書く。

## 分母
構成比の分母は**連結売上収益の合計**（「その他」「調整額」を含む全行の合計）。
3セグメント合計で割ると「3事業で会社のほぼ全部」という事実が見えなくなるし、
同じ記事の G6 も連結合計で割っている（図ごとに分母が変わると突合できない）。
このため**3本の合計は100%にならない**（脚注に明示）。
"""
from __future__ import annotations

import polars as pl

from ...viz import style
from .. import segments as seg
from ..registry import FigureResult, register_figure
from .g01_segment_share import _STACK_ORDER, _color

# JGAAP→IFRS の境界。FY2013以前とFY2014以降は「売上」の定義が違う（README §3）。
# 現状の描画開始はFY2016なので跨がないが、将来 pre-FY2016 へ伸ばしたら警告する。
IFRS_FROM_FY = 2014

# 主要なセグメント組替（README §3 から転記。データからは検出できないので手で持つ）。
# キーは**新区分が最初に適用された年度**。縦線はその年度の直前（year - 0.5）に立てる。
_RECLASS = {
    2019: ("組替", "プロセス材料をオプトロニクス→インダストリアルテープへ移管"),
    2022: ("組替・再編", "「ライフサイエンス」を「ヒューマンライフ」へ改称・再編"
                        "（メンブレン＋パーソナルケア材料〔Mondi買収〕を統合）"),
}


@register_figure("G0", "セグメント別 売上構成比の推移", priority=0)
def g0(ctx) -> FigureResult | None:
    if ctx.ir is None:
        return None

    # IRの過去呼称（ライフサイエンス等）を現行セグメント名へ寄せる。
    # 元の呼称は捨てずに列で残す（CSVで「その年に何と呼ばれていたか」を追えるように）。
    from .. import ir as ir_mod

    raw = ctx.ir.with_columns(pl.col("segment").alias("segment_as_reported"))
    aligned, unknown = ir_mod.align_to_segment_map(raw, ctx.smap)

    # 描く系列 = 対応表のセグメント（積み上げ図 G1 と同じ順・同じ色）
    sids = [s for s in _STACK_ORDER
            if s != seg.OTHER_ID and s in {x.id for x in ctx.smap.segments}]
    names = [ctx.smap.name_of(s) for s in sids]
    if not sids:
        return None

    # 分母 = 連結売上収益（その他・調整額を含む全行の合計。README曰く連結計上額と
    # 最大3百万円の丸めズレがあるが補正しない）
    totals = (aligned.drop_nulls("revenue_million_jpy")
              .group_by("fiscal_year")
              .agg(pl.col("revenue_million_jpy").sum().alias("denominator_million_jpy")))

    # 描く年 = **全セグメントの売上が揃っている年**だけ。第3セグメント新設(FY2016)より
    # 前は自動的に落ちる。年を決め打ちにしない（データが差し替わっても嘘にならない）。
    per_seg = (aligned.filter(pl.col("segment").is_in(names))
               .drop_nulls("revenue_million_jpy")
               .group_by("fiscal_year", "segment")
               .agg(pl.col("revenue_million_jpy").sum().alias("revenue")))
    ok = (per_seg.group_by("fiscal_year")
          .agg(pl.col("segment").n_unique().alias("nseg"))
          .filter(pl.col("nseg") == len(names))
          .get_column("fiscal_year").sort().to_list())
    if not ok:
        return None
    y0, y1 = int(min(ok)), int(max(ok))
    years = list(range(y0, y1 + 1))
    gaps = [y for y in years if y not in ok]

    shares = (per_seg.join(totals, on="fiscal_year", how="left")
              .with_columns((pl.col("revenue")
                             / pl.col("denominator_million_jpy")).alias("share")))

    series: dict[str, list[float]] = {}
    for name in names:
        m = {int(r["fiscal_year"]): float(r["share"])
             for r in shares.filter(pl.col("segment") == name).iter_rows(named=True)}
        series[name] = [m.get(y, float("nan")) for y in years]

    # ---- 版面 --------------------------------------------------------------
    fig, ax = style.page(height=4.2)
    max_share = max(v for vals in series.values() for v in vals if v == v)
    hi = max(0.6, (int(max_share * 10) + 1) / 10)  # 1割刻みで頭上を空ける

    # 組替の境界に縦ヘアライン。新区分の最初の年度の**直前**に立てる
    # （FY2018までとFY2019からで区分が違う、という意味の線）。
    for ry, (short, _detail) in sorted(_RECLASS.items()):
        if y0 < ry <= y1:
            ax.axvline(ry - 0.5, color=style.GRID, linewidth=0.9, zorder=1)
            # 素で置くと縦線が文字を貫いて取り消し線に見える。地色の箱で文字を浮かせる
            # （g01 が斜線帯の上でやっているのと同じ手当て）
            ax.text(ry - 0.5, 0.985, f"FY{ry} {short}",
                    transform=ax.get_xaxis_transform(), ha="center", va="top",
                    fontsize=8, color=style.INK_MUTED, zorder=6,
                    bbox=dict(facecolor=style.SURFACE, edgecolor="none",
                              boxstyle="round,pad=0.25"))

    for i, (sid, name) in enumerate(zip(sids, names)):
        col = _color(sid, i)
        ax.plot(years, series[name], color=col, zorder=3)
        # マーカーは終点のみ（全点に打つと Excel の折れ線になる）。
        # 形状はセグメントに固定（色が判別できない読者への副次エンコード）
        style.line_end(ax, years[-1], series[name][-1], col,
                       marker=style.MARKERS[_STACK_ORDER.index(sid)])

    ax.set_xlim(y0 - 0.35, y1)   # 右端に終点を寄せる（rail_labels の前提）
    ax.set_ylim(0, hi)
    ticks = [t / 10 for t in range(0, int(hi * 10) + 1, 2)]
    ax.set_yticks(ticks)
    ax.set_yticklabels([f"{t * 100:.0f}" if t < ticks[-1] else f"{t * 100:.0f}%"
                        for t in ticks])
    ax.set_xticks(style.year_ticks(years, ax))
    style.style_axes(ax, grid="y", baseline="bottom")
    style.axis_note(ax, x_text="年度（FY・3月期決算）")

    # 直接ラベル（凡例箱は作らずレールへ）。ラベルに終値も入れて図から数字が読めるように
    entries = [(series[name][-1], f"{name} {series[name][-1] * 100:.0f}%",
                _color(sid, i))
               for i, (sid, name) in enumerate(zip(sids, names))]
    style.rail_labels(ax, entries, fontsize=9.5, min_gap_pt=17.0)

    style.header(
        fig, f"{ctx.config.company}｜何で売っている会社か — セグメント別売上構成比",
        f"外部顧客からの売上収益ベース ／ FY{y0}–FY{y1}（FY{y1}={y1 + 1}年3月期）／ "
        f"第3セグメントはFY2016新設・FY2022改称")
    style.footer(
        fig,
        "出所: 有価証券報告書のセグメント情報（各年度の当初開示値。過年度への遡及組替はしていない） ・ "
        "分母は連結売上収益（その他・調整額を含む合計）のため3本の合計は100%にならない ・ "
        "縦線はセグメント組替。線の動きの一部は事業の実勢ではなく区分変更による",
        max_lines=3)

    paths = style.save_article(fig, ctx.fig_dir() / "g00_revenue_share")

    # ---- 出力表 ------------------------------------------------------------
    # 図に出ない年（FY2015以前）も落とさない。「なぜ描いていないか」を検証できるように
    # `drawn` 列と、その年の当時の呼称（segment_as_reported）を残す。
    table = (aligned.join(totals, on="fiscal_year", how="left")
             .with_columns(
                 (pl.col("revenue_million_jpy")
                  / pl.col("denominator_million_jpy")).alias("share"),
                 (pl.col("fiscal_year").is_in(ok)
                  & pl.col("segment").is_in(names)).alias("drawn"))
             .select("fiscal_year", "segment", "segment_as_reported",
                     "revenue_million_jpy", "denominator_million_jpy",
                     "share", "drawn")
             .sort(["fiscal_year", "segment"]))

    warnings: list[str] = []
    for ry, (_short, detail) in sorted(_RECLASS.items()):
        if y0 < ry <= y1:
            warnings.append(f"FY{ry}: {detail}。前年からの段差の一部は区分変更による")
    warnings.append("第3セグメントのFY2016–2021の呼称は「ライフサイエンス」。"
                    "図では現行名「ヒューマンライフ」の線として連続で描いた")
    warnings.append("このほかFY2017・FY2023・FY2024にも小規模な移管がある"
                    "（data/ir/nitto_denko_segments.README.md §3）")
    if gaps:
        warnings.append(f"{', '.join(f'FY{y}' for y in gaps)} は全セグメントの値が"
                        f"揃わないため線が途切れている")
    if y0 < IFRS_FROM_FY:
        warnings.append(f"FY{IFRS_FROM_FY - 1}以前はJGAAP・FY{IFRS_FROM_FY}以降はIFRSで"
                        f"売上の定義が違う。この線は会計基準の境界を跨いでおり比較できない")
    unk_years = (aligned.filter(pl.col("segment").is_in(unknown)
                                & pl.col("fiscal_year").is_in(ok))
                 .get_column("fiscal_year").unique().sort().to_list()) if unknown else []
    if unk_years:
        warnings.append(f"対応表に無いセグメント名が {', '.join(f'FY{y}' for y in unk_years)} "
                        f"にある（分母には含めたが線にしていない）: {', '.join(unknown)}")

    last = {name: series[name][-1] for name in names}
    ranked = sorted(last.items(), key=lambda kv: kv[1], reverse=True)
    caption = (f"{ctx.config.company}の外部顧客からの売上収益に占める各報告セグメントの比率"
               f"（分母は連結合計）。FY{y1}は "
               + "・".join(f"{n} {v * 100:.0f}%" for n, v in ranked)
               + f"。FY2022のヒューマンライフの段差は改称・再編（組替＋買収）によるもの。")
    return FigureResult(paths=paths, table=table, caption=caption, warnings=warnings)
