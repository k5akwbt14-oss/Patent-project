"""G1 セグメント別 特許構成比の年次推移（100%積み上げ面）。

記事の主軸。「どの事業に発明が向いていたか」を1枚で見せる。
G2（利益構成との対比）はこの図の右半分を切り出したものなので、
**ここで採った割り当て規則が記事全体の土台**になる。割り当ての理屈は
`article/segments.py` の冒頭に全部書いてある（筆頭IPCを使わない理由も含む）。

## この図で一番気をつけたこと: 空白を空白として描く
100%積み上げ面は「合計が必ず100%」なので、分類が2割しか付いていない年でも
それらしい帯を描いてしまう。**それは嘘になる。**
なので分類率が `MIN_CLASSIFIED` を下回る年は塗らず、斜線の空白帯にして
「分類データなし」と書く。**描く年は常にデータから決める**（下の `ok`）。
年を決め打ちにしないこと。データが増えると即座に嘘になる。

## 描ける範囲は2026-08-17に伸びた（記述を直した）
かつてここには「分類が付いているのは2017年まで、2019年以降は0%」と書いてあった。
その後の補完取り込みで穴が埋まり、**実測では2021年まで100%、2022年90%、
2023年78%、2025年75%**まで付いている。図は1991–2025年を描く。
★ただし直近は未公開ぶんが入らない（出願は原則1年6か月後に公開）。
  構成比は読めるが、**実数の増減は読めない**。2020年以降の公開済み率は8割を切る。
"""
from __future__ import annotations

import polars as pl

from ...viz import style
from .. import segments as seg
from ..registry import FigureResult, register_figure

# 分類率がこれを下回る年は塗らない。100%積み上げは母数が小さくても
# 満杯の帯を描いてしまうので、線を引く場所を決めておく必要がある。
MIN_CLASSIFIED = 0.60
# 母数がこれ未満の年も塗らない（1987年1件・1990年11件で構成比を描いても意味がない）
MIN_APPS = 50

# セグメント → 色。**順位ではなくセグメントに固定**する（年によって塗り替えない）。
# 積み上げは下から: 源流のインダストリアルテープ → オプトロニクス → ヒューマンライフ → その他。
_COLORS = {
    "industrial_tape": style.CATEGORICAL[0],   # blue
    "optronics": style.CATEGORICAL[1],         # orange
    "human_life": style.CATEGORICAL[2],        # aqua
    seg.OTHER_ID: style.MUTED_FILL,            # 後退させる（主役を前に出す）
}
_STACK_ORDER = ["industrial_tape", "optronics", "human_life", seg.OTHER_ID]


def _color(sid: str, i: int) -> str:
    """対応表を他社に流用したとき用のフォールバック（IDが違っても色は出る）。"""
    return _COLORS.get(sid, style.CATEGORICAL[i % len(style.CATEGORICAL)])


@register_figure("G1", "セグメント別 特許構成比の年次推移", priority=1)
def g1(ctx) -> FigureResult | None:
    comp = seg.composition(ctx.frame, ctx.smap, classified_only=True)
    if comp.height == 0:
        return None
    cov = ctx.coverage

    # 描いてよい年 = 母数が足りて、分類率がしきい値以上の年
    ok = (cov.filter((pl.col("classified") >= MIN_APPS)
                     & (pl.col("classified_share") >= MIN_CLASSIFIED))
             .get_column("application_year").to_list())
    if not ok:
        return None
    y0, y1 = min(ok), max(ok)
    # 途中に穴があるなら、そこは描けない年として警告に回す（黙って線で繋がない）
    gaps = [y for y in range(y0, y1 + 1) if y not in ok]

    drawn = comp.filter(pl.col("application_year").is_in(list(range(y0, y1 + 1))))
    years = list(range(y0, y1 + 1))

    # 積み上げの順序を固定する。データに出てきた順に積むと年で入れ替わる
    present = [s for s in _STACK_ORDER
               if s in set(drawn.get_column("segment_id").to_list())]
    present += [s for s in drawn.get_column("segment_id").unique().to_list()
                if s not in present]

    wide = (drawn.pivot(on="segment_id", index="application_year", values="share")
                 .sort("application_year"))
    # 穴の年は 0 ではなく NaN。stackplot は NaN を描かないので隙間として出る
    have = set(wide.get_column("application_year").to_list())
    if have != set(years):
        wide = (pl.DataFrame({"application_year": years})
                .join(wide, on="application_year", how="left"))
    stacks, labels, colors = [], [], []
    for i, sid in enumerate(present):
        col = wide.get_column(sid).fill_null(0.0).to_list() if sid in wide.columns \
            else [0.0] * len(years)
        stacks.append(col)
        labels.append(ctx.smap.name_of(sid))
        colors.append(_color(sid, i))

    # ---- 版面 --------------------------------------------------------------
    fig, ax = style.page(height=4.55)
    ax.stackplot(years, *stacks, colors=colors, edgecolor=style.SURFACE,
                 linewidth=0.5, zorder=2)

    # 分類が無い年も**時間軸としては見せる**。塗らずに斜線で空けて、なぜ空白かを書く。
    # ここを切り詰めると「2017年で会社の歴史が終わった」ように見える。
    data_end = int(ctx.frame.get_column("application_year").max())
    if data_end > y1:
        ax.axvspan(y1 + 0.5, data_end + 0.5, facecolor=style.INCOMPLETE_FILL,
                   edgecolor=style.GRID, hatch="////", linewidth=0.0, zorder=1)
        # 斜線の上に素で文字を置くと、ハッチが文字に重なって取り消し線のように見える。
        # 地色のボックスを敷いて文字だけ浮かせる。
        ax.text((y1 + data_end) / 2 + 0.5, 0.5,
                "分類データなし\n整理標準化データが\n2019年9月で終了",
                ha="center", va="center", fontsize=8.5, color=style.INK_MUTED,
                linespacing=1.9, zorder=6,
                bbox=dict(facecolor=style.SURFACE, edgecolor="none",
                          boxstyle="round,pad=0.45"))
        ax.set_xlim(y0 - 0.5, data_end + 0.5)
    else:
        ax.set_xlim(y0 - 0.5, y1 + 0.5)

    ax.set_ylim(0, 1)
    ax.set_yticks([0, 0.25, 0.5, 0.75, 1.0])
    ax.set_yticklabels(["0", "25", "50", "75", "100%"])
    ax.set_xticks(style.year_ticks(list(range(y0, data_end + 1)), ax))
    style.style_axes(ax, grid=None, baseline="bottom")

    # 直接ラベルは**最終描画年の帯の中点**に置く。凡例箱を作らずレールへ逃がす
    last = [s[-1] for s in stacks]
    entries, acc = [], 0.0
    for sid, share, label, color in zip(present, last, labels, colors):
        entries.append((acc + share / 2, f"{label} {share * 100:.0f}%", color))
        acc += share
    style.rail_labels(ax, entries, fontsize=9.5, min_gap_pt=17.0)

    style.header(
        fig, f"{ctx.config.company}｜事業セグメント別 特許構成比の推移",
        f"出願年ベース ／ {y0}–{y1}年 ／ {ctx.scope_label} ／ "
        f"IPCサブクラスから事業セグメントへ割り当て（1出願=1セグメント）")

    n = int(cov.filter(pl.col("application_year").is_in(list(range(y0, y1 + 1))))
               .get_column("classified").sum())
    other = drawn.filter(pl.col("segment_id") == seg.OTHER_ID)
    other_share = (other.get_column("n").sum() / n) if n else 0.0
    style.footer(fig, ctx.population_note(
        n, f"分類が付いた出願のみ ・ 「その他」{other_share:.0%}"
           f"（事業を特定できるIPCが付いていない出願）"))

    paths = style.save_article(fig, ctx.fig_dir() / "g01_segment_share")

    # ---- 出力表 ------------------------------------------------------------
    # 図に出ていない年も落とさない（分類率が低くて描けなかった年こそ検証に要る）。
    # 代わりに `drawn` 列で「図に描いた年か」が分かるようにする。
    table = (comp.join(
        cov.select("application_year",
                   pl.col("n").alias("year_apps_all"),
                   "classified_share", "mapped_share"),
        on="application_year", how="left")
        .with_columns(pl.col("application_year").is_in(list(range(y0, y1 + 1)))
                        .alias("drawn"))
        .select("application_year", "drawn", "segment_id", "segment_name", "n",
                "year_total", "share", "year_apps_all", "classified_share",
                "mapped_share")
        .sort(["application_year", "segment_id"]))

    warnings = []
    if gaps:
        warnings.append(f"{', '.join(map(str, gaps))}年は分類率が{MIN_CLASSIFIED:.0%}未満か"
                        f"母数{MIN_APPS}件未満のため描いていない")
    if data_end > y1:
        warnings.append(
            f"{y1 + 1}〜{data_end}年は分類（IPC）が付いていないため描けない。"
            f"分類の出所である整理標準化データが2019年9月で終わっており、"
            f"これはアプリ側では解けない（データの追加取得が要る）")
    if other_share > 0.15:
        warnings.append(
            f"「その他」が{other_share:.0%}。config/segments/{ctx.config.segment_map}.yaml に"
            f"サブクラスを足すと減る（候補: python scripts/build_article_figures.py --unmapped）")

    caption = (f"{ctx.config.company}の出願を、筆頭ではなく**その出願に付いた全IPC**から"
               f"事業セグメントへ1件1セグメントで割り当て、出願年ごとの構成比を積み上げた。"
               f"{y0}–{y1}年、n={n:,}件（{ctx.scope_label}）。"
               f"{y1 + 1}年以降は分類データが存在しない。")
    return FigureResult(paths=paths, table=table, caption=caption, warnings=warnings)
