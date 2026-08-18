"""公報高精度テキスト（本文）→ 正規化Parquet。

## 相手の性質（実測）
- SSD上に `raw/fulltext_src/<YYYYMMDD>_up/JPA_*.zip` の形で 2.1GB / zip 1,456本
- zip の中は `DOCUMENT/T/<階層>/<番号>.TXT`（`.IMG` / `.POS` は0バイト）
- **EUC-JP**。`(11)【公表番号】` のようなタグ付きテキスト
- 見出しは全角の `【…】`

## ★収録は 2016-05〜2020-04 の4年分だけ
しかもその中に6〜7週の空白が2箇所ある（2018年春・2018年末〜2019年始）。
本文由来の指標はこの期間しか出せないので、`schema.FULLTEXT.coverage` を
必ず読ませること。読まないと「本文が無いだけの年」が「実施例ゼロ」に見える。

## 番号は和暦で入っている
`特表昭６３−５０２１０６` のように**全角＋和暦**。
そのままでは他テーブルの `1988502106` 形式と突き合わない。
和暦を西暦に直し、全角を半角にしてから使う。
"""
from __future__ import annotations

import re
import time
import unicodedata
import zipfile
from pathlib import Path
from typing import Iterable, Iterator

import polars as pl

from . import schema as sch
from .build_master import COL_IMAGE, staging_dir
from .config import Settings

# 見出し。全角の【…】で囲まれる
_HEAD = re.compile(r"【([^】]{2,24})】")

# 和暦 → 西暦の開始年（元年 = その年）。
# ★公報番号では元号が**1文字に省略される**（特表昭63-502106）。
#   「昭和」だけを見ていると和暦のものが1件も取れない
_ERA = {
    "明治": 1867, "明": 1867, "大正": 1911, "大": 1911,
    "昭和": 1925, "昭": 1925, "平成": 1988, "平": 1988,
    "令和": 2018, "令": 2018,
}
_ERA_NUM = re.compile(r"(明治|大正|昭和|平成|令和)\s*(\d+)")

# 「特表昭６３−５０２１０６」「特願昭６２−５００１３５」から
# 種別/元号/年/番号 を取る。★出願番号は `特願` なので願も入れる。
# 元号は1文字省略形もある。長い方を先に並べて最長一致させる
_PUB = re.compile(
    r"(特[開表公許願])\s*(明治|大正|昭和|平成|令和|明|大|昭|平|令)?\s*(\d+)\s*[-−ー―]\s*(\d+)")

BATCH = 20_000


def to_ascii(s: str) -> str:
    """全角英数字・記号を半角に。番号の突き合わせに必要。"""
    return unicodedata.normalize("NFKC", s)


def normalize_pub_number(raw: str | None) -> str | None:
    """`特表昭６３−５０２１０６` → `1988502106`。

    和暦のまま持つと他テーブル（西暦10桁）と突き合わない。
    """
    if not raw:
        return None
    m = _PUB.search(to_ascii(raw))
    if not m:
        return None
    _kind, era, year, serial = m.groups()
    y = int(year)
    if era:
        y += _ERA[era]
    elif y < 100:            # 元号省略＝平成以降の2桁表記とみなす
        y += 1988
    return f"{y:04d}{int(serial):06d}"


def wareki_to_date(raw: str | None):
    """`昭和６３年（１９８８）８月１８日` → date。括弧内の西暦があればそれを使う。"""
    from datetime import date

    if not raw:
        return None
    s = to_ascii(raw)
    m = re.search(r"\((\d{4})\)\s*(\d+)月\s*(\d+)日", s)
    if m:
        y, mo, d = (int(x) for x in m.groups())
    else:
        e = _ERA_NUM.search(s)
        md = re.search(r"(\d+)月\s*(\d+)日", s)
        if not e or not md:
            return None
        y = _ERA[e.group(1)] + int(e.group(2))
        mo, d = int(md.group(1)), int(md.group(2))
    try:
        return date(y, mo, d)
    except ValueError:
        return None


def parse_document(text: str) -> dict:
    """1つの `.TXT` から公報番号・請求項・明細書を取る。

    見出しの位置で切る。次の見出しまでが本文。
    """
    heads = [(m.start(), m.group(1)) for m in _HEAD.finditer(text)]
    fields: dict[str, str] = {}
    for i, (pos, name) in enumerate(heads):
        end = heads[i + 1][0] if i + 1 < len(heads) else len(text)
        body = text[pos:end]
        body = body[body.index("】") + 1:].strip()
        # 次の見出しの直前に `(51)` のような欄番号が付く。本文に混ぜない
        body = re.sub(r"\s*\(\d{2}\)\s*$", "", body)
        if name not in fields and body:
            fields[name] = body

    pub_raw = (fields.get("公表番号") or fields.get("公開番号")
               or fields.get("特許番号") or fields.get("公告番号"))
    return {
        "publication_number": normalize_pub_number(pub_raw),
        "application_number": normalize_pub_number(fields.get("出願番号")),
        "published_at": wareki_to_date(fields.get("公表日") or fields.get("公開日")),
        "claims": fields.get("特許請求の範囲"),
        "description": fields.get("発明の詳細な説明"),
        "invention_title": fields.get("発明の名称"),
    }


def number_from_path(name: str) -> str | None:
    """ファイルパスから公報番号を作る。

    ★書誌ヘッダを持たない文書が **39%** ある（実測: 933件中360件）。
      本文だけの文書で、`【公報種別】` すら無い。捨てると本文の4割が欠ける。
      幸い**パスの数字が公報番号そのもの**で、ヘッダから読めた611件のうち
      549件（90%）でパス番号と一致した（`83501389` → `1983501389`）。

    先頭2桁は年。実測の分布は 53〜95 に収まり、2000年代は現れない
    （この4年分は公表特許公報が中心で、古い国際出願の国内公表が多いため）。
      53〜99 → 19xx / 00〜52 → 20xx
    """
    stem = name.rsplit("/", 1)[-1].rsplit(".", 1)[0]
    if not (stem.isdigit() and len(stem) == 8):
        return None
    y2 = int(stem[:2])
    century = 1900 if y2 >= 53 else 2000
    return f"{century + y2}{stem[2:]}"


def iter_documents(zip_path: Path) -> Iterator[dict]:
    """zip 1本から本文レコードを順に返す。"""
    with zipfile.ZipFile(zip_path) as zf:
        for info in zf.infolist():
            if info.is_dir() or not info.filename.upper().endswith(".TXT"):
                continue
            if info.file_size == 0:
                continue
            raw = zf.read(info.filename)
            doc = parse_document(raw.decode("euc-jp", "replace"))
            if not doc.get("publication_number"):
                # ヘッダが無い文書はパスから番号を作る（捨てると本文の4割が欠ける）
                doc["publication_number"] = number_from_path(info.filename)
                doc["source_hint"] = "path"
            yield doc


def build(settings: Settings, limit: int = 0) -> int:
    """本文を staging へ流す。統合は build_master の統合フェーズに任せる。"""
    root = settings.ssd_work / "raw" / "fulltext_src"
    if not root.exists():
        raise FileNotFoundError(f"本文が見つかりません: {root}")

    zips = sorted(root.rglob("*.zip"))
    if limit:
        zips = zips[:limit]
    print(f"[fulltext] zip {len(zips):,} 本", flush=True)

    tbl = sch.get("fulltext")
    want = {c.name: c.dtype for c in tbl.columns}
    out_dir = staging_dir(settings) / "fulltext"
    buf: list[dict] = []
    n = skipped = part = 0
    t0 = time.time()

    def flush() -> None:
        nonlocal buf, part
        if not buf:
            return
        part += 1
        df = pl.DataFrame(buf, infer_schema_length=None)
        df = df.with_columns(
            pl.col("application_number")
              .map_elements(_year_of, return_dtype=pl.Int32).alias("application_year"),
            pl.lit("1").alias("law_cd"),
            pl.lit("fulltext").alias("source"),
            pl.lit("2020-04-28").alias("ingested_at"),
            pl.lit("std").alias(COL_IMAGE),
        )
        for col, dtype in want.items():
            if col not in df.columns:
                df = df.with_columns(pl.lit(None, dtype=dtype).alias(col))
            else:
                df = df.with_columns(pl.col(col).cast(dtype, strict=False))
        d = out_dir / "year=all"
        d.mkdir(parents=True, exist_ok=True)
        df.select([*want, COL_IMAGE]).write_parquet(
            d / f"ft__{part:05d}.parquet", compression="zstd")
        buf = []

    for i, z in enumerate(zips, 1):
        for doc in iter_documents(z):
            if not doc.get("publication_number"):
                skipped += 1      # 番号が読めないものは突き合わせできない
                continue
            buf.append(doc)
            n += 1
            if len(buf) >= BATCH:
                flush()
        if i % 100 == 0 or i == len(zips):
            print(f"  {i}/{len(zips)}  {n:,}件  {time.time() - t0:,.0f}s", flush=True)
    flush()
    print(f"[fulltext] {n:,} 件（番号が読めず除外 {skipped:,} 件）", flush=True)
    return n


def _year_of(app: str | None) -> int | None:
    from .build_master import _year_from_app_number
    return _year_from_app_number(app)
