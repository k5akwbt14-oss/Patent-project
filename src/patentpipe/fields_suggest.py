"""分野（技術セグメント）の提案 — 選んだ会社の**実データから**軸を切り出す。

## なぜ要るか
大企業は事業が多岐にわたる。パナソニックを1本の折れ線にしても
「電池が伸びて照明が畳まれた」ことは見えない。分野を選んで初めて分析になる。

## なぜ実データから切るか（IRからではなく）
事業セグメント（IRの区分）と特許の分類は**一致しない**。IRの「エナジー」に対応する
IPCが何かは結局こちらで決めることになり、しかも会社ごと・年ごとに変わる。
特許データから切れば、少なくとも**その会社が実際に何を出願しているか**は動かない。
IRのセグメント名を当てたい場合は、ここで出た候補に人が名前を付ければよい
（`config/fields.yaml` に書けば以降プリセットとして選べる）。

## 粒度は「製品群」に寄せる（2026-08-17 実測で変更）
ユーザーの指摘: **企業の技術開発は新製品開発が目的なので、製品群で分けたい。**
4通りを実データ23.5万行で比べた（`scripts/probe_grouping.py`）:

| 切り方 | 結果 |
|---|---|
| IPCサブクラス（`G02B`） | 粗い。**ズームレンズと偏光板が同じ群**になる |
| **IPCメイングループ（`G02B5`）** | **製品の粒度**。G02B5=偏光板 / C09J7=粘着シート / B41J2=インクジェット記録装置 |
| Fタームテーマ（`4F100`） | 付与率42.9%。1出願に何テーマも付き**合計108%**。群として使えない |
| 発明の名称のn-gram | 形態素解析器なしでは「ィルム」「脂組成物」等に割れる。使い物にならない |

→ **メイングループを既定**にし、サブクラスは「粗く見る」オプションに落とした。

## 群の名前は**データから採る**（分類名データを待たない）
IPCの日本語名称の正本は特許庁の PMGS（分類名称データ）だが未取得
（`docs/JPO_ACCESS.md`）。しかも PMGS の名称は技術の言葉であって製品の言葉ではない。

そこで **その群で最も多い発明の名称**を群の名前にする。実測でこうなる:

    G02B5 → 偏光板        C09J7 → 粘着シート    B41J2 → 画像形成装置
    G02F1 → 液晶表示装置   G11B5 → 磁気記録媒体   A61B6 → 放射線画像撮影装置

これは**その会社が実際にその分類で何を出しているか**そのものなので、
IPCの正式名称より製品群に近い。`config/ipc_subclass_ja.yaml` の簡易名は
技術側のヒントとして併記するだけに格下げした。

## IRの事業セグメントとの関係
「IR資料から製品群を取る」案もある（ユーザー提案）。**自動化はしない**方針:
- IRが教えるのは**セグメント名**だけで、「どの特許がどのセグメントか」は
  結局こちらで対応表を作ることになる。会社ごとに違うのでスケールしない
- セグメントは会社ごとに範囲が違うので**横比較（RTA等）に使えない**
- 数年おきに再編されるので**時系列で追えない**

→ 機械が決める共通軸（この関数）を一次に置き、IR由来のセグメントは
**主役企業だけ人が `config/fields.yaml` に定義する**二次の軸にする。
ここで出た候補がその紐づけの下敷きになる（`yaml_snippet()` が断片を出す）。
"""
from __future__ import annotations

from pathlib import Path

import polars as pl
import yaml

from .config import Field, config_dir, load_fields

# 提案に出すサブクラス数の上限
TOP_N = 24
# 代表的な発明の名称をいくつ見せるか
EXAMPLES = 3
# これ未満の件数のサブクラスは候補にしない（ノイズ）
MIN_APPS = 20


def load_subclass_names(path: Path | None = None) -> dict[str, str]:
    """IPCサブクラス → 日本語名。無ければ空dict（コードだけ表示になる）。"""
    path = path or (config_dir() / "ipc_subclass_ja.yaml")
    if not path.exists():
        return {}
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return {str(k).upper(): str(v) for k, v in (raw.get("subclasses") or {}).items()}


def _key_expr(level: str) -> pl.Expr:
    """IPCコード → 群のキー。

    `product`  : メイングループ（`G02B5/30` → `G02B5`）＝製品の粒度
    `tech`     : サブクラス（`G02B5/30` → `G02B`）＝技術分野の粒度
    """
    n = pl.col("_ipc").str.replace_all(r"\s", "").str.to_uppercase()
    if level == "tech":
        return n.str.slice(0, 4)
    return n.str.extract(r"^([A-Z]\d{2}[A-Z]\d+)")


# 製品名を採るときに落とす接尾（「偏光板の製造方法」→「偏光板」）
_TAIL = ["およびその製造方法", "及びその製造方法", "とその製造方法", "並びにその製造方法",
         "の製造方法", "の製造装置", "の形成方法", "の作製方法", "の製法", "の製造",
         "およびその製造法", "及びその製造法", "の生産方法", "の使用方法"]


def product_name(title: str | None) -> str:
    """発明の名称 → 群の見出しに使う製品名。

    特許のタイトルは「〇〇の製造方法」の型が多い。作り方は製品ではないので落とす。
    列挙（「A および B」）は先頭だけ採る。
    """
    if not title:
        return ""
    t = str(title).strip()
    for tail in _TAIL:
        if t.endswith(tail):
            t = t[: -len(tail)]
            break
    for sep in ("、", "，", ",", "および", "及び", "並びに", "ならびに", "／", "/"):
        if sep in t:
            t = t.split(sep)[0]
            break
    return t.strip("　 ・()（）")[:22]


def suggest(frame: pl.DataFrame, top: int = TOP_N, level: str = "product") -> pl.DataFrame:
    """フレーム（1行=出願×会社）から製品群の候補を作る。

    **筆頭IPC**で数える。全IPCで数えると1出願が何群にも入り、
    「どこが主戦場か」が薄まる（`settings.field_match` の既定も primary）。
    筆頭が無い出願は付与されている先頭のIPCで代用する。

    ## 同じ製品名になったコードは1群に畳む（2026-08-17 追加）
    同じ製品が観点別に複数のメイングループへ割れることが他業種の実測で分かった:

        F24F1 / F24F11 / F24F13 / F24F140 → 全部「空気調和機」
        G03G15 / G03G21 / B41J29          → 全部「画像形成装置」
        H04N5 ほか12コード                 → 全部「撮像装置」（53,750件）

    **最頻の発明の名称が同じ群は畳む。** 上位20群のカバー率が実測で
    +4.5〜+13.2pt 上がる（自動車/電機/機械で顕著。化学は元々ほぼ割れない）。

    返す列: code / codes / name / tech / n / share / companies / examples / n_companies
      code  … 代表のIPCコード（群の中で最大のもの）
      codes … 畳んだ全コード。**絞り込みはこれ全部で行う**
      name  … その群で最も多い発明の名称（＝製品名）。**これが見出し**
      tech  … IPCサブクラスの簡易名（技術側のヒント。無ければ空）
    """
    empty = pl.DataFrame(schema={
        "code": pl.Utf8, "codes": pl.List(pl.Utf8), "name": pl.Utf8, "tech": pl.Utf8,
        "n": pl.UInt32, "share": pl.Float64, "companies": pl.Utf8,
        "examples": pl.Utf8, "n_companies": pl.UInt32,
    })
    if frame.height == 0:
        return empty

    df = frame.with_columns(
        pl.coalesce(
            pl.col("ipc_primary"),
            pl.col("ipc_codes").list.first(),
        ).alias("_ipc")
    ).drop_nulls("_ipc").with_columns(_key_expr(level).alias("ipc")).drop_nulls("ipc")
    if df.height == 0:
        return empty

    total = df.height

    # コード → 最頻の発明の名称（＝製品名）。これを群のキーにする
    counts = df.group_by("ipc").len().rename({"len": "_n"})
    head = (
        df.drop_nulls("invention_title")
        .filter(pl.col("invention_title").str.len_chars() > 1)
        .group_by(["ipc", "invention_title"]).len()
        .sort(["len", "invention_title"], descending=[True, False])
        .group_by("ipc").agg(pl.col("invention_title").first().alias("_head"))
    )
    key = {r["ipc"]: (product_name(r["_head"]) or r["ipc"])
           for r in head.iter_rows(named=True)}
    df = df.with_columns(
        pl.col("ipc").replace_strict(key, default=None)
        .fill_null(pl.col("ipc")).alias("code")
    )

    # 群 → 所属コード（件数の多い順）。先頭が代表コード
    member = (
        counts.with_columns(
            pl.col("ipc").replace_strict(key, default=None)
            .fill_null(pl.col("ipc")).alias("code"))
        .sort("_n", descending=True)
        .group_by("code").agg(pl.col("ipc").alias("codes"))
    )

    per_company = (
        df.group_by(["code", "company_name"]).len()
        .sort("len", descending=True)
        .group_by("code")
        .agg(pl.col("company_name").alias("_cos"), pl.col("len").alias("_ns"))
    )
    titles = (
        df.drop_nulls("invention_title")
        .filter(pl.col("invention_title").str.len_chars() > 1)
        .group_by(["code", "invention_title"]).len()
        .sort("len", descending=True)
        .group_by("code")
        .agg(pl.col("invention_title").head(EXAMPLES).alias("_titles"))
    )

    names = load_subclass_names()
    out = (
        df.group_by("code").len().rename({"len": "n"})
        .filter(pl.col("n") >= MIN_APPS)
        .join(member, on="code", how="left")
        .join(per_company, on="code", how="left")
        .join(titles, on="code", how="left")
        .with_columns(
            (pl.col("n") / total).alias("share"),
            pl.col("_cos").list.len().cast(pl.UInt32).alias("n_companies"),
            pl.col("codes").list.first().alias("_rep"),
        )
        .with_columns(
            # 技術側のヒントはサブクラスの簡易名（代表コードの4桁で引く）
            pl.col("_rep").str.slice(0, 4).replace_strict(names, default=None).alias("tech"),
            pl.col("code").alias("name"),
        )
        .sort("n", descending=True)
        .head(top)
    )

    # 「どの会社の分野か」を1文字列に畳む（画面もCSVもこれで足りる）
    cos = [
        " / ".join(f"{c} {n:,}"
                   for c, n in list(zip(r["_cos"] or [], r["_ns"] or []))[:4])
        for r in out.iter_rows(named=True)
    ]
    ex = [" ／ ".join((r["_titles"] or [])[:EXAMPLES]) for r in out.iter_rows(named=True)]
    return out.with_columns(
        pl.Series("companies", cos, dtype=pl.Utf8),
        pl.Series("examples", ex, dtype=pl.Utf8),
    ).rename({"_rep": "code_rep"}).with_columns(
        pl.col("code_rep").alias("code")
    ).select("code", "codes", "name", "tech", "n", "share",
             "n_companies", "companies", "examples")


def coverage(frame: pl.DataFrame) -> dict:
    """分類が付いている出願がどれだけあるか。

    **これを出さないと提案を読み違える。** 分類の出どころ（整理標準化データ）は
    2001-04〜2019-09 しか無いので、直近年の出願にはIPCが付いていない。
    「近年この分野が消えた」ように見えたら、まずここを疑うこと。
    """
    if frame.height == 0:
        return {"rows": 0, "classified": 0, "share": 0.0, "y0": None, "y1": None}
    has = frame.filter(
        pl.col("ipc_primary").is_not_null() | (pl.col("ipc_codes").list.len() > 0)
    )
    years = has.get_column("application_year").drop_nulls()
    return {
        "rows": frame.height,
        "classified": has.height,
        "share": has.height / frame.height,
        "y0": int(years.min()) if years.len() else None,
        "y1": int(years.max()) if years.len() else None,
    }


def field_from_codes(codes: list[str], labels: dict[str, str] | None = None) -> Field:
    """選ばれた群を、既存の分野フィルタが食える `Field` にする。

    `analyze.apply_field_filter()` は `Field` を受けて絞る。提案から選んだ群も
    `fields.yaml` のプリセットも**同じ道を通す**ので、指標側には手を入れない。

    Args:
        labels: コード → 表示名（画面が渡す製品名）。無ければIPCの簡易名で代用
    """
    fallback = load_subclass_names()
    labels = labels or {}
    codes = [c.strip().replace(" ", "").upper() for c in codes if c and c.strip()]

    def one(c: str) -> str:
        nm = labels.get(c) or fallback.get(c[:4])
        return f"{nm}（{c}）" if nm else c

    label = " + ".join(one(c) for c in codes)
    return Field(field_id="sel_" + "_".join(codes).lower().replace("/", ""),
                 name=label or "全分野", scheme="ipc", codes=codes)


def yaml_snippet(codes: list[str], name: str, labels: dict[str, str] | None = None) -> str:
    """選んだ群を `config/fields.yaml` に貼れる形にする。

    自動で書き込まない。**断片を出すだけ**にして採否は人が決める
    （`houjin.py` の法人番号突合と同じ方針）。IR資料の事業セグメントを
    自前の分野として登録していく口はここ。
    """
    labels = labels or {}
    fld = field_from_codes(codes, labels)
    lines = [
        "  # 画面で選んだ群。名前はIR資料の事業セグメント名などに書き換えてよい",
        f"  - field_id: {fld.field_id}",
        f"    name: {name or fld.name}",
        "    scheme: ipc",
        f"    codes: [{', '.join(fld.codes)}]",
    ]
    for c in fld.codes:
        if labels.get(c):
            lines.append(f"    # {c} = {labels[c]}")
    return "\n".join(lines)


def presets() -> list[dict]:
    """`config/fields.yaml` に人が定義した分野（提案とは別枠で選べるようにする）。"""
    return [{"field_id": f.field_id, "name": f.name,
             "scheme": f.scheme, "codes": list(f.codes)} for f in load_fields()]
