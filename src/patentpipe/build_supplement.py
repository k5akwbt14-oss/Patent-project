"""補完データ → 正規化Parquet。

## 中身（実測）
`raw/supplement/` に3種、zip 165本 / 0.07GB。小さいわりに穴を埋める。

| 種別 | 形式 | 中身 |
|---|---|---|
| 国内移行日本語PCT出願・FI情報 | CSV(cp932) | `app_num, ipc, id_sign, separate_vol_class_sign, facet` |
| 国内移行日本語PCT出願・Fターム情報 | CSV(cp932) | `app_num, f_term, theme` |
| 拒絶理由条文コード | **xlsx** | 拒絶理由コードの対応表 |

## なぜ要るか
国内移行したPCT出願は、整理標準化データ側で分類が薄い。
ここが埋まらないと、**外国企業の日本出願だけIPC/Fタームが欠ける**という
偏った欠損になり、企業比較が成立しない。

拒絶理由条文コードは、経過情報の `reason-for-rejection-code` を
人が読める形にするための対応表。マスター本体ではなく参照表として置く。
"""
from __future__ import annotations

import csv
import io
import time
import zipfile
from pathlib import Path
from typing import Iterable, Iterator

import polars as pl

from . import schema as sch
from .build_master import COL_IMAGE, _year_from_app_number, staging_dir
from .config import Settings

SNAPSHOT = "2026-02-28"

SOURCES = {
    "fi": {
        "dir": "【国内移行日本語PCT出願・FI情報】",
        "scheme": "fi",
        "code_col": "ipc",          # 列名は ipc だが中身はFI（実測。名前で判断しない）
    },
    "fterm": {
        "dir": "【国内移行日本語PCT出願・Fターム情報】",
        "scheme": "fterm",
        "code_col": "f_term",
    },
}

BATCH = 200_000


def _rows_from_zip(z: Path, code_col: str) -> Iterator[dict]:
    """zip内のCSVを1行ずつ返す。**cp932**。"""
    with zipfile.ZipFile(z) as zf:
        for info in zf.infolist():
            if info.is_dir() or not info.filename.lower().endswith(".csv"):
                continue
            text = zf.read(info.filename).decode("cp932", "replace")
            # 引用符で囲む形式ではないので QUOTE_NONE（標準データと同じ理由）
            reader = csv.DictReader(io.StringIO(text), quoting=csv.QUOTE_NONE)
            for r in reader:
                app = (r.get("app_num") or "").strip()
                code = (r.get(code_col) or "").strip()
                if app and code:
                    yield {"application_number": app, "code": code.replace(" ", "")}


def build(settings: Settings, what: Iterable[str] = ("fi", "fterm")) -> dict:
    """補完データを staging へ流す（統合は build_master に任せる）。"""
    root = settings.ssd_work / "raw" / "supplement"
    if not root.exists():
        raise FileNotFoundError(f"補完データが見つかりません: {root}")

    tbl = sch.get("classifications")
    want = {c.name: c.dtype for c in tbl.columns}
    out_dir = staging_dir(settings) / "classifications"
    result: dict[str, int] = {}

    for target in what:
        spec = SOURCES[target]
        zips = sorted((root / spec["dir"]).glob("*.zip"))
        if not zips:
            print(f"[supplement] {target}: zip が無い", flush=True)
            continue
        print(f"[supplement] {target}: zip {len(zips)} 本", flush=True)
        buf: list[dict] = []
        n = part = 0
        t0 = time.time()

        def flush() -> None:
            nonlocal buf, part
            if not buf:
                return
            part += 1
            df = pl.DataFrame(buf, infer_schema_length=None)
            for col, dtype in want.items():
                if col not in df.columns:
                    df = df.with_columns(pl.lit(None, dtype=dtype).alias(col))
                else:
                    df = df.with_columns(pl.col(col).cast(dtype, strict=False))
            df = df.with_columns(pl.lit("std").alias(COL_IMAGE)).select([*want, COL_IMAGE])
            for (year,), sub in df.group_by(["application_year"]):
                y = "unknown" if year is None else str(year)
                d = out_dir / f"year={y}"
                d.mkdir(parents=True, exist_ok=True)
                sub.write_parquet(d / f"suppl_{target}__{part:05d}.parquet",
                                  compression="zstd")
            buf = []

        for z in zips:
            for r in _rows_from_zip(z, spec["code_col"]):
                buf.append({
                    **r,
                    "application_year": _year_from_app_number(r["application_number"]),
                    "law_cd": "1",
                    "scheme": spec["scheme"],
                    "kind": "pct_national_phase",
                    "is_primary": False,
                    "version": None,
                    "profile": "csv",
                    "source": "supplement",
                    "ingested_at": SNAPSHOT,
                })
                n += 1
                if len(buf) >= BATCH:
                    flush()
        flush()
        print(f"[supplement] {target}: {n:,} 件 / {time.time() - t0:,.0f}s", flush=True)
        result[target] = n
    return result
