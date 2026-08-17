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

## `upd_pmab_gr_appl_case_biblog.tsv` は逐次グループ化では書けない
同一出願の行は**連続しない**（実測: 出願の8.71%が分断、最大2,260,636行の間隔）。
「app_num が変わったら確定して吐く」は分断された出願を取りこぼす。
そこで `docs/STANDARD_DATA_DESIGN.md` の二段構えを実装している:

    第1段 `_route_articles`  解凍1回。行を article_id で振り分けて記事別Parquetへ
    第2段 `_stage_*`         SSD上の Parquet を polars で結合し staging 断片へ

第2段の入力は圧縮済みのcolumnarなので、分断された行も結合で自然に合流する。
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


# ★削除フラグの値は **"N"（削除されていない）**。実測で確認した。
#   `0/1` だと決めつけて「"0" 以外は削除」と書いたところ、
#   16,003,844行すべてが除外され、案件テーブルが空になった。
#   フラグの意味は**現物の値を数えてから**決めること。
_DELETED_VALUES = {"Y", "D", "1", "T"}


def _is_deleted(v: str | None) -> bool:
    return (v or "").strip().upper() in _DELETED_VALUES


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
                    if _is_deleted(r.get(flag)):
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
        # ★ファイル名に**法コードを必ず入れる**。
        #   入れていなかったため、実用新案(law=2)の書き出しが直前に書いた
        #   特許(law=1)の断片を同じ名前で上書きし、**特許1,600万件が消えた**。
        #   消えなかったのは2026年だけで、その年は実用新案の出願が無かったから。
        #   断片の名前は「どの入力から来たか」を一意に表すこと
        law = part.get_column("law_cd").drop_nulls().head(1).to_list()
        law = law[0] if law else "x"
        part.write_parquet(d / f"std__law{law}__{y}.parquet", compression="zstd")
        n += part.height
    return n


# ---------------------------------------------------------------------------
# 出願人発書誌・繰返（377,038,283行 / 展開30.5GB）— 二段構えの取り込み
# ---------------------------------------------------------------------------
# 実測の根拠は `data/inventory/pmab_gr_structure_report.md`、設計は
# `docs/STANDARD_DATA_DESIGN.md`。ここで実装しているのは:
#
#   第1段 `_route_articles`  解凍1回。article_id で振り分けて記事別Parquetへ。
#                            バッチごとに書いて捨てるので、記事を丸ごと抱えない
#   第2段 `_stage_people` ほか  SSD上のParquetを結合し、staging断片（年パーティション）へ
#
# ★ピークメモリの見積り（ノブは PART_ROWS / CHUNK_PARTS。実機15.4GB・想定上限4GB）
#   第1段: 記事バッファ 6本 × PART_ROWS(25万) × 最大7列のPython文字列
#          ≒ 25万×7×60B ≒ 100MB/記事 → 最悪同時に全記事が満杯で約0.6GB。
#          書き出し時のDataFrame（1記事ぶんの複製）を足して**ピーク約0.8GB**。
#          読みは `iter_rows`（1行ずつ）。`iter_batches` を使うと55列のdictを
#          20万個抱えることになり、それだけで1GBを超えるのでここでは使わない
#   第2段: aa を CHUNK_PARTS(8) × PART_ROWS = 200万行ずつ処理する。
#          Arrowで7列 ≒ 0.3GB、結合の中間と出力で ×3 ≒ 1GB。
#          常駐するのは ae の氏名表（住所は載せない。約700万行 ≒ 0.4GB）と
#          applicant_master の (id, 名称) 2列（154万行 ≒ 0.15GB）だけ。
#          **ピーク約2GB**。ae と 03 を毎チャンク結合し直すのは、
#          分断された出願でも取りこぼさないため（片側を全部持つのが前提）

BIBLOG = ("01.tar.gz", "01/upd_pmab_gr_appl_case_biblog.tsv")

# ★実列が無い記事。キー4列＋共通カウンタ2列以外すべて空（実測）。
#   振り分けの時点で捨てる。これで読む行の13.5%が消える
SKIP_ARTICLES = frozenset({"at", "ga"})

# 全記事に共通で残すキー。`repeat_num` は記事内の連番＝そのまま seq に使える
KEY_COLUMNS = ("law_cd", "app_num", "repeat_num")

# 記事別に残す列。ここに無い記事（ct/an/ip/nl/dp/li/ti）は今回の対象外なので読み捨てる。
# ★`ip`（国内優先権）は priorities に入れられる素材だが、今回の指示範囲外。
#   足すときはここに1行足して `_stage_priorities` を分岐させるだけで済む
ARTICLE_COLUMNS: dict[str, tuple[str, ...]] = {
    "aa": ("abaa_appl_atty_class", "abaa_appl_atty_id",
           "abaa_rep_appl_id", "abaa_crrspnd_num"),
    "ae": ("abae_crrspnd_num", "abae_appl_atty_name", "abae_appl_atty_addr"),
    "ii": ("abii_inventor_name", "abii_inventor_addr"),
    "pp": ("abpp_pri_cntry_cd", "abpp_pri_app_num", "abpp_pri_claim_dt"),
    "ds": ("abds_design_state_cd",),
    "na": ("abna_newapp_app_num", "abna_newapp_app_typ", "abna_newapp_law_cd"),
}

# 住所欄には「（省略）」というリテラルが入る（実測。特に古い出願）。
# そのまま入れると「（省略）に住む発明者」が大量に出来るので null にする
OMITTED_LITERAL = "（省略）"
ADDRESS_COLUMNS = frozenset({"abii_inventor_addr", "abae_appl_atty_addr"})

# 識別番号の「不明」を表す特記値（コード表01520）。null と同じ扱いにする
UNKNOWN_APPLICANT_ID = "FFFFFFFFF"

# 対応番号 '0000' は「対応する ae 行なし」。結合キーにすると別人と当たるので null 化
NO_CRRSPND = "0000"

# 記事別Parquetの1ファイルあたり行数（第1段のメモリのノブ）
PART_ROWS = 250_000
# 第2段で一度に結合する記事Parquetの本数（第2段のメモリのノブ）
CHUNK_PARTS = 8
# 進捗表示の間隔（行）
PROGRESS_EVERY = 5_000_000

# 出所とテーブル。staging の断片名は `std_gr__<year>__<連番>.parquet`
SOURCE = "std:01"
STAGE_PREFIX = "std_gr__"
BIBLOG_TABLES = ("applicants", "agents", "inventors", "priorities")


def std_root(settings: Settings) -> Path:
    """記事別Parquetの置き場（第1段の出力＝第2段の入力）。"""
    return staging_dir(settings) / "_std"


class _ArticleRouter:
    """行を article_id で振り分け、記事別Parquetへ書き出す。

    **列指向で貯める**（`{列: [値, ...]}`）。行dictのリストで持つと
    dict1個あたり数百バイトの管理領域が乗り、25万行×6記事で軽くGB級になる。
    """

    def __init__(self, root: Path) -> None:
        self.root = root
        self.columns = {a: (*KEY_COLUMNS, *extra) for a, extra in ARTICLE_COLUMNS.items()}
        self.buf: dict[str, dict[str, list]] = {
            a: {c: [] for c in cols} for a, cols in self.columns.items()
        }
        self.written: dict[str, int] = {a: 0 for a in self.columns}
        self.parts: dict[str, int] = {a: 0 for a in self.columns}

    def add(self, article: str, row: dict[str, str], app: str, law: str) -> None:
        buf = self.buf[article]
        buf["law_cd"].append(law)
        buf["app_num"].append(app)
        buf["repeat_num"].append(_blank_to_none(row.get("repeat_num")))
        for col in ARTICLE_COLUMNS[article]:
            v = _blank_to_none(row.get(col))
            if v is not None and col in ADDRESS_COLUMNS and v == OMITTED_LITERAL:
                v = None
            buf[col].append(v)
        if len(buf["app_num"]) >= PART_ROWS:
            self.flush(article)

    def flush(self, article: str) -> None:
        buf = self.buf[article]
        n = len(buf["app_num"])
        if not n:
            return
        # ★全列を Utf8 で固定する。推論に任せると「全部 null の列」が Null 型になり、
        #   第2段で scan_parquet したときに断片ごとの型が食い違って結合が落ちる
        df = pl.DataFrame(buf, schema={c: pl.Utf8 for c in self.columns[article]})
        d = self.root / article
        d.mkdir(parents=True, exist_ok=True)
        self.parts[article] += 1
        df.write_parquet(d / f"{self.parts[article]:05d}.parquet", compression="zstd")
        self.written[article] += n
        self.buf[article] = {c: [] for c in self.columns[article]}

    def close(self) -> dict[str, int]:
        for article in list(self.buf):
            self.flush(article)
        return {a: n for a, n in self.written.items() if n}


def _route_articles(settings: Settings, arc: Path, member: str) -> dict[str, int]:
    """第1段。解凍1回で全行を舐め、記事別Parquetへ振り分ける。

    ここでは**名前解決も出願単位のグループ化もしない**。
    同一出願の行が連続しない以上、この段でまとめようとすると必ず取りこぼす。
    """
    root = std_root(settings)
    # 前回の中途半端な振り分けを残さない（残すと第2段が古い断片ごと結合してしまう）
    shutil.rmtree(root, ignore_errors=True)
    router = _ArticleRouter(root)

    seen = skipped = dropped = 0
    t0 = time.time()
    with tr.open_member(arc, member) as fh:
        for row in tr.iter_rows(fh):
            seen += 1
            # ★進捗は「読んだ行」で出す。採用行の側で数えると、
            #   捨てる記事が続く区間で進捗が止まって見える
            if seen % PROGRESS_EVERY == 0:
                el = time.time() - t0
                print(f"    {seen:,} 行  {el / 60:,.1f}分  "
                      f"{seen / max(el, 1e-9) / 1000:,.0f}k行/s", flush=True)
            article = (row.get("article_id") or "").strip()
            if article in SKIP_ARTICLES:
                skipped += 1
                continue
            if article not in ARTICLE_COLUMNS:
                continue
            app = _blank_to_none(row.get("app_num"))
            # ★law_cd を既定値で埋めない。実用新案を "1" として入れると
            #   主キーが当たって本物の特許を上書きする（build_master と同じ轍）
            law = _blank_to_none(row.get("law_cd"))
            if not app or not law:
                dropped += 1
                continue
            router.add(article, row, app, law)

    written = router.close()
    print(f"    読了 {seen:,} 行 / 採用 {sum(written.values()):,} 行 "
          f"（at・ga {skipped:,} 除外 / キー欠け {dropped:,} 除外）"
          f"  {(time.time() - t0) / 60:,.1f}分", flush=True)
    for a, n in sorted(written.items()):
        print(f"      {a}: {n:,} 行 / {router.parts[a]} ファイル", flush=True)
    return written


# --- 第2段: SSD上のParquetを結合して staging へ -----------------------------

def _article_files(root: Path, article: str) -> list[Path]:
    d = root / article
    return sorted(d.glob("*.parquet")) if d.is_dir() else []


def _chunks(files: list[Path], size: int) -> Iterator[list[Path]]:
    for i in range(0, len(files), size):
        yield files[i:i + size]


def _year_expr(col: str = "application_number") -> pl.Expr:
    """出願番号(YYYY+6桁)から出願年。`build_master._year_from_app_number` のベクトル版。

    3.7億行を `map_elements` で回すとPython呼び出しだけで数分かかるので式で書く。
    **意味は本家と一致させること**（`test_build_standard` が両者を突き合わせている）。
    """
    from .build_master import YEAR_MAX, YEAR_MIN

    s = pl.col(col).str.strip_chars()
    y = (pl.when(s.str.contains(r"^\d{10}$"))
           .then(s.str.slice(0, 4).cast(pl.Int32, strict=False))
           .otherwise(None))
    return (pl.when((y >= YEAR_MIN) & (y <= YEAR_MAX))
              .then(y).otherwise(None)
              .cast(pl.Int32).alias("application_year"))


def _std_columns() -> list[pl.Expr]:
    """全テーブル共通で刻む出所。`ingested_at` は統合の勝ち負けを決める鍵。"""
    return [
        pl.lit("tsv").alias("profile"),
        pl.lit(SOURCE).alias("source"),
        pl.lit(SNAPSHOT_DATE).alias("ingested_at"),
        pl.lit("std").alias(COL_IMAGE),
    ]


def _conform(df: pl.DataFrame, table: str) -> pl.DataFrame:
    """スキーマ定義の列名・順序・型に合わせる（内部列 `_image` は残す）。"""
    want = {c.name: c.dtype for c in sch.get(table).columns}
    for col, dtype in want.items():
        if col not in df.columns:
            df = df.with_columns(pl.lit(None, dtype=dtype).alias(col))
        else:
            df = df.with_columns(pl.col(col).cast(dtype, strict=False))
    return df.select([*want, COL_IMAGE])


def _stage(settings: Settings, table: str, df: pl.DataFrame, seq: int) -> int:
    """staging の断片として書く。`merge_table_year` が読む形と同じ。

    1チャンクぶんずつ書くので、同じ年に複数ファイルが並ぶ（統合側は `*.parquet` を
    まとめて読むので問題ない）。名前に連番を入れるのは上書きで消し合わないため。
    """
    if df.is_empty():
        return 0
    df = _conform(df, table)
    n = 0
    for (year,), part in df.group_by(["application_year"]):
        y = "unknown" if year is None else str(year)
        d = staging_dir(settings) / table / f"year={y}"
        d.mkdir(parents=True, exist_ok=True)
        part.write_parquet(d / f"{STAGE_PREFIX}{y}__{seq:04d}.parquet",
                           compression="zstd")
        n += part.height
    return n


def _clear_stale_fragments(settings: Settings) -> None:
    """前回の断片を消す。チャンクの切れ目が変わると連番が食い違い、
    古い断片が生き残って**同じ行が二重に統合される**。"""
    for table in BIBLOG_TABLES:
        d = staging_dir(settings) / table
        if d.exists():
            for f in d.rglob(f"{STAGE_PREFIX}*.parquet"):
                f.unlink(missing_ok=True)


def _applicant_names(settings: Settings) -> pl.DataFrame:
    """申請人登録マスタ(03)の (識別番号, 名称)。**名前の主経路**（aa行の93-97%）。"""
    p = sch.table_dir(settings.ssd_work, "applicant_master") / "data.parquet"
    if not p.exists():
        raise FileNotFoundError(
            f"applicant_master が無い: {p}。"
            "出願人名の9割以上はこの台帳からしか引けないので、"
            "先に `build_applicant_master`（03.tar.gz）を通すこと"
        )
    return (pl.read_parquet(p, columns=["applicant_id", "applicant_name"])
              .drop_nulls("applicant_id")
              .unique(subset=["applicant_id"], keep="last"))


def _ae_names(root: Path) -> pl.DataFrame:
    """`ae` 記事の氏名を (law_cd, app_num, crrspnd_num) で引ける形にする。

    ★突合キーに出願番号を必ず含める。`crrspnd_num` は**出願内の連番**なので、
      '0001' は全出願に存在する。番号だけで結ぶと他人の名前が付く。
    住所は載せない（applicants/agents に住所列が無いうえ、常駐ぶんが倍になる）。
    """
    schema = {"law_cd": pl.Utf8, "app_num": pl.Utf8,
              "crrspnd_num": pl.Utf8, "ae_name": pl.Utf8}
    files = _article_files(root, "ae")
    if not files:
        return pl.DataFrame(schema=schema)
    lf = (pl.scan_parquet(files)
            .select(pl.col("law_cd"), pl.col("app_num"),
                    pl.col("abae_crrspnd_num").alias("crrspnd_num"),
                    pl.col("abae_appl_atty_name").alias("ae_name"),
                    pl.col("repeat_num"))
            .filter(pl.col("crrspnd_num").is_not_null()))
    # 同じ対応番号の ae が複数あっても行を増やさない（増えると出願人が水増しされる）。
    # 順序が実行ごとに変わらないよう repeat_num で決める
    return (lf.group_by(["law_cd", "app_num", "crrspnd_num"])
              .agg(pl.col("ae_name")
                     .sort_by(pl.col("repeat_num").cast(pl.Int32, strict=False))
                     .first())
              .collect())


def _stage_people(settings: Settings, root: Path) -> dict[str, int]:
    """`aa` 記事 → applicants / agents。名前は 03マスタ ⟕ ae で解決する。"""
    files = _article_files(root, "aa")
    if not files:
        return {}
    ae = _ae_names(root)
    names = _applicant_names(settings)
    out = {"applicants": 0, "agents": 0}
    done = other_class = 0

    for seq, chunk in enumerate(_chunks(files, CHUNK_PARTS), 1):
        df = pl.read_parquet(chunk).with_columns(
            # 'FFFFFFFFF' は「ID不明」の特記値。null と同じに倒す（名前は引けない）
            pl.when(pl.col("abaa_appl_atty_id") == UNKNOWN_APPLICANT_ID)
              .then(None).otherwise(pl.col("abaa_appl_atty_id")).alias("person_id"),
            pl.when(pl.col("abaa_crrspnd_num") == NO_CRRSPND)
              .then(None).otherwise(pl.col("abaa_crrspnd_num")).alias("crrspnd_num"),
        )
        # left join の結合キーが null の行は当たらない（polars 既定）。
        # 対応番号なし＝ae参照なし、識別番号なし＝台帳参照なし、が自然に表現される
        df = (df.join(ae, on=["law_cd", "app_num", "crrspnd_num"], how="left")
                .join(names, left_on="person_id", right_on="applicant_id", how="left"))
        df = df.with_columns(
            # 識別番号があれば台帳の名称、無ければ ae 行の氏名
            pl.coalesce([pl.col("applicant_name"), pl.col("ae_name")]).alias("person_name"),
            pl.col("app_num").alias("application_number"),
            pl.col("repeat_num").cast(pl.Int32, strict=False).alias("seq"),
        ).with_columns(_year_expr(), *_std_columns())

        appl = df.filter(pl.col("abaa_appl_atty_class") == "1").with_columns(
            pl.col("person_id").alias("applicant_id"),
            pl.col("person_name").alias("applicant_name"),
            # `abaa_rep_appl_id` はコード表 01610「代表出願人識別」(C1)。
            # 0=代表出願人以外 / 1=代表出願人。ID ではなくフラグなので '1' だけを見る
            #（実測サンプル400万行は全行 '0' ＝ 単独出願が大半、と読める）
            (pl.col("abaa_rep_appl_id") == "1").alias("is_representative"),
        )
        agent = df.filter(pl.col("abaa_appl_atty_class") == "2").with_columns(
            pl.col("person_id").alias("agent_id"),
            pl.col("person_name").alias("agent_name"),
        )
        out["applicants"] += _stage(settings, "applicants", appl, seq)
        out["agents"] += _stage(settings, "agents", agent, seq)
        # 出願人でも代理人でもない行（class が空など）。実測では4百万行中5行だが、
        # 黙って消すと「どちらのテーブルにも居ない人」が何人居るのか分からなくなる
        other_class += df.height - appl.height - agent.height
        done += len(chunk)
        print(f"    aa {done}/{len(files)} ファイル  出願人 {out['applicants']:,} / "
              f"代理人 {out['agents']:,}", flush=True)
    if other_class:
        print(f"    ※ 出願人・代理人のどちらでもない aa 行: {other_class:,}", flush=True)
    return out


def _stage_inventors(settings: Settings, root: Path) -> int:
    files = _article_files(root, "ii")
    total = 0
    for seq, chunk in enumerate(_chunks(files, CHUNK_PARTS), 1):
        df = pl.read_parquet(chunk).with_columns(
            pl.col("app_num").alias("application_number"),
            pl.col("repeat_num").cast(pl.Int32, strict=False).alias("seq"),
            pl.col("abii_inventor_name").alias("inventor_name"),
            pl.col("abii_inventor_addr").alias("inventor_addr"),
        ).with_columns(_year_expr(), *_std_columns())
        total += _stage(settings, "inventors", df, seq)
    return total


def _stage_priorities(settings: Settings, root: Path) -> int:
    """`pp` 記事 → priorities。

    ★注意（スキーマ側の問題なのでここでは直していない）: `priorities` の主キーは
      (law_cd, application_number, priority_kind, priority_number) で、
      **`priority_number` は実測0.9%が欠ける**（古い出願）。polars の group_by は
      null どうしを同じキーとみなすので、番号の無い優先権が同一出願に複数あると
      統合で1件に潰れる。主キーに `seq` を足すか、番号欠けを別扱いにする必要がある。
    """
    files = _article_files(root, "pp")
    total = 0
    for seq, chunk in enumerate(_chunks(files, CHUNK_PARTS), 1):
        df = pl.read_parquet(chunk).with_columns(
            pl.col("app_num").alias("application_number"),
            # pp は「パリ条約に基づく優先権」記事（コード表01840）。
            # 国内優先権は別記事('ip')なので、ここで kind を決め打ちしてよい
            pl.lit("paris").alias("priority_kind"),
            pl.col("abpp_pri_cntry_cd").alias("priority_country"),
            pl.col("abpp_pri_app_num").alias("priority_number"),
            # 日付は YYYYMMDD。19630000 のような月日欠けは黙って null（parse_yyyymmdd と同じ）
            pl.col("abpp_pri_claim_dt")
              .str.strptime(pl.Date, "%Y%m%d", strict=False).alias("priority_date"),
        ).with_columns(_year_expr(), *_std_columns())
        total += _stage(settings, "priorities", df, seq)
    return total


def _emit_designated_states(settings: Settings, root: Path) -> int:
    """`ds` 記事 → 出願ごとの指定国リスト。

    ★`applications` には**書かない**。1出願1行のテーブルなので、
      ここで書くと案件の背骨を上書きして他の列を全部 null にしてしまう。
      別Parquetに出しておき、`applications` への合成は呼び出し側に任せる。
    """
    files = _article_files(root, "ds")
    if not files:
        return 0
    lf = (pl.scan_parquet(files)
            .filter(pl.col("abds_design_state_cd").is_not_null())
            .group_by(["law_cd", "app_num"])
            .agg(pl.col("abds_design_state_cd")
                   .sort_by(pl.col("repeat_num").cast(pl.Int32, strict=False))
                   .alias("designated_states"))
            .select(pl.col("app_num").alias("application_number"),
                    pl.col("law_cd"), pl.col("designated_states"))
            .with_columns(_year_expr()))
    return _write_side_table(settings, lf, "designated_states.parquet")


def _emit_parent_application(settings: Settings, root: Path) -> int:
    """`na`（新出願記事）→ 出願と「新出願」の対応表。

    ★**向きが逆**。`docs/STANDARD_DATA_DESIGN.md` は
      `abna_newapp_app_num` を「分割・変更の**元**（親）」と書いているが、根拠3つで**子**:

      1. コード表 01490「新願フラグ」の説明が
         「**当該出願に対して新出願が出願されているか否か**」＝ 主語は原出願の側
      2. 実測サンプルの newapp は必ず**後年**
         （1967000822→1978121950 / 1967001298→1976082637）
      3. 親番号は 01 の g系 `abpa_parent_app_num` から既に取れている
         （`build_applications` の `AB_COLUMNS`）。同じものが2箇所にある必要はない

      `abna_newapp_app_typ` はコード表 01100「原出願種別」（04=分割/05=変更/…）で、
      **この行の出願から見た関係**を表す。つまり
      「application_number（原出願）から newapp_application_number（新出願）が
      04=分割で生まれた」と読む。`applications.parent_application_number` に
      入れるなら**行を裏返して newapp 側の出願に付ける**ことになるので、
      判断を誤らないよう列名は原文のまま残し、合成は呼び出し側に委ねる。
    """
    files = _article_files(root, "na")
    if not files:
        return 0
    lf = (pl.scan_parquet(files)
            .filter(pl.col("abna_newapp_app_num").is_not_null())
            .select(pl.col("app_num").alias("application_number"),
                    pl.col("law_cd"),
                    pl.col("repeat_num").cast(pl.Int32, strict=False).alias("seq"),
                    pl.col("abna_newapp_app_num").alias("newapp_application_number"),
                    pl.col("abna_newapp_law_cd").alias("newapp_law_cd"),
                    pl.col("abna_newapp_app_typ").alias("newapp_app_type"))
            .with_columns(_year_expr()))
    return _write_side_table(settings, lf, "parent_application.parquet")


def _write_side_table(settings: Settings, lf: pl.LazyFrame, name: str) -> int:
    """`applications` へ合成する材料を1枚のParquetで出す。"""
    out = std_root(settings) / name
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".parquet.tmp")
    try:
        lf.sink_parquet(tmp, compression="zstd")
    except Exception:      # ストリーミングで書けない構成のときだけ従来経路へ
        lf.collect().write_parquet(tmp, compression="zstd")
    tmp.replace(out)
    return pl.scan_parquet(out).select(pl.len()).collect().item()


def build_biblog(settings: Settings, reuse_routed: bool = False) -> int:
    """`01/upd_pmab_gr_appl_case_biblog.tsv` を取り込む（振り分け→結合）。

    ★**統合(`merge_table_year`)はしない。** `build_applications` と同じ理由で、
      走行中の整理標準化バッチが最後に1回だけ統合するのに任せる。

    `reuse_routed=True` なら第1段（解凍1回・数時間）を飛ばして、
    既にある記事別Parquetから結合だけやり直す。
    """
    arc_name, member = BIBLOG
    arc = find_archive(settings, arc_name)
    if arc is None:
        raise FileNotFoundError(
            f"{arc_name} が見つかりません: {settings.ssd_work / 'raw' / 'standard_data'}")
    # ★第1段に入る前に台帳の有無を見る。無いまま数時間流すと、
    #   出願人名の9割が null の断片が出来上がる
    _applicant_names(settings)

    root = std_root(settings)
    if reuse_routed and any(root.glob("*/*.parquet")):
        print("  [1/2] 記事別Parquetを再利用（振り分けを飛ばす）", flush=True)
    else:
        print(f"  [1/2] {member} を記事別に振り分け", flush=True)
        _route_articles(settings, arc, member)

    print("  [2/2] 記事別Parquetを結合して staging へ", flush=True)
    _clear_stale_fragments(settings)
    result = _stage_people(settings, root)
    result["inventors"] = _stage_inventors(settings, root)
    result["priorities"] = _stage_priorities(settings, root)
    result["designated_states"] = _emit_designated_states(settings, root)
    result["parent_application"] = _emit_parent_application(settings, root)
    for k, v in result.items():
        print(f"    {k}: {v:,} 行", flush=True)
    return sum(result.values())


# --- 引用・権利者・審判 -------------------------------------------------------
# ★出願番号の形式がファイルごとに違う（実測）。ここを外すと1件も突き合わない
#   08: "12000005267" = **四法コード1桁 + 出願番号10桁**の連結
#   05: app_num は "0000000000"（未設定）が普通。実質のキーは reg_num
#   17: snpn_bngu(審判番号) / sytgn_bngu(出願番号) とも素直な10桁
SIDE_SOURCES = {
    "citations": {
        "archive": "08.tar.gz",
        "member": "08/upd_intnl_citation_doc_mstr_data.tsv",
        "table": "citations",
    },
    "right_persons": {
        "archive": "05.tar.gz",
        "member": "05/upd_right_person_art_p.tsv",
        "table": "right_persons",
    },
    "appeals": {
        "archive": "17.tar.gz",
        "member": "17/upd_snpn_zkn.tsv",
        "table": "appeals",
    },
}


def _split_law_app(v: str | None) -> tuple[str | None, str | None]:
    """`12000005267` → ("1", "2000005267")。11桁のときだけ分ける。"""
    s = _blank_to_none(v)
    if not s:
        return None, None
    if len(s) == 11 and s.isdigit():
        return s[0], s[1:]
    return None, s


def _row_citations(r: dict) -> dict | None:
    law, app = _split_law_app(r.get("app_num"))
    doc = _blank_to_none(r.get("doc_num"))
    if not app or not doc:
        return None
    return {
        "law_cd": law or "1", "application_number": app,
        "cited_doc_number": doc,
        "citation_type": _blank_to_none(r.get("citation_typ")),
        "cited_kind": "patent",
        "drafted_date": _std_date(r.get("draft_dt")),
    }


def _row_right_persons(r: dict) -> dict | None:
    reg = _blank_to_none(r.get("reg_num"))
    if not reg:
        return None
    app = _blank_to_none(r.get("app_num"))
    if app and set(app) == {"0"}:
        app = None                     # "0000000000" は未設定
    return {
        "law_cd": _blank_to_none(r.get("law_cd")) or "1",
        "application_number": app,
        "registration_number": reg,
        "seq": _int_or(r.get("pe_num"), 1),
        "right_person_id": _blank_to_none(r.get("right_person_appl_id")),
        "right_person_name": _blank_to_none(r.get("right_person_name")),
        "share": None,
    }


def _row_appeals(r: dict) -> dict | None:
    ap = _blank_to_none(r.get("snpn_bngu"))
    if not ap:
        return None
    return {
        "law_cd": "1",
        "application_number": _blank_to_none(r.get("sytgn_bngu")),
        "appeal_number": ap,
        "appeal_type": _blank_to_none(r.get("snpn_sybt")),
        "kind_of_instance": None,
        "request_date": _std_date(r.get("snpn_sikyu_dt")),
        "result": _blank_to_none(r.get("snpn_zkn_sisyu_sybn_cd")),
        "result_date": _std_date(r.get("sisyu_sybn_kkti_dt")),
    }


_ROW_BUILDERS = {
    "citations": _row_citations,
    "right_persons": _row_right_persons,
    "appeals": _row_appeals,
}


def _int_or(v, default):
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        return default


def build_side_table(settings: Settings, target: str) -> int:
    """引用・権利者・審判を staging へ流す（統合は build_master に任せる）。"""
    from .build_master import _year_from_app_number

    spec = SIDE_SOURCES[target]
    arc = find_archive(settings, spec["archive"])
    if arc is None:
        raise FileNotFoundError(f"{spec['archive']} が見つかりません")

    tbl = sch.get(spec["table"])
    want = {c.name: c.dtype for c in tbl.columns}
    make = _ROW_BUILDERS[target]
    out_dir = staging_dir(settings) / spec["table"]
    n = skipped = part = 0
    t0 = time.time()

    with tr.open_member(arc, spec["member"]) as fh:
        for batch in tr.iter_batches(fh, size=BATCH):
            rows = []
            for r in batch:
                row = make(r)
                if row is None:
                    skipped += 1
                    continue
                row["application_year"] = _year_from_app_number(
                    row.get("application_number"))
                row["source"] = f"std:{spec['archive'][:2]}"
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
            df = df.with_columns(pl.lit("std").alias(COL_IMAGE)).select([*want, COL_IMAGE])
            part += 1
            for (year,), sub in df.group_by(["application_year"]):
                y = "unknown" if year is None else str(year)
                d = out_dir / f"year={y}"
                d.mkdir(parents=True, exist_ok=True)
                sub.write_parquet(d / f"std_{target}__{part:05d}.parquet",
                                  compression="zstd")
            n += df.height
            if part % 20 == 0:
                print(f"    {n:,} 件  {time.time() - t0:,.0f}s", flush=True)
    print(f"  {target}: {n:,} 件（キー不足で除外 {skipped:,}）", flush=True)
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
        # 出願人・代理人・発明者・優先権（＋指定国/新出願の材料）を一度に作る。
        # 解凍が30.5GB×1回なので、テーブル単位に分けると解凍が増える
        "biblog": build_biblog,
        "citations": lambda st: build_side_table(st, "citations"),
        "right_persons": lambda st: build_side_table(st, "right_persons"),
        "appeals": lambda st: build_side_table(st, "appeals"),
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
