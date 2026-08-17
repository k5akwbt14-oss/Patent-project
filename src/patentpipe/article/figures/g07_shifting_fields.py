"""G7 増えた技術・減った技術（2つの5年区間の差分・横棒）。

記事⑤「新しく力を入れている分野」の1枚。セグメント（事業）より一段細かい
**IPCサブクラス**で、5年区間を10年空けて2つ取り、件数の差を見る。

## 件数の差から「1,000件あたり」に変えた（2026-08-17）

もとは件数の引き算だった。理屈は「構成比は母数が動くと勝手に増減するから、
何件から何件になったかをそのまま見せる」というもので、2つの区間が**同じ完成度**
なら正しい。だが実データでは成り立たなかった。

出願は原則1年6か月後に公開されるので、直近の区間には**まだ公開されていない出願が
まるごと入らない**。実測（2026-08-17、データは2026-02-27時点）:

    2011-2015年の分類済み出願 4,282件  →  2021-2025年 2,628件（-39%）

母数が39%小さい区間と件数を引き算すると、**何もしていない分野まで「減った」**
と表示される。実際、直す前の図は58分野中50分野が「減った」側に並んでいた。
これはデータの打ち切りであって、会社の変化ではない。

そこで棒は**その区間の分類済み出願1,000件あたりの件数**の差にした。
打ち切りは全分野をほぼ一様に薄めるので、率で比べれば影響が相殺される。
規模が分からなくなるのを避けるため、棒の先には**実件数もそのまま出す**。

## 区間の決め方
分類が付いている最後の年から5年を「あと」、その10年前の5年を「まえ」にする。
暦の直近ではなく**データの直近**から数える（分類の有無で上限が動くため）。

## 名前について
IPCサブクラスの記号だけでは誰も読めないので日本語名を付けている。ただし
**公式のサブクラス名そのままではなく、この会社の出願の中身に寄せた呼び方**にした
（例: C23C は本来「金属被覆」だが、日東電工の中身は透明導電フィルムのスパッタ）。
名前は `発明の名称` の実際の頻出語から付けた。対応が無い記号は記号のまま出す。

## IPC改訂の影響
サブクラス（4桁）まで粗くしても、改訂で新設・移動する記号はある。
2023年版で有機EL関連が `H01L` から `H10K` へ移った例があり、
**古い区間と新しい区間で同じ技術が別記号になっている**可能性がある。
新しい版で追加された記号が図に出たときは注記に出す。
"""
from __future__ import annotations

import polars as pl

from ...viz import style
from ..registry import FigureResult, register_figure
from .g01_segment_share import MIN_APPS, MIN_CLASSIFIED

SPAN = 5          # 1区間の年数
GAP = 10          # 2区間の開始年の差
TOP_N = 8         # 増えた側・減った側それぞれの表示本数
MIN_LATE = 20     # これ未満しかない分野は載せない（1〜2件の増減を語らない）

# サブクラス → 日本語名。中身（発明の名称）に寄せた呼び方にしてある。
_NAMES = {
    "A61K": "薬の製剤", "A61P": "薬の用途", "A61L": "医療用の材料",
    "A61F": "貼付材・医療器具", "A61M": "投薬器具",
    "B01D": "分離膜・ろ過", "B05D": "塗る工程", "B22F": "金属粉・焼結",
    "B29C": "プラスチック成形", "B32B": "積層体・シート", "B65H": "シートの搬送",
    "B65D": "包装・容器", "B81B": "微細構造デバイス",
    "C07D": "複素環化合物", "C08F": "重合体の合成", "C08G": "高分子の合成",
    "C08J": "高分子の加工", "C08K": "高分子の配合剤", "C08L": "樹脂組成物",
    "C09D": "塗料", "C09J": "粘着剤・接着剤", "C09K": "機能性材料",
    "C12N": "遺伝子・細胞", "C23C": "蒸着・スパッタ（透明導電膜）",
    "D04H": "不織布", "D21H": "紙・シート",
    "G01N": "分析・検査", "G02B": "光学素子（偏光板ほか）",
    "G02F": "液晶などの光制御素子", "G03F": "フォトリソ",
    "G03G": "電子写真（コピー機）", "G06F": "電子機器の入力（タッチセンサ）",
    "G09F": "表示・標識", "G11B": "記録・再生（HDD）",
    "H01B": "電線・絶縁材料", "H01F": "磁石・コイル", "H01G": "コンデンサ",
    "H01L": "半導体", "H01M": "電池", "H01R": "コネクタ",
    "H02J": "無線給電・電力供給", "H02K": "モーター",
    "H04M": "電話機", "H04N": "画像の送受信", "H04R": "スピーカー（防水通音膜）",
    "H05B": "電気加熱・有機EL", "H05K": "プリント回路基板",
    # --- 2026-08-17 追加。発明の名称の頻出語を実測して付けた（括弧内は実測の根拠）--
    "H01Q": "電波吸収体・アンテナ",          # 電波吸収体31 / 電波散乱体14（108件）
    "A61B": "貼る生体センサ",                # 生体センサ169 / 貼付型生体センサ73（486件）
    "B23C": "切削・打ち抜き加工",            # エンドミル13 / 偏光板の打ち抜き刃型（79件）
    "B23K": "レーザー加工・接合",            # レーザー加工品118（432件）
    "B29K": "プラスチック成形（索引）",       # 偏光膜148 — 成形の索引コード（1,255件）
    "B29L": "プラスチック成形（索引）",       # 偏光膜254 / 光学フィルム234（1,666件）
    "B01J": "触媒・吸着材",                  # 酸性ガス吸着材28 / 空気浄化（495件）
    "C01B": "無機化合物（CNT・水素）",       # 繊維状柱状構造体16 / 水素発生装置13（250件）
    "C03C": "ガラス・複層ガラス",            # Low-Eガラス板12（138件）
    "C22C": "合金（希土類磁石）",            # 希土類永久磁石92（157件）
    "F21S": "照明・バックライト",            # 液晶表示装置90 / 照明装置44（465件）
    "F21Y": "バックライト・光源",            # 液晶表示装置154 / 導光板52（588件）
    "F21W": "ランプの通気部材",              # 通気部材80 / ランプ61 / 車両37（202件）
    # H10系は2023年のIPC改訂で H01L から分離した記号。前身が半導体なので
    # 「増えた」ように見えても移動の可能性がある（_NEW_IN_RECENT_IPC で注記に出る）
    "H10K": "有機EL素子（2023年新設）",
    "H10W": "半導体の封止・接着材（2023年新設）",   # 半導体装置1129 / 半導体封止221
    "H10P": "ウエハ加工テープ（2023年新設）",       # 粘着シート252 / ダイシング132
    "H10H": "LED・光半導体の封止（2023年新設）",    # 光半導体素子封止187
    "H10F": "太陽電池・受光素子（2023年新設）",     # 太陽電池モジュール91 / CIGS膜37
    "H10N": "圧電・焦電デバイス（2023年新設）",     # 圧電デバイス77 / 焦電素子61
}
# 近年のIPC改訂で新設された記号。古い区間に無いのは「増えた」のではなく
# 「そこへ移された」可能性がある。図の注記に出す。
_NEW_IN_RECENT_IPC = {"H10K", "H10N", "H10B", "H10D", "H10F", "H10H", "H10P", "H10W"}

_UP = style.CATEGORICAL[0]
_DOWN = "#b9b7ae"


@register_figure("G7", "増えた技術・減った技術", priority=7)
def g7(ctx) -> FigureResult | None:
    cov = ctx.coverage
    ok = sorted(cov.filter((pl.col("classified") >= MIN_APPS)
                           & (pl.col("classified_share") >= MIN_CLASSIFIED))
                   .get_column("application_year").to_list())
    if len(ok) < SPAN + GAP:
        return None
    last = ok[-1]
    late = (last - SPAN + 1, last)
    early = (late[0] - GAP, late[1] - GAP)
    if early[0] < ok[0]:
        return None

    counts = _subclass_counts(ctx.frame)
    if counts is None:
        return None

    a, n_early = _window(counts, *early)
    b, n_late = _window(counts, *late)
    a = a.rename({"n": "before"})
    b = b.rename({"n": "after"})
    m = (a.join(b, on="sc", how="full", coalesce=True)
         .with_columns(pl.col("before").fill_null(0).cast(pl.Int64),
                       pl.col("after").fill_null(0).cast(pl.Int64))
         # 区間の分類済み出願1,000件あたり。打ち切りで母数が縮んでも比べられる
         .with_columns((pl.col("before") / n_early * 1000).alias("before_per1k"),
                       (pl.col("after") / n_late * 1000).alias("after_per1k"))
         .with_columns((pl.col("after_per1k") - pl.col("before_per1k")).alias("diff")))

    up = (m.filter((pl.col("diff") > 0) & (pl.col("after") >= MIN_LATE))
          .sort("diff", descending=True).head(TOP_N))
    down = (m.filter((pl.col("diff") < 0) & (pl.col("before") >= MIN_LATE))
            .sort("diff").head(TOP_N))
    if up.height == 0:
        return None

    # barh は下から積む。下端＝いちばん減った分野、上端＝いちばん増えた分野になるよう並べる
    rows = down.sort("diff").to_dicts() + up.sort("diff").to_dicts()

    # ---- 版面 --------------------------------------------------------------
    h = 1.55 + 0.29 * len(rows)
    fig, ax = style.page(height=h, rail=False, pad_l=2.35)
    for i, r in enumerate(rows):
        col = _UP if r["diff"] > 0 else _DOWN
        ax.barh(i, r["diff"], height=0.62, color=col, zorder=2)
        # 棒の先に「まえ → あと」を出す。差分だけだと規模が分からない。
        # ★実件数だけを出すと**棒と符号が食い違って誤植に見える**。
        #   例: 粘着剤は 1,256→852件（実数は減）だが 293→324/千件（率は増）で棒は青。
        #   この食い違いこそが図の主張（母数が39%縮んだ区間との比較）なので、
        #   両方を並べて出す。片方だけにすると必ず読み違えられる。
        txt = (f'{r["before"]:,}→{r["after"]:,}件   '
               f'{r["before_per1k"]:.0f}→{r["after_per1k"]:.0f}/千件')
        if r["diff"] > 0:
            ax.text(r["diff"] + _pad(rows), i, txt, ha="left", va="center",
                    fontsize=8.2, color=style.INK_SECONDARY, zorder=3)
        else:
            ax.text(r["diff"] - _pad(rows), i, txt, ha="right", va="center",
                    fontsize=8.2, color=style.INK_SECONDARY, zorder=3)

    lo = min(r["diff"] for r in rows)
    hi = max(r["diff"] for r in rows)
    # 棒の先の「まえ → あと」を置く余白。単位が率になったので定数ではなく幅に比例させる
    # ラベルが「1,256→852件 293→324/千件」と長いので、左右に広めの余白を取る
    # ★左右で必要な余白が違う。負側はいちばん長い棒が左端にあるうえ、その先の
    #   ラベルがy軸の分野名にぶつかる。負側を厚めに取る（実測で 0.38 では重なった）。
    span = max(hi - lo, 1.0)
    ax.set_xlim(lo - abs(lo) * 0.5 - span * 0.62, hi + hi * 0.5 + span * 0.42)
    ax.set_ylim(-0.8, len(rows) - 0.2)
    ax.set_yticks(range(len(rows)))
    ax.set_yticklabels([_label(r["sc"]) for r in rows], fontsize=9.2)
    ax.set_xticks([])
    style.style_axes(ax, grid=None, baseline=None)
    ax.axvline(0, color=style.BASELINE, linewidth=0.9, zorder=3)

    style.header(
        fig, f"{ctx.config.company}｜この10年で増えた技術と、減った技術",
        f"{early[0]}–{early[1]}年 → {late[0]}–{late[1]}年 ・ "
        f"棒の長さ=分類済み出願1,000件あたりの差（IPCサブクラス別）")
    # n は**出願件数**（出願×サブクラスの行数ではない）。
    # 1件が複数分野に入るので、行数を n と書くと母集団が水増しされる。
    n = int(counts.filter(pl.col("application_year").is_in(
        list(range(early[0], early[1] + 1)) + list(range(late[0], late[1] + 1))))
        .get_column("application_number").n_unique())
    style.footer(fig, ctx.population_note(
        n, "2つの区間の合計 ・ 1件の出願が複数の分野に入ることがある"), max_lines=3)

    paths = style.save_article(fig, ctx.fig_dir() / "g07_shifting_fields")

    table = (m.filter((pl.col("before") >= MIN_LATE) | (pl.col("after") >= MIN_LATE))
             .with_columns(pl.lit(f"{early[0]}-{early[1]}").alias("period_before"),
                           pl.lit(f"{late[0]}-{late[1]}").alias("period_after"),
                           pl.col("sc").replace_strict(_NAMES, default="").alias("name"),
                           pl.col("before_per1k").round(1),
                           pl.col("after_per1k").round(1),
                           pl.col("diff").round(1))
             .select("sc", "name", "period_before", "before", "before_per1k",
                     "period_after", "after", "after_per1k", "diff")
             .sort("diff", descending=True))

    top = rows[-1]
    caption = (f"IPCのサブクラス（4桁）ごとに、{early[0]}–{early[1]}年と"
               f"{late[0]}–{late[1]}年を比べた。青が増えた分野、灰色が減った分野。"
               f"棒の長さは分類済み出願1,000件あたりの差で、直近区間は未公開ぶんが"
               f"入らず母数が小さいため、実件数の引き算では全分野が減って見えてしまう。"
               f"最も増えたのは{_label(top['sc'])}で"
               f"{top['before']:,}件→{top['after']:,}件。")
    warnings = [
        f"直近区間（{late[0]}–{late[1]}年）は出願から公開までの1年6か月ぶんが"
        f"まだ収録されていない。分類済み出願は{n_early:,}件→{n_late:,}件"
        f"（{(n_late / n_early - 1) * 100:+.0f}%）なので、"
        f"**実件数の増減はこの図では読めない**。棒は1,000件あたりで揃えてある",
    ]
    unknown = sorted({r["sc"] for r in rows if r["sc"] not in _NAMES})
    if unknown:
        warnings.append(f"日本語名を用意していないサブクラス（記号のまま表示）: "
                        f"{', '.join(unknown)}")
    moved = sorted({r["sc"] for r in rows if r["sc"] in _NEW_IN_RECENT_IPC})
    if moved:
        warnings.append(f"{', '.join(moved)} は近年のIPC改訂で新設された記号。"
                        f"増えたのではなく他の記号から移された可能性がある")
    warnings.append("1件の出願が複数のサブクラスを持つため、各分野の件数を足しても"
                    "総出願数にはならない")
    return FigureResult(paths=paths, table=table, caption=caption, warnings=warnings)


def _pad(rows: list[dict]) -> float:
    return max(abs(r["diff"]) for r in rows) * 0.03


def _label(sc: str) -> str:
    name = _NAMES.get(sc)
    return f"{name}\n{sc}" if name else sc


def _subclass_counts(frame: pl.DataFrame) -> pl.DataFrame | None:
    """出願 × サブクラスの重複なし一覧。"""
    d = (frame.unique(subset=["application_number"])
         .filter(pl.col("ipc_codes").list.len() > 0)
         .select("application_number", "application_year", "ipc_codes")
         .explode("ipc_codes", empty_as_null=False)
         .with_columns(pl.col("ipc_codes").str.replace_all(" ", "")
                       .str.slice(0, 4).alias("sc"))
         .filter(pl.col("sc").str.contains(r"^[A-H][0-9]{2}[A-Z]$"))
         .unique(subset=["application_number", "sc"]))
    return d if d.height else None


def _window(counts: pl.DataFrame, y0: int, y1: int) -> tuple[pl.DataFrame, int]:
    """区間のサブクラス別件数と、**その区間の分類済み出願数**（率の母数）。

    母数は出願×サブクラスの行数ではなく**出願の異なり数**。1件が複数分野に
    入るので、行数で割ると母数が水増しされて率が過小になる。
    """
    w = counts.filter(pl.col("application_year").is_between(y0, y1))
    total = int(w.get_column("application_number").n_unique())
    return (w.group_by("sc").agg(pl.len().cast(pl.Int64).alias("n")),
            max(total, 1))
