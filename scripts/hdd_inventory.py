"""受領HDDの原本目録を作る（P0）。

入力:
  data/inventory/hdd_files.csv   … HDD全ファイルの一覧（パス・サイズ・更新日）
  data/inventory/iso_contents.csv … 整理標準化ISOを開いて調べた収録マスタ（scripts/iso_scan.py）
出力:
  docs/HDD_INVENTORY.md

**HDDは変換後に保管するため、「何がどこに何年分あったか」の記録はこの出力が正。**
だからこそ、ここが嘘をつくと後から検証できない。過去に以下の偽陽性を出したので、
同じ罠を踏まないよう判定ロジックにコメントを残してある:
  - 発行日を「7日刻みの格子」と仮定して欠週を数えた → 祝日ずれで68週欠けと誤報（実際は約19週）
  - 通番の欠けを min..max の連番で判定 → 遡及一括データの通番99が max を押し上げ、26〜98が欠番と誤報
  - 「XML版/SGML版」を対で数えた → 両者は収録マスタが別物なので、対応を論じること自体が誤り
"""
from __future__ import annotations

import re
from datetime import date
from pathlib import Path

import polars as pl

REPO = Path(__file__).resolve().parents[1]
INV = REPO / "data" / "inventory"
CSV = INV / "hdd_files.csv"
ISO_CSV = INV / "iso_contents.csv"
OUT = REPO / "docs" / "HDD_INVENTORY.md"

WEEK_RE = re.compile(r"^(?P<date>\d{8})_up$")

# 収録マスタの日本語名（ISO内 /patent/<master>/ のディレクトリ名）
MASTER_JA = {
    "appm": "出願マスタ",
    "registrm": "登録マスタ",
    "searchm": "サーチマスタ(Fターム等)",
    "appealm": "審判マスタ",
    "cdocm": "引用文献マスタ",
    "ipcm": "IPCマスタ",
}

# 通常の週次通番と区別すべき「遡及一括データ」の通番。
# 2004年の30巻・2005/2006年の.BINがこれにあたり、連番判定から除外しないと欠番を誤報する。
RETRO_SEQ = 99


def gb(n: float) -> float:
    return round(n / 1024**3, 2)


def load_files() -> pl.DataFrame:
    df = pl.read_csv(CSV)
    parts = df["path"].str.replace_all(r"^[A-Za-z]:\\", "").str.split("\\")
    return df.with_columns(
        parts.list.get(0, null_on_oob=True).alias("category"),
        parts.list.get(1, null_on_oob=True).alias("dataset"),
        parts.list.get(2, null_on_oob=True).alias("sub1"),
    )


def dataset_table(df: pl.DataFrame) -> str:
    g = (
        df.group_by(["category", "dataset"])
        .agg(pl.len().alias("files"), pl.col("bytes").sum().alias("bytes"))
        .sort("bytes", descending=True)
    )
    lines = ["| 区分 | データセット | 容量 | ファイル数 |", "|---|---|---:|---:|"]
    for r in g.iter_rows(named=True):
        if r["dataset"] is None:  # ドライブ直下のBUFFALO付属ファイル等
            continue
        lines.append(
            f"| {r['category']} | {r['dataset']} | {gb(r['bytes']):,.2f} GB | {r['files']:,} |"
        )
    total = df["bytes"].sum()
    lines.append(f"| **合計**（ドライブ直下の付属ファイル5件含む） | | **{gb(total):,.2f} GB** | **{len(df):,}** |")
    return "\n".join(lines)


def image_inventory(df: pl.DataFrame) -> str:
    """整理標準化イメージの本数を、拡張子と遡及/週次で正しく分けて数える。"""
    img = df.filter(
        pl.col("path").str.contains("特許整理標準化", literal=False)
        & pl.col("ext").str.to_uppercase().is_in([".ISO", ".BIN"])
    )
    by_ext = img.group_by(pl.col("ext").str.to_uppercase()).agg(
        pl.len().alias("n"), pl.col("bytes").sum().alias("bytes")
    ).sort("ext")
    lines = ["| 拡張子 | 本数 | 容量 |", "|---|---:|---:|"]
    for r in by_ext.iter_rows(named=True):
        lines.append(f"| `{r['ext']}` | {r['n']:,} | {gb(r['bytes']):,.1f} GB |")
    lines.append(f"| **合計** | **{len(img):,}** | **{gb(img['bytes'].sum()):,.1f} GB** |")
    lines.append("")
    lines.append(
        "**`.BIN` も中身はISOイメージ**（`P2005-99` / `P2006-99` の遡及一括データ）。"
        "拡張子を `.ISO` だけで拾うと静かに取りこぼすので、収集は必ず両方を対象にすること。"
    )
    return "\n".join(lines)


def master_coverage() -> str:
    """年 × 収録マスタ × 形式。ISOを実際に開いて調べた結果（iso_scan.py）に基づく。"""
    if not ISO_CSV.exists():
        return "（`scripts/iso_scan.py` 未実行）"
    t = pl.read_csv(ISO_CSV).filter(pl.col("master") != "(root)")

    lines = ["### 収録マスタ別の合計", "", "| マスタ | 内容 | 容量 | 収録年 | 形式 |", "|---|---|---:|---|---|"]
    g = (
        t.group_by("master")
        .agg(
            pl.col("bytes").sum().alias("bytes"),
            pl.col("iso_year").min().alias("y0"),
            pl.col("iso_year").max().alias("y1"),
            pl.col("label_fmt").unique().alias("fmts"),
        )
        .sort("bytes", descending=True)
    )
    for r in g.iter_rows(named=True):
        fmts = "/".join(sorted(x for x in r["fmts"] if x))
        lines.append(
            f"| `{r['master']}` | {MASTER_JA.get(r['master'], '?')} | {gb(r['bytes']):,.2f} GB "
            f"| {r['y0']}–{r['y1']} | {fmts} |"
        )

    lines += ["", "### 形式ごとの収録マスタ（ここが設計上の急所）", ""]
    q = (
        t.group_by(["label_fmt", "master"])
        .agg(pl.len().alias("n"), pl.col("bytes").sum().alias("bytes"))
        .sort(["label_fmt", "bytes"], descending=[False, True])
    )
    lines += ["| 形式 | マスタ | 収録イメージ数 | 容量 |", "|---|---|---:|---:|"]
    for r in q.iter_rows(named=True):
        lines.append(
            f"| {r['label_fmt']} | `{r['master']}` {MASTER_JA.get(r['master'], '')} "
            f"| {r['n']:,} | {gb(r['bytes']):,.1f} GB |"
        )

    # 年 × マスタ（容量GB）
    lines += ["", "### 年 × 収録マスタ（容量GB）", ""]
    p = (
        t.group_by(["iso_year", "master"])
        .agg(pl.col("bytes").sum().alias("b"))
        .with_columns((pl.col("b") / 1024**3).round(1).alias("GB"))
        .drop("b")
        .pivot(on="master", index="iso_year", values="GB")
        .sort("iso_year")
        .fill_null(0)
    )
    cols = [c for c in p.columns if c != "iso_year"]
    lines.append("| 年 | " + " | ".join(f"`{c}`" for c in cols) + " |")
    lines.append("|---|" + "---:|" * len(cols))
    for r in p.iter_rows(named=True):
        lines.append(
            f"| {r['iso_year']} | " + " | ".join(f"{r[c]:,.1f}" for c in cols) + " |"
        )

    # 通番の欠け（遡及データの通番は除外して判定する）
    lines += ["", "### 週次通番の連続性", ""]
    seqs = (
        t.select("iso_year", "seq", "label_fmt")
        .unique()
        .filter(pl.col("seq") != RETRO_SEQ)  # ★遡及一括データを混ぜると欠番を誤報する
    )
    gaps: list[str] = []
    for (year, fmt), sub in seqs.group_by(["iso_year", "label_fmt"], maintain_order=True):
        s = sorted(sub["seq"].to_list())
        if not s:
            continue
        missing = [x for x in range(min(s), max(s) + 1) if x not in s]
        if missing:
            gaps.append(f"- {year} {fmt}: 通番 {missing} が欠番")
    lines.append(
        "遡及一括データ（通番99）を除外して判定。"
        + ("**欠番なし**（各年で連番）" if not gaps else "")
    )
    lines += gaps
    return "\n".join(lines)


def fulltext_coverage(df: pl.DataFrame) -> str:
    """本文の週次カバレッジ。

    ★7日刻みの格子で「欠け」を数えてはいけない。特許庁は発行曜日を途中で変えており、
      祝日でも1日ずれる。位相がずれた瞬間に以降が全部「欠け」と誤判定される。
      実際の日付差分の分布を見て、明らかに長い空白だけを欠落として報告する。
    """
    ft = df.filter(pl.col("path").str.contains("公報高精度テキストデータ", literal=False))
    weeks = sorted({m.group("date") for s in ft["sub1"].drop_nulls().unique() if (m := WEEK_RE.match(s))})
    if not weeks:
        return "（週次フォルダが見つからない）"
    days = [date(int(w[:4]), int(w[4:6]), int(w[6:8])) for w in weeks]
    deltas = [(days[i + 1] - days[i]).days for i in range(len(days) - 1)]

    dist: dict[int, int] = {}
    for d in deltas:
        dist[d] = dist.get(d, 0) + 1
    dow = {}
    for d in days:
        name = "月火水木金土日"[d.weekday()]
        dow[name] = dow.get(name, 0) + 1

    # 10日以上空いていれば「発行なし週あり」とみなす（祝日ずれは最大でも8〜9日）
    long_gaps = [
        (days[i], days[i + 1], deltas[i]) for i in range(len(deltas)) if deltas[i] >= 10
    ]
    missing_weeks = sum(round(g[2] / 7) - 1 for g in long_gaps)

    out = [
        f"**収録期間**: {weeks[0]} 〜 {weeks[-1]}／週次フォルダ {len(weeks)} 本、"
        f"ファイル {len(ft):,} 件、{gb(ft['bytes'].sum()):,.2f} GB",
        "",
        "**発行曜日**: " + " / ".join(f"{k}{v}" for k, v in sorted(dow.items(), key=lambda kv: -kv[1]))
        + " ← 途中で曜日が変わっている。7日固定で欠週を数えると全部ずれる",
        "",
        "**発行間隔の分布**: " + ", ".join(f"{k}日×{v}" for k, v in sorted(dist.items())),
        "",
        f"**実際に発行が無い週**: 約 {missing_weeks} 週（10日以上空いた箇所のみを計上）",
    ]
    if long_gaps:
        out.append("")
        out.append("| 直前の発行 | 次の発行 | 空き | 欠落週数 |")
        out.append("|---|---|---:|---:|")
        for a, b, d in long_gaps:
            out.append(f"| {a} | {b} | {d}日 | {round(d/7)-1} |")
        out.append("")
        out.append(
            "6〜7週の長い空白が2箇所ある（2018年春・2018年末〜2019年始）。"
            "取り込み時に「その期間の本文が無い」と分かる形にしておくこと。"
        )
    return "\n".join(out)


def standard_data_tables(df: pl.DataFrame) -> str:
    sd = df.filter(
        pl.col("path").str.contains("特許情報標準データ", literal=False)
        & pl.col("name").str.ends_with(".tar.gz")
    )
    lines = ["| tarball | 容量 | SSDへ生コピー |", "|---|---:|---|", ]
    for r in sd.sort("name").iter_rows(named=True):
        copied = "— （商標見本のため除外）" if r["name"] == "15.tar.gz" else "済"
        lines.append(f"| {r['name']} | {gb(r['bytes']):,.2f} GB | {copied} |")
    return "\n".join(lines)


def main() -> None:
    df = load_files()
    body = f"""# 受領HDD 原本目録

`scripts/hdd_inventory.py` が `data/inventory/*.csv` から自動生成。
**HDDは変換後に保管するため、「何がどこに何年分あったか」の記録はこのファイルが正。**
（目録CSVは `.gitignore` の例外としてGitに載せてある。C:の1コピーだけにしないこと）

- ドライブ: `D:` BUFFALO HD-NRLD-A 5,589GB
- 走査ファイル数: {len(df):,}
- 合計: {gb(df['bytes'].sum()):,.2f} GB
- 走査日: 2026-08-13

## 1. データセット別

{dataset_table(df)}

## 2. 特許整理標準化データ（パルケ化の対象・最大 1,691.7GB）

**中身は「XML版とSGML版の2形式」ではない。6つのマスタが形式ごとに違う配分で入っている。**
（この誤解のまま設計すると、審判マスタと2002-2004年の主要マスタを丸ごと取り落とす）

{image_inventory(df)}

{master_coverage()}

### 設計上の要点

- **審判マスタ(`appealm`)は18年間ずっとSGMLにしかない。** XML版イメージには一度も入っていない
- **2002〜2004年は主要マスタもSGML。** XML版は2003年に2本だけ、本格化は2004年から
- したがって `field_map.yaml` は **SGML期／XML期の2プロファイル**が必要。
  タグ名も階層も両世代で共通していない（例: 出願番号は SGML `filing-info/application-number` に対し
  XML `application-reference/document-id/doc-number`）
- 文字コードは両世代とも **EUC-JP**、XML宣言なし、ルート要素なしで
  レコードが1ファイルに1,000個並ぶ（非整形式）。前後を包んでから読む必要がある
- **各データディレクトリに `NNNN.ctg` カタログが必ず同梱**されている。
  これは変換後の件数突合（受入テスト）に使える

### 読み取りに難のあるイメージ 2本（対処済み）

| イメージ | 症状 | 対処 |
|---|---|---|
| `2015/P2015-34(01_01)20151125.ISO` | UDF領域が空なのにUDF宣言(BEA01)がある | メモリ上で宣言を無効化して読む（`iso_reader.py` 2段目）|
| `2014/P2014-21(01_01)20150121.ISO` | パステーブルのLE/BE不一致・`file structure version`=0（焼き付けツールの不良）| Windows標準マウント（読み取り専用）で読む（3段目）|

いずれも**データ自体は無傷**で、全1,135本が `src/patentpipe/iso_reader.py` の3段フォールバックで読める。
HDDには一切書き込んでいない。

## 3. 特許情報標準データ（生コピー済み）

2026-02-28 時点の全件スナップショット（以降の差分はバルクサイトから取得）。中身はTSV。

{standard_data_tables(df)}

`15.tar.gz` は `upd_t_sample.tsv` 1本（展開93GB）＝**商標見本**のみ。
日本特許の分析には不要なのでSSDへは未コピー。**四法対応時に必要になるのでHDDから取ること**
（→ `docs/MASTER_PLAN.md` §7）。

## 4. 公報高精度テキスト（本文・生コピー済み）

{fulltext_coverage(df)}

**本文が存在するのは4年分だけ**（2016-05〜2020-04）。本文由来の指標（実施例数など）は
この期間しか出せないので、指標側に有効期間を持たせること。

## 5. SSDへの配置状況

| 配置先 | 内容 | 状態 |
|---|---|---|
| `E:\\patent-master\\raw\\standard_data` | 特許情報標準データ（15.tar.gz 除く） | 生コピー済み 20.08 GB |
| `E:\\patent-master\\raw\\fulltext_src` | 公報高精度テキスト | 生コピー済み 2.01 GB |
| `E:\\patent-master\\raw\\supplement` | 補完データ | 生コピー済み 0.07 GB |
| `E:\\patent-master\\master` | 整理標準化のパルケ化結果 | **未着手（P4）** |

生コピーは robocopy で FAILED 0 件。ただし robocopy はハッシュ検証をしないので、
**HDDを保管する前にチェックサム照合を1回行う**こと（→ `docs/MASTER_PLAN.md` P0完了条件）。
"""
    OUT.write_text(body, encoding="utf-8")
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
