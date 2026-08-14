"""標準データ（tar.gz）→ 正規化Parquet。`build_master` の TSV 版。

## 役割分担
- 整理標準化(ISO) … 2001-04〜2019-09。`build_master.py`
- 標準データ(TSV) … 〜2026-02 の全件スナップショット。**こちら**
両方を同じマスターテーブルへ入れ、`ingested_at` で新しい方を勝たせる。
標準データは2026-02基準なので、重なる期間では基本的にこちらが勝つ。

## まず申請人登録マスタから
`applicant_master` は**四法共通の1本の台帳**（1,544,185件）で、会社名検索の根幹。
出願年に紐づかないので統合が要らず、43MBと小さいわりに効果が大きい。
ここが入ると「会社名を入れて候補を出す」がマスター側で成立する。

## 大きいファイルの扱い
`01/upd_pmab_gr_appl_case_biblog.tsv` は3.7億行・展開30GB。
全部をメモリに載せないよう、**バッチで読んで断片へ流す**（build_master と同じ二段構え）。
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Iterable, Iterator

import polars as pl

from . import schema as sch
from . import tar_reader as tr
from .build_master import (
    COL_IMAGE,
    Buffer,
    load_manifest,
    merge_table_year,
    save_manifest,
    staged_years,
    staging_dir,
    _now,
    _staged_tables,
)
from .config import Settings

# 標準データの基準日。整理標準化(〜2019-09)との重なりでこちらを勝たせる鍵になる
SNAPSHOT_DATE = "2026-02-28"

# 申請人登録マスタ（四法共通・1申請人=1行）
APPLICANT_MASTER = ("03.tar.gz", "03/upd_appl_reg_info.tsv")

# TSVの列名 → schema の列名。
# ★列名は現物（`data/inventory/standard_data_map.csv`）から取っている。推測ではない
APPLICANT_MASTER_COLUMNS = {
    "appl_cd": "applicant_id",
    "appl_name": "applicant_name",
    "appl_cana_name": "applicant_kana",
    "appl_addr": "applicant_addr",
    "appl_postcode": "applicant_postcode",
    "wes_join_name": "applicant_name_en",
    "integ_appl_cd": "integrated_applicant_id",
}

BATCH = 200_000


def find_archive(settings: Settings, name: str) -> Path | None:
    root = settings.ssd_work / "raw" / "standard_data"
    for p in tr.list_archives(root):
        if p.name == name:
            return p
    return None


def _blank_to_none(v: str | None) -> str | None:
    """TSVの空欄は空文字で来る。null と区別しないと「空文字の会社名」が生まれる。"""
    if v is None:
        return None
    s = v.strip()
    return s or None


def build_applicant_master(settings: Settings) -> int:
    """申請人登録マスタを取り込む。

    出願年に紐づかない台帳なので**パーティションを切らず1枚**で書く
    （`schema.APPLICANT_MASTER.partition_by` が空なのはそのため）。
    """
    arc_name, member = APPLICANT_MASTER
    arc = find_archive(settings, arc_name)
    if arc is None:
        raise FileNotFoundError(
            f"{arc_name} が見つかりません: {settings.ssd_work / 'raw' / 'standard_data'}"
        )

    tbl = sch.get("applicant_master")
    want = {c.name: c.dtype for c in tbl.columns}
    out_dir = sch.table_dir(settings.ssd_work, "applicant_master")
    out_dir.mkdir(parents=True, exist_ok=True)

    parts: list[pl.DataFrame] = []
    n = 0
    t0 = time.time()
    with tr.open_member(arc, member) as fh:
        for batch in tr.iter_batches(fh, size=BATCH):
            rows = []
            for r in batch:
                row = {dst: _blank_to_none(r.get(src))
                       for src, dst in APPLICANT_MASTER_COLUMNS.items()}
                if not row.get("applicant_id"):
                    continue          # 識別番号が無い行は台帳として使えない
                row["corporate_number"] = None      # 法人番号は houjin-match で後から埋める
                row["source"] = "std:03"
                row["ingested_at"] = SNAPSHOT_DATE
                rows.append(row)
            if not rows:
                continue
            df = pl.DataFrame(rows, infer_schema_length=None)
            for col, dtype in want.items():
                if col not in df.columns:
                    df = df.with_columns(pl.lit(None, dtype=dtype).alias(col))
                else:
                    df = df.with_columns(pl.col(col).cast(dtype, strict=False))
            parts.append(df.select(list(want)))
            n += df.height
            print(f"  {n:,} 件  {time.time() - t0:,.0f}s", flush=True)

    if not parts:
        return 0
    merged = pl.concat(parts, how="vertical_relaxed").unique(
        subset=["applicant_id"], keep="last")
    tmp = out_dir / "data.parquet.tmp"
    merged.write_parquet(tmp, compression="zstd")
    tmp.replace(out_dir / "data.parquet")
    return merged.height


def build(settings: Settings, what: Iterable[str] = ("applicant_master",)) -> dict:
    """標準データの取り込み。いまは申請人登録マスタのみ対応。

    他のテーブル（案件・出願人・引用・経過情報）は
    `data/inventory/standard_data_mapping_report.md` の列対応を確定してから足す。
    """
    manifest = load_manifest(settings)
    manifest.setdefault("standard", {})
    result: dict[str, int] = {}

    for target in what:
        if target != "applicant_master":
            raise NotImplementedError(
                f"未対応: {target}。列対応が確定したものから足すこと"
            )
        print(f"[standard] {target} を取り込み中", flush=True)
        t0 = time.time()
        n = build_applicant_master(settings)
        result[target] = n
        manifest["standard"][target] = {
            "rows": n, "at": _now(), "seconds": round(time.time() - t0, 1),
            "snapshot": SNAPSHOT_DATE,
        }
        save_manifest(settings, manifest)
        print(f"[standard] {target}: {n:,} 件 / {time.time() - t0:,.0f}s", flush=True)
    return result
