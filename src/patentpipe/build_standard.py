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

import shutil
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


# --- 案件の背骨（1出願=1行）------------------------------------------------
# 特許は pm*、実用新案は um*。同じ列名なので同じ処理で通る
CASE_FILES = {
    "1": ("01/upd_pmac_g_app_case.tsv", "01/upd_pmab_g_appl_case_biblog.tsv"),
    "2": ("01/upd_umac_g_app_case.tsv", "01/upd_umab_g_appl_case_biblog.tsv"),
}

# 案件テーブル(ac)から取る列
AC_COLUMNS = {
    "acai_app_dt": "application_date",
    "acup_pub_num": "publication_number",
    "acup_pub_dt": "publication_date",
    "acrg_reg_num": "registration_number",
    "acrg_reg_dt": "registration_date",
    "acld_final_dspst_typ": "final_disposition",
    "acld_final_dspst_dt": "final_disposition_date",
    "acai_app_typ_1": "kind_of_application",
}
# 書誌テーブル(ab)から取る列
AB_COLUMNS = {
    "abin_invent_title": "invention_title",
    "abcn_app_claim_cnt": "claim_count",
    "abcn_reg_claim_cnt": "claim_count_registered",
    "abpa_parent_app_num": "parent_application_number",
}

DATE_COLUMNS = ("application_date", "publication_date", "registration_date",
                "final_disposition_date")
INT_COLUMNS = ("claim_count", "claim_count_registered")


def _std_date(v: str | None):
    """標準データの日付は YYYYMMDD。0埋めの不正値が混ざるので黙って None にする。"""
    from .parsers.seiri_iso import parse_yyyymmdd
    return parse_yyyymmdd(_blank_to_none(v))


def build_applications(settings: Settings, laws: Iterable[str] = ("1", "2")) -> int:
    """案件の背骨を staging へ流す。

    ★**統合はしない。** 走行中の整理標準化バッチが最後に1回だけ統合するので、
      そこに拾わせる。ここで統合すると本体パーティションの書き込みが競合する。
    """
    arc = find_archive(settings, "01.tar.gz")
    if arc is None:
        raise FileNotFoundError("01.tar.gz が見つかりません")

    tmp = settings.ssd_work / "staging" / "_std_tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    total = 0

    for law in laws:
        ac_member, ab_member = CASE_FILES[law]
        print(f"  [law={law}] 案件・書誌を読み込み", flush=True)
        # ★gzはシークできないので、2ファイルを**1回の通し**で拾う
        wanted = {ac_member: (AC_COLUMNS, "ac_delete_flg", tmp / f"ac_{law}"),
                  ab_member: (AB_COLUMNS, "ab_delete_flg", tmp / f"ab_{law}")}
        for mem, fh in tr.iter_selected(arc, list(wanted)):
            cols, flag, dest = wanted[mem.name]
            # ★1,600万行を concat して一度に書かない。
            #   整理標準化の通し実行が同時に走っているので、ここで数GB取ると
            #   両方まとめて落ちる。バッチごとに部分Parquetへ吐き、後で lazy に読む
            dest.mkdir(parents=True, exist_ok=True)
            n = dropped = part_no = 0
            for batch in tr.iter_batches(fh, size=BATCH):
                rows = []
                for r in batch:
                    if (r.get(flag) or "").strip() not in ("", "0"):
                        dropped += 1
                        continue
                    app = _blank_to_none(r.get("app_num"))
                    lw = _blank_to_none(r.get("law_cd"))
                    if not app or not lw:
                        continue
                    row = {"application_number": app, "law_cd": lw}
                    for src, dst in cols.items():
                        row[dst] = _blank_to_none(r.get(src))
                    rows.append(row)
                if rows:
                    part_no += 1
                    pl.DataFrame(rows, infer_schema_length=None).write_parquet(
                        dest / f"{part_no:05d}.parquet", compression="zstd")
                    n += len(rows)
            print(f"    {mem.stem:<42} {n:>11,} 行（削除済み {dropped:,} 除外）",
                  flush=True)

        ac_d, ab_d = tmp / f"ac_{law}", tmp / f"ab_{law}"
        if not any(ac_d.glob("*.parquet")):
            continue
        lf = pl.scan_parquet(ac_d / "*.parquet")
        if any(ab_d.glob("*.parquet")):
            lf = lf.join(pl.scan_parquet(ab_d / "*.parquet"),
                         on=["application_number", "law_cd"], how="left")
        total += _write_applications(settings, lf)
        for d in (ac_d, ab_d):
            shutil.rmtree(d, ignore_errors=True)

    shutil.rmtree(tmp, ignore_errors=True)
    return total


def _write_applications(settings: Settings, lf: pl.LazyFrame) -> int:
    """整形して staging の断片として書き出す（出願年でパーティション）。"""
    from .build_master import COL_IMAGE, _year_from_app_number

    tbl = sch.get("applications")
    want = {c.name: c.dtype for c in tbl.columns}

    df = lf.collect()
    if df.is_empty():
        return 0

    df = df.with_columns([
        pl.col(c).map_elements(_std_date, return_dtype=pl.Date).alias(c)
        for c in DATE_COLUMNS if c in df.columns
    ]).with_columns([
        pl.col(c).cast(pl.Int32, strict=False).alias(c)
        for c in INT_COLUMNS if c in df.columns
    ]).with_columns(
        pl.col("application_number")
          .map_elements(_year_from_app_number, return_dtype=pl.Int32)
          .alias("application_year"),
        pl.col("parent_application_number").is_not_null().alias("is_divisional")
        if "parent_application_number" in df.columns
        else pl.lit(None, dtype=pl.Boolean).alias("is_divisional"),
        pl.lit("std:01").alias("source"),
        pl.lit(SNAPSHOT_DATE).alias("ingested_at"),
        pl.lit("tsv").alias("profile"),
        pl.lit("std").alias(COL_IMAGE),
    )
    for col, dtype in want.items():
        if col not in df.columns:
            df = df.with_columns(pl.lit(None, dtype=dtype).alias(col))
        else:
            df = df.with_columns(pl.col(col).cast(dtype, strict=False))
    df = df.select([*want, COL_IMAGE])

    n = 0
    for (year,), part in df.group_by(["application_year"]):
        y = "unknown" if year is None else str(year)
        d = staging_dir(settings) / "applications" / f"year={y}"
        d.mkdir(parents=True, exist_ok=True)
        part.write_parquet(d / f"std__{y}.parquet", compression="zstd")
        n += part.height
    return n


def build(settings: Settings, what: Iterable[str] = ("applicant_master",)) -> dict:
    """標準データの取り込み。いまは申請人登録マスタのみ対応。

    他のテーブル（案件・出願人・引用・経過情報）は
    `data/inventory/standard_data_mapping_report.md` の列対応を確定してから足す。
    """
    manifest = load_manifest(settings)
    manifest.setdefault("standard", {})
    result: dict[str, int] = {}

    handlers = {
        "applicant_master": build_applicant_master,
        "applications": build_applications,
    }
    for target in what:
        fn = handlers.get(target)
        if fn is None:
            raise NotImplementedError(
                f"未対応: {target}。列対応が確定したものから足すこと"
                f"（対応済み: {', '.join(handlers)}）"
            )
        print(f"[standard] {target} を取り込み中", flush=True)
        t0 = time.time()
        n = fn(settings)
        result[target] = n
        manifest["standard"][target] = {
            "rows": n, "at": _now(), "seconds": round(time.time() - t0, 1),
            "snapshot": SNAPSHOT_DATE,
        }
        save_manifest(settings, manifest)
        print(f"[standard] {target}: {n:,} 件 / {time.time() - t0:,.0f}s", flush=True)
    return result
