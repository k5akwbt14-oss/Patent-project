"""IR（有価証券報告書）のセグメント別業績を読む。G2「利益構成 vs 特許構成」の左半分。

## これは自動取得しない
セグメント名も区切りも会社が数年おきに変える。機械が追える形では公表されていないので、
**人が `data/ir/<company>_segments.csv` に写す**。出典URLを列に持たせて、
後から1行ずつ検証できるようにしてある。

CSVの列（この順で固定。増やすのは可、減らすのは不可）:

    fiscal_year, segment, revenue_million_jpy, operating_profit_million_jpy,
    source_url, note

- `fiscal_year` は決算年度の西暦4桁。3月期決算なら FY2024 = 2025年3月期 → `2024`
- 単位は百万円に統一
- 全社共通費・消去は `segment` を `調整額` にした行
- **値が取れなかったセルは空欄**。推測値・按分値は入れない（空欄のまま図に穴を出す）

## 特許の年度とどう合わせるか
特許は**出願年（暦年）**、IRは**会計年度**。3月期決算なので FY2024 は
2024年4月〜2025年3月で、暦年2024年とほぼ重なる。`fiscal_year` をそのまま
出願年に対応させる。1〜3月の3ヶ月ぶんがずれるが、年次の構成比を比べる用途では
無視できる。**この対応付けは図の注記に書く**（黙って重ねない）。
"""
from __future__ import annotations

from pathlib import Path

import polars as pl

from ..config import repo_root

# 調整額・消去。セグメントの構成比を出すときは除く
ADJUSTMENT = {"調整額", "全社・消去", "消去又は全社", "調整", "全社費用"}

REQUIRED = ["fiscal_year", "segment", "revenue_million_jpy",
            "operating_profit_million_jpy"]


class IRDataError(ValueError):
    """IR CSV が契約どおりでない。"""


def load_ir_segments(path: str | Path) -> pl.DataFrame:
    """IRのセグメント別業績を読む。列: fiscal_year / segment / revenue / profit / …

    空欄は null のまま残す（0で埋めない。「利益0」と「不明」は違う）。
    """
    p = Path(path)
    if not p.is_absolute():
        p = repo_root() / p
    if not p.exists():
        raise IRDataError(
            f"IRデータが無い: {p}\n"
            f"  有価証券報告書のセグメント情報から手で作る。列は {', '.join(REQUIRED)}")

    df = pl.read_csv(p, infer_schema_length=0)  # 全部文字列で読んでから型を付ける
    missing = [c for c in REQUIRED if c not in df.columns]
    if missing:
        raise IRDataError(f"{p}: 列が足りない: {missing}")

    out = df.with_columns(
        pl.col("fiscal_year").cast(pl.Int64, strict=False),
        pl.col("segment").str.strip_chars(),
        # 桁区切りカンマ・全角マイナス・△（会計の負記号）を吸収する
        *[pl.col(c).str.replace_all(r"[,\s，]", "")
            .str.replace("△", "-").str.replace("▲", "-").str.replace("−", "-")
            .cast(pl.Float64, strict=False).alias(c)
          for c in ("revenue_million_jpy", "operating_profit_million_jpy")],
    ).drop_nulls("fiscal_year")

    if out.height == 0:
        raise IRDataError(f"{p}: 有効な行が0（fiscal_year が読めない）")
    return out


def profit_composition(ir: pl.DataFrame, positive_only: bool = True) -> pl.DataFrame:
    """会計年度 × セグメントの営業利益構成比。G2 の左半分。

    `positive_only=True` のとき**赤字セグメントを構成比の計算から外す**。
    100%積み上げ棒に負の値は載らないし、赤字が1つあると他の合計が100%を超えて
    図が破綻するため。外した年と金額は `excluded_negative` 列に残す。

    列: fiscal_year / segment / profit / share / year_total / excluded_negative
    """
    df = ir.filter(~pl.col("segment").is_in(list(ADJUSTMENT)))
    df = df.drop_nulls("operating_profit_million_jpy").rename(
        {"operating_profit_million_jpy": "profit"})
    if df.height == 0:
        return pl.DataFrame(schema={"fiscal_year": pl.Int64, "segment": pl.Utf8,
                                    "profit": pl.Float64, "share": pl.Float64,
                                    "year_total": pl.Float64,
                                    "excluded_negative": pl.Float64})
    neg = (df.filter(pl.col("profit") < 0)
             .group_by("fiscal_year").agg(pl.col("profit").sum().alias("excluded_negative")))
    if positive_only:
        df = df.filter(pl.col("profit") >= 0)
    return (
        df.with_columns(pl.col("profit").sum().over("fiscal_year").alias("year_total"))
        .with_columns(
            pl.when(pl.col("year_total") != 0)
              .then(pl.col("profit") / pl.col("year_total"))
              .otherwise(None).alias("share"))
        .join(neg, on="fiscal_year", how="left")
        .select("fiscal_year", "segment", "profit", "share",
                "year_total", "excluded_negative")
        .sort(["fiscal_year", "segment"])
    )


def revenue_composition(ir: pl.DataFrame) -> pl.DataFrame:
    """会計年度 × セグメントの売上構成比。利益が非公表の年の代替に使う。"""
    df = (ir.filter(~pl.col("segment").is_in(list(ADJUSTMENT)))
            .drop_nulls("revenue_million_jpy").rename({"revenue_million_jpy": "revenue"}))
    if df.height == 0:
        return pl.DataFrame(schema={"fiscal_year": pl.Int64, "segment": pl.Utf8,
                                    "revenue": pl.Float64, "share": pl.Float64,
                                    "year_total": pl.Float64})
    return (
        df.with_columns(pl.col("revenue").sum().over("fiscal_year").alias("year_total"))
        .with_columns((pl.col("revenue") / pl.col("year_total")).alias("share"))
        .select("fiscal_year", "segment", "revenue", "share", "year_total")
        .sort(["fiscal_year", "segment"])
    )


def align_to_segment_map(ir: pl.DataFrame, smap) -> tuple[pl.DataFrame, list[str]]:
    """IRのセグメント名を対応表のセグメント名に寄せる（別名は `ir_names` で解決）。

    寄せられなかった名前を第2要素で返す。**勝手に「その他」へ畳まない。**
    日東電工なら FY2009以前の `工業用材料 / 電子材料 / 機能材料` がここに出る。
    公式な旧→新の対応表は開示されていないので、機械が寄せてはいけない。
    呼び出し側が「この年は比較できない」と判断するための出口。
    """
    lookup = smap.ir_lookup
    names = set(ir.get_column("segment").unique().to_list())
    unknown = sorted(n for n in names if n not in lookup and n not in ADJUSTMENT)
    aligned = ir.with_columns(
        pl.col("segment").replace_strict(lookup, default=None)
          .fill_null(pl.col("segment")).alias("segment"))
    return aligned, unknown
