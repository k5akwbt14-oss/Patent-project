"""C1 主戦場での競合比較（small multiples・5年区間）。

## なぜこの図が要るか
「稼ぎ頭のオプトロニクスに特許が3分の1しか向いていない」だけを見せると、
読者は「日東電工は稼ぎ頭を放置している」と受け取る。**それは実測と違う。**

同じIPCのモノサシで測ると、自社の全出願に占める光学分野の比率は
日東電工24.1%に対し、住友化学13.9%・富士フイルム16.3%。
光学＋回路材料まで広げると日東電工45.1% vs 住友化学26.2% vs 富士フイルム25.5%。
**稼ぎ頭への集中度は、日東電工の方がむしろ高い。**

社内の構成比（図2）だけでは分からないことが、他社と並べると出てくる。
記事の主張を1枚で反証しうる図なので、必ず載せる。

## 分野の決め方
記事の3事業を、他社と共通に測れるIPCへ翻訳した。**セグメント対応表は使わない**
（他社にはその会社の事業区分があり、日東電工の区分を当てはめると意味が変わる）。

| 図の分野 | IPC | 日東電工での意味 |
|---|---|---|
| 偏光板まわり | `G02B5/30`（偏光素子） | オプトロニクスの中核 |
| 粘着 | `C09J`（接着剤・粘着剤） | インダストリアルテープの中核 |
| 分離膜 | `B01D`（分離） | ヒューマンライフの中核 |

偏光板だけメイングループより細かい `G02B5/30` を使っている。サブクラス `G02B` は
カメラや複写機の光学系まで拾ってしまい、富士フイルム・コニカミノルタの数字が
別事業ぶんで膨らむため（実測: 富士フイルムの G02B+G02F 15,814件のうち
偏光素子は4,275件しかない）。**分野の定義を粗くすると比較が壊れる実例。**

## 区間の切り方
1993-1997 / … / 2018-2022 の5年 × 6区間。
- 下は1993年から。1992年以前は出願人の識別が効かない（全社共通の壁）
- 上は2022年まで。2023年を足すと3年ぶんの半端な区間になる
  ★2026-08-17に2017年→2022年へ伸ばした。それまでは「2018年以降はIPCが付いていない」
    を理由に2017年で切っていたが、`views._fill_ipc_from_fi()` がIPCの無い出願を
    FIで埋めるようになり、分類が2023年まで揃ったため。**前提が変わったら定数も直す。**
    この図だけ古い窓のまま取り残されていて、記事が扱う「2014年に底 → 再浮上」の
    期間が丸ごと入っていなかった（2026-08-17 ユーザー指摘）
- **端数の区間を作らない。** 3年ぶんの区間を5年区間の隣に並べると、
  データが減ったのか期間が短いのか読者には区別がつかない
"""
from __future__ import annotations

from pathlib import Path

import polars as pl

from ...config import repo_root
from ...viz import style
from ..registry import FigureResult, register_figure

# 競合フレームのキャッシュ（`scripts/probe_competitors.py` が作る）。
# 無ければこの図は描かない（記事の本筋は図1・図2・図3で成立する）。
CACHE = "output/_probe_competitors.parquet"

Y0, Y1, SPAN = 1993, 2022, 5

# (見出し, IPCの前方一致パターン, 並べる会社)。会社の並び順が凡例とラベルの順になる
# 1パネル3社まで。5社入れると小さいパネルでは終点ラベルが解けず、
# 「日東電工がどれか」を探す図になる（実際になった）。
# 各分野で件数上位＝実際に競っている相手を2社選んでいる。
PANELS: list[tuple[str, str, str, list[str]]] = [
    ("偏光板まわり", "オプトロニクスの中核", r"^G02B5/3",
     ["日東電工", "富士フイルム", "住友化学"]),
    ("粘着", "インダストリアルテープの中核", r"^C09J",
     ["日東電工", "積水化学", "リンテック"]),
]
# ※分離膜（B01D・東レ/三菱ケミカル）は2026-08-17に外した。記事の論点が
#   「粘着（源流）と偏光板（稼ぎ頭）」の2つに絞られたため。定義は残してあるので
#   戻すときは上の PANELS に1行足すだけでよい:
#     ("分離膜", "ヒューマンライフの中核", r"^B01D", ["日東電工", "東レ", "三菱ケミカル"]),

HERO = "日東電工"
HERO_COLOR = style.CATEGORICAL[0]
# 競合は**全部同じ灰色**にする。1社ずつ色を振ると15本の色分けになり、
# 「日東電工がどれか」を探す図になってしまう。主役だけ色を持たせる。
RIVAL_COLOR = "#b9b7ae"


def _label_lines(ax, xs: list[int], series: list[tuple[str, list[float], bool]]) -> None:
    """線に直接ラベルを置く。**各線が他の線から最も離れている位置**に置く。

    終点に全部並べる方式（`style.rail_labels`）は、線が終わり際で寄ると破綻する。
    偏光板パネルでは住友化学673・富士フイルム668・日東電工687が右端に固まり、
    どのラベルがどの線か分からなくなった。ピークに置く方式にしても、
    ピークが同じ位置に来る組み合わせで同じことが起きる。

    そこで「その線が他の線から一番離れているx」を選ぶ。線が分かれている場所に
    ラベルを置くのだから、定義上ぶつかりにくい。同点なら**右寄り**を採る
    （時系列は右へ読むので、視線の終点にラベルがある方が自然）。
    """
    n = len(xs)
    for i_s, (label, ys, hero) in enumerate(series):
        others = [o for j, (_, o, _) in enumerate(series) if j != i_s]
        span = max((max(o) for o in others), default=1.0) or 1.0

        def separation(k: int) -> tuple[float, int]:
            d = min((abs(ys[k] - o[k]) for o in others), default=span)
            return (round(d / span, 3), k)   # 同点は k が大きい方（右）が勝つ

        k = max(range(n), key=separation)
        ha = "left" if k == 0 else ("right" if k == n - 1 else "center")
        dx = 4 if k == 0 else (-4 if k == n - 1 else 0)
        ax.annotate(label, (xs[k], ys[k]), xytext=(dx, 8), textcoords="offset points",
                    ha=ha, va="bottom", fontsize=8.4,
                    fontweight="bold" if hero else "normal",
                    color=style.INK if hero else style.INK_MUTED, zorder=6,
                    annotation_clip=False)


def _load(ctx) -> pl.DataFrame | None:
    p = repo_root() / CACHE
    if not p.exists():
        return None
    rivals = pl.read_parquet(p)
    hero = ctx.frame.with_columns(pl.lit(HERO).alias("company_name"))
    both = pl.concat([rivals, hero], how="diagonal_relaxed")
    return (both.unique(subset=["company_name", "application_number"])
            .filter(pl.col("application_year").is_between(Y0, Y1))
            .select("company_name", "application_number", "application_year", "ipc_codes"))


def _counts(df: pl.DataFrame, pattern: str, who: list[str]) -> pl.DataFrame:
    hit = pl.col("ipc_codes").list.eval(
        pl.element().str.replace_all(" ", "").str.contains(pattern)).list.any()
    return (df.filter(hit).filter(pl.col("company_name").is_in(who))
            .with_columns((((pl.col("application_year") - Y0) // SPAN) * SPAN + Y0)
                          .alias("period"))
            .group_by("company_name", "period").len().rename({"len": "n"}))


@register_figure("C1", "主戦場での競合比較", priority=4)
def c1(ctx) -> FigureResult | None:
    df = _load(ctx)
    if df is None:
        return None

    periods = list(range(Y0, Y1 + 1, SPAN))
    xs = list(range(len(periods)))
    fig, axes, free = style.page_multiples(len(PANELS), ncols=2, panel_h=2.8, pad_b=0.92)

    tables: list[pl.DataFrame] = []
    for i, (ax, (name, sub, pattern, who)) in enumerate(zip(axes, PANELS)):
        cnt = _counts(df, pattern, who)
        tables.append(cnt.with_columns(pl.lit(name).alias("field")))
        wide = (cnt.pivot(on="company_name", index="period", values="n")
                .fill_null(0).sort("period"))
        have = {int(p) for p in wide.get_column("period").to_list()}
        if have != set(periods):
            wide = pl.DataFrame({"period": periods}).join(wide, on="period", how="left")
        ymax = max((wide.get_column(c).fill_null(0).max() or 0)
                   for c in wide.columns if c != "period")

        # 競合を先に、主役を最後に描く（主役が必ず前面に来る）
        drawn: list[tuple[str, list[float], bool]] = []
        for co in [c for c in who if c != HERO] + [HERO]:
            if co not in wide.columns:
                continue
            ys = wide.get_column(co).fill_null(0).to_list()
            hero = co == HERO
            ax.plot(xs, ys, color=HERO_COLOR if hero else RIVAL_COLOR,
                    linewidth=2.4 if hero else 1.3, zorder=4 if hero else 2,
                    solid_capstyle="round")
            if hero:
                style.line_end(ax, xs[-1], ys[-1], HERO_COLOR)
            drawn.append((co, ys, hero))

        ax.set_xlim(-0.3, len(periods) - 0.7)
        ax.set_ylim(0, ymax * 1.12)
        ax.set_xticks(xs)
        # 区間ラベルは4桁×2だと必ず重なる。開始年だけ出して単位は副題で言う
        ax.set_xticklabels([f"{p}" for p in periods], fontsize=8)
        style.style_axes(ax, grid="y", baseline="bottom")
        ax.set_title(f"{name}", fontsize=10.5, fontweight="bold", color=style.INK,
                     loc="left", pad=16)
        ax.text(0, 1.035, sub, transform=ax.transAxes, fontsize=8,
                color=style.INK_MUTED, va="bottom")
        # `style.rail_labels` は右レールのある単票用。small multiples で呼ぶと
        # ラベルが隣のパネルのy軸に重なる（実際に重なった）。パネル内に置く。
        _label_lines(ax, xs, drawn)

    style.header(
        fig, "同じ土俵で他社と並べる｜源流の粘着と、稼ぎ頭の偏光板",
        "5年区間ごとの出願件数（出願年ベース）。青が日東電工、灰色が競合各社。"
        "分野はIPCで定義（事業セグメントではない）")
    style.footer(
        fig, f"{Y0}–{Y1}年 ・ 分野の定義: 偏光板まわり=G02B5/30 ・ 粘着=C09J ・ "
             f"1出願が複数分野に入ることがある", max_lines=3)

    paths = style.save_article(fig, ctx.fig_dir() / "c01_competitors")

    table = (pl.concat(tables)
             .select("field", "company_name", "period", "n")
             .sort(["field", "company_name", "period"]))
    caption = (f"日東電工の主戦場を、他社と共通に測れるIPCで定義して並べた。"
               f"{Y0}–{Y1}年。1出願が複数分野に入ることがあるため、"
               f"2つの合計は全出願と一致しない。")
    warnings = [
        "分野の定義はIPCで、各社の事業区分とは一致しない。"
        "他社にはその会社の事業の切り方があり、日東電工の区分は当てはめられない",
        "会社の範囲が社ごとに違う（富士フイルム・コニカミノルタ・旭化成はグループ全体、"
        "住友化学・東レ・積水化学・デンカは単体）。件数の絶対値の比較は幅の差を含む",
        "スリーエムは日本での出願のみ。本国の出願は含まない",
    ]
    return FigureResult(paths=paths, table=table, caption=caption, warnings=warnings)
