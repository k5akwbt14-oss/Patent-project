"""G3 偏光フィルムの「再浮上」（上下2段・構成比の折れ線）。**改題後の記事の主役**。

記事の題「『オワコン』説を覆す？ 特許データで見えた偏光板・光学フィルムの『再浮上』」
の主張そのものを1枚にする。

    上段  偏光フィルム（中項目）が会社の**全出願**に占める割合
          → 2007年ごろの山 → 2014年ごろの谷 → 2021年ごろの山、のV字
    下段  液晶(G02F)・有機EL(H10K)が**分類が付いた出願**に占める割合
          → 割合が戻っただけでなく、中身が液晶から有機ELへ入れ替わっている

## 母数が上下で違う（意図的）
上段の中項目判定はIPC（G02B5/3）と発明の名称（偏光・位相差）の併用なので、
分類が無い出願にも判定が届く。母数は会社の全出願（`products.py` の説明どおり）。
下段はIPCそのものを数えるので、母数は分類が付いた出願に限る。
どちらもフッターと軸注記に母数を明記して混同を防ぐ。

## 3年移動平均を主役の線にする
単年の線はギザギザして山と谷が読み取れない（2004年に20.2%へ落ちて翌年25.1%へ
戻る、のような単年の凹凸が本物の谷に見える）。**その年を含む直近3年**の移動平均を
太線で描き、単年は同色の細線で後ろに敷く。中央3年（前後1年ずつ)にしないのは、
最終年の値が翌年のデータ待ちになる（=直近が描けない）ため。

## 期間は 1991年〜「確定している最後の年」
- 1991年より前は識別番号→社名の解決が効かず分子が桁で欠ける（G5と同じ下限）
- 直近2年（`ctx.latest_complete_year` より後）は未公開ぶんが入らず、構成比も
  年の途中までしか入らないため**描かない**（網掛けより潔い。データが増えれば
  右端は自動で伸びる）。描かなかった年もCSVには `drawn=false` で残す

## H10K は2023年新設の記号だが、古い出願にも付いている
IPCは改訂のたびに**過去の出願も遡って再分類**される。H10K（有機EL素子。旧H01L）は
2001-05年の出願にも4%程度現れる（実測）。だから下段は全期間を同じ記号で追える。
逆に言うと「2023年に急に現れた」わけではないことを注記で断る。
"""
from __future__ import annotations

import polars as pl
from matplotlib.ticker import FuncFormatter, MaxNLocator

from ...viz import style
from .. import products as pr
from ..registry import FigureResult, register_figure
from .g01_segment_share import _COLORS
from .g05_national_share import NUMERATOR_TRUSTED_FROM

# 上段の中項目ID。製品表（config/products/<map>.yaml）に無ければこの図は描かない
SUBGROUP = "polarizing_film"

# 上段: 偏光フィルムはオプトロニクスの中核なので、G1/G2 のオプトロニクス色を使う
# （記事内で同じ意味には同じ色。ここで別の色を振ると G1 との対応が切れる）
_POL_COLOR = _COLORS["optronics"]

# 下段: 液晶と有機EL。青(=インダストリアルテープ/日東電工)・橙(=オプトロニクス)・
# 水色(=ヒューマンライフ)は記事内で意味が決まっているので避け、未使用のスロットから
# violet / red を取る。検証済み:
#   node validate_palette.js "#4a3aa7,#e34948" --mode light --surface "#fcfcfb"
#   → 全チェックPASS（CVD最悪ペア ΔE22.7）。加えて終点マーカー形状でも区別する
_LCD_COLOR = style.CATEGORICAL[6]    # violet: 液晶 G02F
_OLED_COLOR = style.CATEGORICAL[7]   # red:    有機EL H10K
_LCD_MARKER, _OLED_MARKER = "o", "s"

# 上下パネルの間の余白（インチ）。G2と同じ値（x軸を共有するので詰めすぎない）
PANEL_GUTTER = 0.62


def _ma3(vals: list[float | None]) -> list[float | None]:
    """その年を含む直近3年の移動平均。端は有る年だけで平均する（min_periods=1相当）。

    polars の rolling_mean を使わないのは、引数名がバージョンで変わる
    （min_periods → min_samples）ため。35要素の計算に依存を増やさない。
    """
    out: list[float | None] = []
    for i in range(len(vals)):
        w = [v for v in vals[max(0, i - 2):i + 1] if v is not None]
        out.append(sum(w) / len(w) if w else None)
    return out


def _mark_extremes(ax, years: list[int], ma: list[float], color: str) -> list[tuple[int, float]]:
    """山→谷→山 を移動平均の上に注記する。**位置はデータから決める**。

    2007・2014・2021 と年を決め打ちにすると、データが増えた瞬間に嘘になる。
    規則: 山2 = 全体の最大値。山1 = そこから5年以上前の区間での最大値。
    谷 = 山1と山2の間の最小値。手前が単調（山1が立たない）なら山2だけ注記する。
    """
    n = len(ma)
    if n < 10:
        return []
    i2 = max(range(n), key=lambda i: ma[i])                     # 山2（全体の最大）
    marks = [(i2, "山")]
    left = [i for i in range(n) if years[i] <= years[i2] - 5]
    if left:
        i1 = max(left, key=lambda i: ma[i])                     # 山1（5年以上前の最大）
        iv = min(range(i1, i2 + 1), key=lambda i: ma[i])        # 谷（山1と山2の間の最小）
        if i1 < iv < i2 and ma[i1] - ma[iv] > 2.0:              # 2pt未満の凹みは谷と呼ばない
            marks = [(i1, "山"), (iv, "谷"), (i2, "山")]
    out = []
    for i, kind in marks:
        y, v = years[i], ma[i]
        above = kind == "山"
        ax.plot([y], [v], marker="o", markersize=5, color=color,
                markeredgecolor=style.SURFACE, markeredgewidth=1.2,
                linestyle="none", zorder=6, clip_on=False)
        ax.annotate(f"{y}年 {v:.1f}%", (y, v),
                    xytext=(0, 9 if above else -9), textcoords="offset points",
                    ha="center", va="bottom" if above else "top",
                    fontsize=8.4, color=style.INK_SECONDARY, zorder=6,
                    annotation_clip=False)
        out.append((y, v))
    return out


@register_figure("G3", "偏光フィルムの再浮上", priority=3)
def g3(ctx) -> FigureResult | None:
    # 製品表と中項目が無い記事では描けない（例外にせず None。他の図は出す）
    try:
        pmap = pr.load_product_map(ctx.config.segment_map)
    except pr.ProductMapError:
        return None
    gid = next((g.id for g in pmap.groups
                if any(s.id == SUBGROUP for s in g.subgroups)), None)
    if gid is None:
        return None

    apps = (ctx.frame.unique("application_number")
            .filter(pl.col("application_year").is_not_null()))
    n_null_year = (ctx.frame.unique("application_number")
                   .filter(pl.col("application_year").is_null()).height)

    y0 = max(NUMERATOR_TRUSTED_FROM, ctx.years[0])
    y_end = ctx.latest_complete_year          # ここまでが確定（今のデータでは2023年）
    data_end = int(apps.get_column("application_year").max())
    if y0 >= y_end:
        return None
    years_all = list(range(y0, data_end + 1))
    years = [y for y in years_all if y <= y_end]  # 描く年

    # ---- 上段: 偏光フィルム（中項目）。母数=会社の全出願 --------------------
    sub = pr.sub_composition(ctx.frame, pmap, gid)
    pol = (sub.filter(pl.col("subproduct_id") == SUBGROUP)
           .select("application_year",
                   pl.col("n").cast(pl.Int64).alias("polarizing_n"),
                   pl.col("share").alias("polarizing_share")))
    total = (apps.group_by("application_year")
             .agg(pl.len().cast(pl.Int64).alias("company_apps")))

    # ---- 下段: G02F / H10K（サブクラス4桁）。母数=分類が付いた出願 ----------
    classified = apps.filter(pl.col("ipc_codes").list.len() > 0)
    den = (classified.group_by("application_year")
           .agg(pl.len().cast(pl.Int64).alias("classified_apps")))
    sc = (classified
          .select("application_number", "application_year", "ipc_codes")
          .explode("ipc_codes", empty_as_null=False)
          .with_columns(pl.col("ipc_codes").str.replace_all(" ", "")
                        .str.slice(0, 4).alias("sc"))
          .filter(pl.col("sc").str.contains(r"^[A-H][0-9]{2}[A-Z]$"))
          .unique(subset=["application_number", "sc"]))

    def _sc_count(code: str, name: str) -> pl.DataFrame:
        return (sc.filter(pl.col("sc") == code)
                .group_by("application_year")
                .agg(pl.len().cast(pl.Int64).alias(name)))

    # 表: 年の背骨に全部を左結合し、描かない年も `drawn` 付きで残す（検証はCSVでやる）
    table = (
        pl.DataFrame({"application_year": years_all},
                     schema={"application_year": pl.Int64})
        .join(total, on="application_year", how="left")
        .join(pol, on="application_year", how="left")
        .join(den, on="application_year", how="left")
        .join(_sc_count("G02F", "g02f_n"), on="application_year", how="left")
        .join(_sc_count("H10K", "h10k_n"), on="application_year", how="left")
        .with_columns(pl.col("polarizing_n", "g02f_n", "h10k_n").fill_null(0),
                      pl.col("company_apps", "classified_apps").fill_null(0))
        # 中項目が1件も無い年は share の行ごと欠けるので0で埋める（母数はある）
        .with_columns(
            pl.col("polarizing_share").fill_null(0.0),
            (pl.col("g02f_n") / pl.col("classified_apps") * 100).alias("g02f_share"),
            (pl.col("h10k_n") / pl.col("classified_apps") * 100).alias("h10k_share"),
            (pl.col("application_year") <= y_end).alias("drawn"))
        .sort("application_year")
    )
    if int(table.get_column("company_apps").sum()) == 0:
        return None

    drawn = table.filter(pl.col("drawn"))
    pol_y = drawn.get_column("polarizing_share").to_list()
    lcd_y = drawn.get_column("g02f_share").to_list()
    oled_y = drawn.get_column("h10k_share").to_list()
    pol_ma, lcd_ma, oled_ma = _ma3(pol_y), _ma3(lcd_y), _ma3(oled_y)

    # 移動平均もCSVへ（記事の本文が引く数字はこの列。図と本文の出所を1つにする）
    ma_all = {y: v for y, v in zip(years, pol_ma)}
    table = table.with_columns(
        pl.col("application_year")
          .map_elements(lambda y: ma_all.get(y), return_dtype=pl.Float64)
          .alias("polarizing_share_ma3"),
        pl.col("application_year")
          .map_elements(lambda y: dict(zip(years, lcd_ma)).get(y), return_dtype=pl.Float64)
          .alias("g02f_share_ma3"),
        pl.col("application_year")
          .map_elements(lambda y: dict(zip(years, oled_ma)).get(y), return_dtype=pl.Float64)
          .alias("h10k_share_ma3"),
    ).select("application_year", "drawn", "company_apps",
             "polarizing_n", "polarizing_share", "polarizing_share_ma3",
             "classified_apps", "g02f_n", "g02f_share", "g02f_share_ma3",
             "h10k_n", "h10k_share", "h10k_share_ma3")

    # ---- 版面（G2と同じ流儀: page() の版面を上下2段に割り、右レールを凡例に使う）
    fig, ax0 = style.page(height=6.6)
    ax0.remove()
    p = fig._page
    W, H = p["width"], p["height"]
    panel_h = (H - p["pad_t"] - p["pad_b"] - PANEL_GUTTER) / 2
    ax_u = fig.add_axes([p["pad_l"] / W, (p["pad_b"] + panel_h + PANEL_GUTTER) / H,
                         p["plot_w"] / W, panel_h / H])
    ax_l = fig.add_axes([p["pad_l"] / W, p["pad_b"] / H, p["plot_w"] / W, panel_h / H])
    for ax in (ax_u, ax_l):
        ax.set_facecolor(style.SURFACE)

    # 上下は同じ単位（構成比%）なので**同じy範囲**にする。範囲を別々にすると
    # 「下段の入れ替わりが上段の山と同じ規模」に見えてしまう
    ymax = max(v for v in pol_y + lcd_y + oled_y) * 1.14

    def _draw(ax, ys_raw, ys_ma, color, marker):
        # 単年は同色の細い線で後ろに敷く（消すと「均しすぎ」の疑いに答えられない）
        ax.plot(years, ys_raw, color=color, linewidth=0.9, alpha=0.32, zorder=2)
        ax.plot(years, ys_ma, color=color, linewidth=2.0,
                solid_capstyle="round", zorder=4)
        style.line_end(ax, years[-1], ys_ma[-1], color, marker)

    _draw(ax_u, pol_y, pol_ma, _POL_COLOR, "o")
    _draw(ax_l, lcd_y, lcd_ma, _LCD_COLOR, _LCD_MARKER)
    _draw(ax_l, oled_y, oled_ma, _OLED_COLOR, _OLED_MARKER)

    # 山と谷はデータから探して注記する（この図の主張なので、読者に探させない）
    extremes = _mark_extremes(ax_u, years, pol_ma, _POL_COLOR)

    ticks = style.year_ticks(years, ax_l)
    for ax in (ax_u, ax_l):
        ax.set_xlim(y0, y_end)
        ax.set_xticks(ticks)
        ax.set_ylim(0, ymax)      # 構成比はゼロ基線から（途中始まりは山谷を誇張する）
        ax.yaxis.set_major_locator(MaxNLocator(nbins=5, steps=[1, 2, 5, 10]))
        ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:.0f}%"))
        style.style_axes(ax, grid="y")
    ax_u.set_xticklabels([])

    style.axis_note(ax_u, y_text="偏光フィルム（全出願に占める%）")
    style.axis_note(ax_l, y_text="液晶・有機EL（分類が付いた出願に占める%）", x_text="出願年")  # noqa: E501

    # 下段の2本の名前は右レールの凡例で（終点は2本が寄るので直接ラベルは重なる）。
    # レールの縦位置は下段パネルの上端に合わせる
    # ★凡例にIPC記号は出さない。読者は記号を知らないので、括弧が邪魔になるだけ。
    #   どの記号で数えたかは figcaption と warnings に書いてある（2026-08-17）。
    style.series_key(fig, [("液晶", _LCD_COLOR), ("有機EL", _OLED_COLOR)],
                     top=(p["pad_b"] + panel_h) / H, title="下段の系列")
    style.series_key(fig, [("偏光フィルム", _POL_COLOR)],
                     top=1 - p["pad_t"] / H, title="上段の系列")

    # 副題は版面幅に収まる長さで書く（G2と同じ注意。長いと右端が黙って切れる。
    # 初版は「上段=偏光フィルムが全出願に占める割合／…」で右端ぎりぎりだった）
    style.header(
        fig, f"{ctx.config.company}｜偏光フィルムの「再浮上」",
        f"上段=偏光フィルムの割合 ／ 下段=液晶と有機ELの割合 ／ "
        f"太線=3年移動平均・細線=単年 ／ {y0}–{y_end}年")

    n = int(drawn.get_column("company_apps").sum())
    style.footer(fig, ctx.population_note(
        n, "上段の母数=全出願（中項目はIPCと発明の名称で判定） ・ "
           "下段の母数=分類(IPC)が付いた出願"), max_lines=3)

    paths = style.save_article(fig, ctx.fig_dir() / "g03_polarizing_resurgence")

    # ---- caption / warnings ------------------------------------------------
    peak_txt = ""
    if len(extremes) == 3:
        (py1, pv1), (vy, vv), (py2, pv2) = extremes
        peak_txt = (f"3年移動平均は{py1}年{pv1:.1f}%の山から{vy}年{vv:.1f}%まで落ち、"
                    f"{py2}年{pv2:.1f}%へ戻った。")
    single = drawn.sort("polarizing_share", descending=True).head(1).to_dicts()[0]
    caption = (
        f"{ctx.config.company}（{ctx.scope_label}）の出願のうち偏光フィルム"
        f"（偏光板・偏光子・位相差フィルム）に当たるものの割合（上段）と、"
        f"液晶(G02F)・有機EL(H10K)がIPC分類付き出願に占める割合（下段）。"
        f"{y0}–{y_end}年・出願日ベース。{peak_txt}"
        f"単年の最高は{single['application_year']}年の"
        f"{single['polarizing_share']:.1f}%（{single['polarizing_n']}件）。"
        f"下段は同じ期間に中身が液晶から有機ELへ入れ替わったことを示す。")

    warnings = [
        f"{y_end + 1}〜{data_end}年は描いていない。出願から公開まで1年6か月あるため"
        f"未公開ぶんが未収録で、構成比も年の途中までの出願で計算することになる"
        f"（CSVには drawn=false で残した）",
        "上段と下段で母数が違う。上段=会社の全出願（中項目はIPC G02B5/3 と"
        "発明の名称の「偏光」「位相差」の併用で判定）／下段=IPC分類が付いた出願のみ",
        "H10K（有機EL素子）は2023年のIPC改訂で新設された記号だが、収録データは"
        "過去の出願も遡って再分類済みで、2000年代の出願にも付いている。"
        "下段の伸びは記号の新設によるものではない",
        "1出願が複数のサブクラスを持つため、下段の2本は足し合わせられない",
    ]
    if n_null_year:
        warnings.append(f"出願年が取れない{n_null_year}件は集計から除外した")

    return FigureResult(paths=paths, table=table, caption=caption, warnings=warnings)
