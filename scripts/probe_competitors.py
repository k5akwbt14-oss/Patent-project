"""競合比較の実測（日東電工の3分野で、競合は何件出しているか）。

記事「稼ぎ頭に特許が薄いのは日東電工だけか」の材料づくり。**本実装ではない。**

分野は IPC サブクラス4桁で切る。★筆頭IPC（ipc_primary）は付与率が全期間37%しか
ないので使わない。`ipc_codes`（全コード）に1つでも含めばその分野の出願と数える。

    set PATENTPIPE_SETTINGS=config\\settings.real.yaml
    python scripts/probe_competitors.py --build   # 競合フレームを作って保存（重い）
    python scripts/probe_competitors.py           # 保存済みで集計（速い）
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import polars as pl  # noqa: E402

from patentpipe.config import Settings  # noqa: E402

CACHE = Path("output/_probe_competitors.parquet")
NITTO = Path("output/article/nitto-denko/_frame_group.parquet")  # 既存を使い回す

# try_query.py で当たりを確認済みの式（2026-08-17）。
#  - 富士フイルム: 306037311(2006-) + 000005201(旧富士写真フイルム, 1990-2006) を含む
#    グループ全体。和光純薬・富山化学など小さい子会社も入る
#  - コニカミノルタ: 旧コニカは id 000001270 に統合済みで入る。旧ミノルタ(000006079,
#    カメラ 7,593件)は**入れない**（レンズのG02Bで光学フィルムが膨らむため）
#  - デンカ: 旧・電気化学工業名義は索引にほぼ無い（=デンカ で 1990年以降が引ける）
#  - スリーエム: 本体の旧名 ミネソタマイニング... を OR で足す（日本法人名義は数十件）
#  - 三菱ケミカル: 旧3社を OR。三菱レイヨンの旧出願は id 000006035 に統合済みで
#    「=三菱ケミカル」側に入っている（=三菱レイヨン 単独は48件しか残っていない）
LINES = [
    "[住友化学] =住友化学",
    "[富士フイルム] 富士フイルム NOT ビジネスイノベーション",
    "[日本ゼオン] 日本ゼオン",
    "[コニカミノルタ] コニカミノルタ",
    "[東レ] =東レ",
    "[リンテック] =リンテック",
    "[積水化学] =積水化学工業",
    "[デンカ] =デンカ",
    "[寺岡製作所] 寺岡製作所",
    "[スリーエム] スリーエム OR ミネソタマイニング",
    "[東洋紡] =東洋紡 OR =東洋紡績",
    "[旭化成] 旭化成",
    "[三菱ケミカル] =三菱ケミカル OR =三菱化学 OR =三菱樹脂 OR =三菱レイヨン",
]

FIELDS: dict[str, list[str]] = {
    "光学フィルム(G02B+G02F)": ["G02B", "G02F"],
    "回路材料(H05K+H01L)": ["H05K", "H01L"],
    "粘着(C09J)": ["C09J"],
    "分離膜(B01D)": ["B01D"],
}
FIELD_COMPANIES = {  # 表を分野ごとに絞って出すため（全社の全分野も別表で出す）
    "光学フィルム(G02B+G02F)": ["日東電工", "住友化学", "富士フイルム", "日本ゼオン",
                                 "コニカミノルタ", "東レ"],
    "粘着(C09J)": ["日東電工", "リンテック", "積水化学", "デンカ", "寺岡製作所",
                   "スリーエム"],
    "分離膜(B01D)": ["日東電工", "東レ", "東洋紡", "旭化成", "三菱ケミカル"],
}

Y0, Y1 = 1991, 2017          # 全期間合計の窓（IPCは2017で切る指示）
BUCKETS = [(1990, 1994), (1995, 1999), (2000, 2004), (2005, 2009),
           (2010, 2014), (2015, 2017)]
COLS = ["company_name", "application_number", "application_year", "ipc_codes"]


def build() -> pl.DataFrame:
    from patentpipe import views, webapp

    st = Settings.load()
    webapp._STATE.update(webapp._load())
    series = [s for s in webapp.resolve(LINES, suggest=False) if s.names]
    got = {s.label for s in series}
    want = {ln.split("]")[0][1:] for ln in LINES}
    if want - got:
        print(f"!! 当たらなかった系列: {sorted(want - got)}")
    for s in series:
        print(f"  [{s.label}] 当たった名前 {len(s.names)} 件: "
              + " / ".join(s.names[:5]) + (" …" if len(s.names) > 5 else ""))
    pairs = [(n, s.sid) for s in series for n in s.names]
    frame = views.build_company_frame_for_names(
        st, pairs, {s.sid: s.label for s in series})
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    frame.write_parquet(CACHE)
    print(f"競合フレーム {frame.height:,} 行 -> {CACHE}")
    return frame


def load_all() -> pl.DataFrame:
    comp = pl.read_parquet(CACHE, columns=COLS)
    nitto = (pl.read_parquet(NITTO, columns=COLS)
             .with_columns(pl.lit("日東電工").alias("company_name")))
    # 同一社内の重複出願番号は1回だけ数える（共同出願は両社に1回ずつでよい）
    return (pl.concat([nitto, comp])
            .unique(subset=["company_name", "application_number"]))


def with_flags(df: pl.DataFrame) -> pl.DataFrame:
    subs = pl.col("ipc_codes").list.eval(
        pl.element().str.replace_all(r"\s", "").str.slice(0, 4))
    return df.with_columns([
        subs.list.eval(pl.element().is_in(codes)).list.any()
        .fill_null(False).alias(f)
        for f, codes in FIELDS.items()
    ])


def md(df: pl.DataFrame, title: str) -> None:
    print(f"\n#### {title}\n")
    cols = df.columns
    print("| " + " | ".join(cols) + " |")
    print("|" + "|".join("---" for _ in cols) + "|")
    for r in df.iter_rows():
        print("| " + " | ".join("" if v is None else
                                (f"{v:,}" if isinstance(v, int) else
                                 f"{v:.1f}" if isinstance(v, float) else str(v))
                                for v in r) + " |")


def main(argv: list[str]) -> int:
    if "--build" in argv or not CACHE.exists():
        build()
    df = with_flags(load_all())
    order = ["日東電工"] + [ln.split("]")[0][1:] for ln in LINES]
    print(f"全 {df.height:,} 行（{df.get_column('company_name').n_unique()} 社）")

    # データの信頼域の確認: IPC付与率（全コード）と年カバー
    win = df.filter(pl.col("application_year").is_between(Y0, Y1))
    cov = (win.group_by("company_name")
           .agg(n=pl.len(),
                ipc_rate=(pl.col("ipc_codes").list.len() > 0).mean() * 100,
                y_min=pl.col("application_year").min(),
                y_max=pl.col("application_year").max())
           .sort(pl.col("company_name").map_elements(order.index, return_dtype=pl.Int64)))
    md(cov, f"各社の {Y0}-{Y1} 出願数と ipc_codes 付与率(%)・年カバー")

    # 1) 分野×会社×5年区間
    lab = pl.col("application_year")
    bucket = pl.when(lab < 1990).then(pl.lit(None, dtype=pl.String))
    for a, b in BUCKETS:
        bucket = bucket.when(lab <= b).then(pl.lit(f"{a}-{str(b)[2:]}"))
    dfb = df.with_columns(bucket.otherwise(pl.lit(None)).alias("bucket")).drop_nulls("bucket")
    for field in FIELDS:
        sub = dfb.filter(pl.col(field))
        wide = (sub.group_by("company_name", "bucket").agg(n=pl.len())
                .pivot(index="company_name", on="bucket", values="n")
                .fill_null(0))
        want_cols = ["company_name"] + [f"{a}-{str(b)[2:]}" for a, b in BUCKETS]
        for c in want_cols[1:]:
            if c not in wide.columns:
                wide = wide.with_columns(pl.lit(0).alias(c))
        wide = (wide.select(want_cols)
                .filter(pl.col("company_name").is_in(order))
                .sort(pl.col("company_name").map_elements(order.index,
                                                          return_dtype=pl.Int64)))
        md(wide, f"{field}: 会社×5年区間の出願件数（1990-94区間は社名解決が不完全）")

    # 2) 全期間合計とシェア、3) 自社ポートフォリオ内比率
    tot = (win.group_by("company_name")
           .agg([pl.len().alias("全出願")] +
                [pl.col(f).sum().alias(f) for f in FIELDS]))
    for field in FIELDS:
        names = FIELD_COMPANIES.get(field)
        t = tot if names is None else tot.filter(pl.col("company_name").is_in(names))
        denom = t.get_column(field).sum()
        out = (t.select(
            "company_name",
            pl.col(field).alias("件数"),
            (pl.col(field) / denom * 100).round(1).alias("分野内シェア%"),
            (pl.col(field) / pl.col("全出願") * 100).round(1).alias("自社内比率%"),
            pl.col("全出願"))
            .sort("件数", descending=True))
        md(out, f"{field}: {Y0}-{Y1} 合計・分野内シェア・自社出願に占める比率")

    # 全社×全分野の自社内比率（Q2 の比較用）
    share = tot.select(
        "company_name", "全出願",
        *[(pl.col(f) / pl.col("全出願") * 100).round(1).alias(f) for f in FIELDS]
    ).sort(pl.col("company_name").map_elements(order.index, return_dtype=pl.Int64))
    md(share, f"全社×全分野: 自社の全出願（{Y0}-{Y1}）に占める各分野の比率(%)")

    # 5) ピーク（5年区間と単年）
    peaks = []
    for field in FIELDS:
        for name in FIELD_COMPANIES.get(field, order):
            s = dfb.filter(pl.col(field) & (pl.col("company_name") == name))
            if s.height == 0:
                peaks.append((field, name, "-", "-", 0))
                continue
            bb = s.group_by("bucket").len().sort("len", descending=True).row(0)
            yy = (s.filter(pl.col("application_year").is_between(Y0, Y1))
                  .group_by("application_year").len()
                  .sort("len", descending=True))
            ytxt = f"{yy.row(0)[0]} ({yy.row(0)[1]}件)" if yy.height else "-"
            peaks.append((field, name, f"{bb[0]} ({bb[1]}件)", ytxt, s.height))
    md(pl.DataFrame(peaks, schema=["分野", "会社", "ピーク5年区間", "ピーク単年(91-17)",
                                   "区間合計"], orient="row"),
       "ピーク位置（5年区間は1990-2017、単年は1991-2017の窓で）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
