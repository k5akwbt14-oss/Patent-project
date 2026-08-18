"""G2 利益と特許の対比（上下2段の折れ線・**実数**）。**記事の核**。

「利益の9割を稼ぐ事業に、特許は集中していなかった」という仮説を検証する図。
上段にセグメント別の営業利益（億円）、下段に同じセグメントへ割り当てた
特許出願の件数（実数）を、**同じ年軸・同じ色**で重ねる。ズレていればそこが論点になる。

## なぜ構成比の積み上げ棒をやめたか（2026-08-17 作り替え）
旧版は左右に100%積み上げ棒（左=利益構成比 / 右=特許構成比）を並べていたが、
構成比では「オプトロニクスは利益では大きいが出願は**少ない**」という量の話が消える。
比率は分母が動くと勝手に動く。実数の折れ線なら、利益の山と出願の山が
**別の場所にある**ことがそのまま見える。ついでに旧版の2つの無理も消えた:
- 100%積み上げに負の値は載らないので赤字セグメントを黙って外していた
  → 折れ線は0を下回って**そのまま描ける**
- 棒の年は飛び飛び（直近10年+20/30年前）だった → 連続した年軸で描ける

## この図が成立するための前提（どれか欠けたら描かない）
1. IRのセグメント別営業利益が `data/ir/<company>_segments.csv` にある
2. IRのセグメント名が対応表（`config/segments/<company>.yaml`）の名前と一致する
3. その年の特許に分類が付いている（分類率が `MIN_CLASSIFIED` 以上）

## データのある年が上下で違う
日東電工の FY2009 以前は 工業用材料/電子材料/機能材料 という**別の区分**で、
公式な旧→新対応表が開示されていない。寄らない名前を含む年は利益側から丸ごと落とす。
特許側も分類率が足りない年は描かない。**無い年は線を繋がない**（NaNで切る。
黙って直線で埋めると「その間もこう推移した」という嘘になる）。

## 直近の件数は実勢より低い（網掛け）
出願は原則1年6か月後に公開されるので直近2年は必ず欠ける。さらにこの図は
分類が付いた出願しか数えられず、直近は分類の付与率も下がる（2023年78%など）。
どちらかが効く年は `incomplete_band` の網掛けで「打ち切り」と宣言する
（G5 と同じ流儀。実線のまま描くと「出願をやめた」に読める）。
"""
from __future__ import annotations

import math

import polars as pl
from matplotlib.ticker import MaxNLocator

from ...viz import style
from .. import ir as ir_mod
from .. import segments as seg
from ..registry import FigureResult, register_figure
from .g01_segment_share import MIN_APPS, MIN_CLASSIFIED, _STACK_ORDER, _color

# 件数（実数）を信用する分類付与率の下限。構成比なら6割付いていれば読めるが
# （G1 の MIN_CLASSIFIED）、実数は付与率がそのまま掛かる。9割を切る年が
# 末尾に続く区間は「打ち切り」として網掛けに含める。
COUNT_TRUSTED_SHARE = 0.90

# 上下パネルの間の余白（インチ）。x軸を共有するので詰めすぎると目盛りが刺さる
PANEL_GUTTER = 0.62


@register_figure("G2", "利益と特許の対比（実数の折れ線）", priority=2)
def g2(ctx) -> FigureResult | None:
    if ctx.ir is None:
        return None
    # IR側の名前を先に寄せる。日東電工は FY2016 に「ライフサイエンス」を新設し
    # FY2022 に「ヒューマンライフ」へ改称しているので、寄せないと同じ事業が
    # 別セグメントとして2本の色に割れる。
    aligned, unknown = ir_mod.align_to_segment_map(ctx.ir, ctx.smap)
    # 赤字も描くので positive_only=False。構成比は使わない（この図は実数の図）
    profit = ir_mod.profit_composition(aligned, positive_only=False)
    if profit.height == 0:
        return None

    comp = seg.composition(ctx.frame, ctx.smap, classified_only=True)
    cov = ctx.coverage
    ok = set(cov.filter((pl.col("classified") >= MIN_APPS)
                        & (pl.col("classified_share") >= MIN_CLASSIFIED))
                .get_column("application_year").to_list())
    if not ok:
        return None

    # 現行区分に寄らない名前（FY2009以前の旧区分）を1つでも含む年は利益側から落とす。
    # 残すと、その年だけ知らないセグメントが別色で生えて対比が読めなくなる。
    lookup = ctx.smap.ir_lookup
    bad_years = set(ctx.ir.filter(~pl.col("segment").is_in(list(lookup) + list(ir_mod.ADJUSTMENT)))
                    .get_column("fiscal_year").to_list())
    ir_years = set(profit.get_column("fiscal_year").to_list()) - bad_years
    if not ir_years:
        return None

    # 年軸は「利益が現行区分で読める最初の年」から「上下どちらかにデータがある最後の年」。
    # 特許側は1991年から描けるが、利益の無い年を左に長く敷いても対比図としては空白が
    # 増えるだけなので、開始は利益側に合わせる（長期の特許推移は G1 が担当）。
    y0 = min(ir_years)
    y1 = max(max(ir_years), max(ok))
    years = list(range(y0, y1 + 1))

    pat = (comp.filter(pl.col("application_year").is_in([y for y in years if y in ok]))
               .select(pl.col("application_year").alias("year"),
                       pl.col("segment_name").alias("segment"),
                       pl.col("n").cast(pl.Int64).alias("value")))
    prof = (profit.filter(pl.col("fiscal_year").is_in(list(ir_years)))
            .select(pl.col("fiscal_year").alias("year"), "segment",
                    pl.col("profit").alias("value")))
    if pat.height == 0:
        return None

    # セグメント名 → 色。利益と特許で**同じ色**でないと対比図として読めない。
    # 色は G1 と同じ割り当て（記事内で色の意味を変えない）。順序は対応表の
    # priority、最後に「その他」。実際に描く名前だけを並べる。
    name2id = {s.name: s.id for s in ctx.smap.segments}
    drawn = set(prof.get_column("segment").to_list()) | set(pat.get_column("segment").to_list())
    order = [s.name for s in sorted(ctx.smap.segments, key=lambda s: _order(s.id))
             if s.name in drawn]
    order += sorted(n for n in drawn if n not in order and n != ctx.smap.other_name)
    if ctx.smap.other_name in drawn:
        order.append(ctx.smap.other_name)   # 残余は必ず最後（一度だけ）
    colors = {n: _color(name2id.get(n, ""), i) for i, n in enumerate(order)}
    colors[ctx.smap.other_name] = style.MUTED_FILL

    # 網掛けの起点は「公開ラグ（直近2年）」と「分類付与率が9割を切る末尾の年」の早い方。
    # 途中に一時的な低下があっても末尾に繋がっていなければ網掛けには含めない
    # （そこは gap として線が切れる）。
    cshare = {int(r["application_year"]): float(r["classified_share"] or 0.0)
              for r in cov.to_dicts()}
    band_from = y1 + 1
    for y in range(y1, y0 - 1, -1):
        if y >= ctx.incomplete_from or cshare.get(y, 0.0) < COUNT_TRUSTED_SHARE:
            band_from = y
        else:
            break

    # ---- 版面 --------------------------------------------------------------
    # page() で右レール付きの版面を確保し、プロット領域だけ上下2段に割る。
    # page_multiples はレールを持たないので、凡例の置き場が無くなる。
    fig, ax0 = style.page(height=6.6)
    ax0.remove()
    p = fig._page
    W, H = p["width"], p["height"]
    panel_h = (H - p["pad_t"] - p["pad_b"] - PANEL_GUTTER) / 2
    ax_p = fig.add_axes([p["pad_l"] / W, (p["pad_b"] + panel_h + PANEL_GUTTER) / H,
                         p["plot_w"] / W, panel_h / H])
    ax_n = fig.add_axes([p["pad_l"] / W, p["pad_b"] / H, p["plot_w"] / W, panel_h / H])
    for ax in (ax_p, ax_n):
        ax.set_facecolor(style.SURFACE)

    # 無い年は NaN。matplotlib は NaN で線を切るので、gap がそのまま隙間として出る
    def _series(df: pl.DataFrame, name: str, scale: float) -> list[float]:
        m = dict(zip(df.filter(pl.col("segment") == name).get_column("year").to_list(),
                     df.filter(pl.col("segment") == name).get_column("value").to_list()))
        return [m[y] * scale if y in m and m[y] is not None else math.nan for y in years]

    has_negative = False
    for i, name in enumerate(order):
        c = colors[name]
        marker = style.MARKERS[i % len(style.MARKERS)]
        # 上段: 営業利益。百万円 → 億円（÷100）。桁が4つ違う数字は読み替えられない
        pv = _series(prof, name, 0.01)
        if any(not math.isnan(v) for v in pv):
            ax_p.plot(years, pv, color=c, linewidth=1.8, solid_capstyle="round", zorder=3)
            last_i = max(j for j, v in enumerate(pv) if not math.isnan(v))
            style.line_end(ax_p, years[last_i], pv[last_i], c, marker)
            has_negative = has_negative or any(v < 0 for v in pv if not math.isnan(v))
        # 下段: 出願件数（実数）
        nv = _series(pat, name, 1.0)
        if any(not math.isnan(v) for v in nv):
            ax_n.plot(years, nv, color=c, linewidth=1.8, solid_capstyle="round", zorder=3)
            last_i = max(j for j, v in enumerate(nv) if not math.isnan(v))
            style.line_end(ax_n, years[last_i], nv[last_i], c, marker)

    # x軸は上下で完全共有。目盛りは同じ配列、ラベルは下段だけ（年を2回読ませない）
    ticks = style.year_ticks(years, ax_n)
    for ax in (ax_p, ax_n):
        ax.set_xlim(y0, y1)
        ax.set_xticks(ticks)
    # 赤字があると上段の下端は0ではない。パネル下端の基線と0の線が2本並ぶと
    # どちらが0か読めなくなるので、上段は基線を消して0の線だけを引く
    style.style_axes(ax_p, grid="y", baseline=None if has_negative else "bottom")
    style.style_axes(ax_n, grid="y")
    ax_p.set_xticklabels([])
    ax_n.set_ylim(bottom=0)  # 件数はゼロ基線から（途中始まりは差を誇張する）
    ax_n.yaxis.set_major_locator(MaxNLocator(nbins=6, integer=True, steps=[1, 2, 5, 10]))
    ax_p.yaxis.set_major_locator(MaxNLocator(nbins=6, steps=[1, 2, 5, 10]))
    if has_negative:
        # 赤字は0を割って描く。0の基線を引かないと「どこから下が赤字か」が読めない
        ax_p.axhline(0, color=style.BASELINE, linewidth=0.8, zorder=1)
    else:
        ax_p.set_ylim(bottom=0)

    # 未確定区間: 網掛け＋線を落とす（G5と同じ流儀）。特許側だけの話なので下段のみ。
    # 利益（IR）は公開ラグと無関係で、上段まで網掛けすると「利益も未確定」に読める
    if band_from <= y1:
        style.incomplete_band(ax_n, band_from, y1, label="未確定")
        style.dim_after(ax_n, band_from)

    st_note = "年（利益=会計年度／特許=出願年）"
    style.axis_note(ax_p, y_text="営業利益（億円）")
    style.axis_note(ax_n, y_text="特許出願（件）", x_text=st_note)

    style.series_key(fig, [(n, colors[n]) for n in order], title="セグメント")

    # 副題は版面幅に収まる長さで書く（はみ出すと右端が黙って切れる。実際に切れた）。
    # 出典（有価証券報告書）と出願年ベースの断りは caption と軸注記に置いてある
    style.header(
        fig, f"{ctx.config.company}｜稼いでいる事業と、発明が向いている事業",
        f"上段=セグメント別営業利益 ／ 下段=同セグメントの特許出願件数"
        f"（ともに実数） ／ {ctx.scope_label}")

    n = int(cov.filter(pl.col("application_year").is_in([y for y in years if y in ok]))
               .get_column("classified").sum())
    # フッターは折り返し前提で3行まで確保する（母集団＋n＋年度規約＋分母の性質）。
    # 会計年度の対応規約は caption と data/ir/*.README.md に詳しく書いてある。
    style.footer(fig, ctx.population_note(
        n, "会計年度は3月期（FY2016=2017年3月期） ・ 特許側=分類が付いた出願のみ"),
        max_lines=3)

    paths = style.save_article(fig, ctx.fig_dir() / "g02_profit_vs_patent")

    # CSVは突合のためにある。図に描いた実数をそのまま出す（単位も列で持つ）
    table = (
        prof.with_columns(pl.lit("営業利益").alias("kind"), pl.lit("百万円").alias("unit"))
        .vstack(pat.with_columns(pl.col("value").cast(pl.Float64),
                                 pl.lit("特許出願").alias("kind"), pl.lit("件").alias("unit")))
        .select("year", "kind", "segment", "value", "unit")
        .sort(["year", "kind", "segment"]))

    warnings = []
    if unknown:
        warnings.append(
            f"IRのセグメント名で対応表に無いもの: {', '.join(unknown)}。"
            f"日東電工はFY2009以前が別区分（公式な旧→新の対応表は開示されていない）"
            f"ので、{y0}年より前の利益は描いていない")
    pat_gaps = [y for y in years if y not in ok]
    if pat_gaps:
        warnings.append(f"{', '.join(map(str, pat_gaps))}年は分類率が{MIN_CLASSIFIED:.0%}未満か"
                        f"母数{MIN_APPS}件未満のため特許側を描いていない（線は繋いでいない）")
    prof_gaps = [y for y in years if y not in ir_years]
    if prof_gaps:
        warnings.append(f"{', '.join(map(str, prof_gaps))}年は利益側のデータが無い"
                        f"（線は繋いでいない）")
    if has_negative:
        warnings.append("赤字セグメントは0を下回る線でそのまま描いた"
                        "（旧版の100%積み上げでは構成比から除外していた）")
    if band_from <= y1:
        warnings.append(
            f"{band_from}年以降の特許側は未公開ぶんの未収録と分類付与率の低下で"
            f"件数が実勢より低い（網掛け）。この区間の下降は打ち切りであって実勢ではない")
    # 「その他」は上下で意味が違う。同じ色に見えるので必ず断る。
    if ctx.smap.other_name in set(prof.get_column("segment").to_list()):
        warnings.append(f"上下の「{ctx.smap.other_name}」は意味が違う。"
                        f"利益側=報告セグメント外の事業／特許側=事業を特定できるIPCが無い出願")

    caption = (f"セグメント別の営業利益（上段・億円、有価証券報告書のセグメント情報）と、"
               f"同じセグメントに割り当てた特許出願件数（下段・件、出願年ベース）を"
               f"同じ年軸で並べた。{y0}–{y1}年。"
               f"特許側 n={n:,}件（{ctx.scope_label}）。構成比ではなく実数なので、"
               f"利益の大きい事業と出願の多い事業が別であることが量として読める。")
    return FigureResult(paths=paths, table=table, caption=caption, warnings=warnings)


def _order(sid: str) -> int:
    return _STACK_ORDER.index(sid) if sid in _STACK_ORDER else 90
