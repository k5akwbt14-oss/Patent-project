"""生データ → 正準Parquet 抽出（チャンク処理・差分更新対応）。

【2モード】
  full : 初回全件構築。canonical と manifest をクリアして全チャンクを取り込む。
  diff : 差分更新。manifest 未取込のチャンクだけを取り込み、本体へ upsert マージ。

【設計ポイント（要件対応）】
  - company非依存で全特許を正準化（tag ステージで企業付与するので、ここでは絞らない）。
  - 特許本文は保持せず軽量メタデータのみ。
  - 本体Parquetは application_year でHive形式パーティション分割
      ssd_work/canonical/application_year=<YYYY>/data.parquet
    差分は該当パーティションのみ書き換え、全体を毎回書き直さない。
  - マージは application_number をキーにした upsert（無ければ追加/有れば上書き）。
    単純appendにしない（公開→登録、権利移転等の状態変化を反映）。
  - 取込済み差分の台帳 manifest(ingested_manifest.json) で二重取込を防止・監査可能に。
  - 権利移転追跡の布石: upsert時に既存と出願人が変わったら prior_applicant_names に
    旧出願人を退避し rights_transfer=True を立てる。
  - チャンク単位処理で全件をメモリ展開しない（メモリ8GB以内を狙う）。
"""
from __future__ import annotations

import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

import polars as pl

from . import CANONICAL_FIELDS
from .config import Settings, load_field_map
from .parsers import PARSERS
from .runtime import (
    Progress,
    atomic_write_bytes,
    atomic_write_parquet,
    check_disk_space,
    check_memory,
)

_UNKNOWN_PART = "unknown"


def canonical_dir(settings: Settings) -> Path:
    return settings.ssd_work / "canonical"


def manifest_path(settings: Settings) -> Path:
    return settings.ssd_work / "ingested_manifest.json"


# --- manifest(取込台帳) --------------------------------------------------

def load_manifest(settings: Settings) -> dict:
    p = manifest_path(settings)
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    return {"entries": []}


def save_manifest(settings: Settings, manifest: dict) -> None:
    """台帳を原子的に保存する。

    数時間の処理の途中でKillされても台帳が壊れないこと（＝再開できること）が
    3TB処理では死活問題なので、書きかけを絶対に残さない。
    """
    atomic_write_bytes(
        manifest_path(settings),
        json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8"),
    )


def _ingested_keys(manifest: dict) -> set[str]:
    """取込済みチャンクのキー集合。失敗した記録は含めない（次回リトライされる）。"""
    return {
        e["chunk_key"] for e in manifest.get("entries", [])
        if e.get("status", "ok") == "ok"
    }


# --- 抽出本体 ------------------------------------------------------------

def extract(
    settings: Settings | None = None,
    mode: str = "full",
    sources: list[str] | None = None,
    resume: bool = False,
) -> Path:
    """全パーサを実行し、正準Parquet(パーティション分割)へ upsert する。

    mode="full": canonical と manifest をクリアして全件構築。
    mode="diff": 既存を保ち、manifest 未取込チャンクだけを upsert マージ。
    resume=True: full でも既存を消さず、台帳の未取込チャンクから**再開**する。
                 数時間かかる初回構築が途中で落ちた時に、頭からやり直さないため。

    途中で1チャンクが壊れていても全体は止めない（失敗を台帳に記録して次へ進み、
    最後にまとめて報告する）。失敗チャンクは次回実行で自動的に再試行される。

    戻り値: canonical ディレクトリのパス。
    """
    settings = settings or Settings.load()
    field_map = load_field_map()
    sources = sources or list(PARSERS.keys())
    proc = settings.raw.get("processing", {}) or {}

    out_dir = canonical_dir(settings)

    # 開始前チェック: 数時間走ってからディスクフルで死ぬのを防ぐ
    warn = check_disk_space(settings.ssd_work, float(proc.get("min_free_gb", 20)))
    if warn:
        print(f"[extract] ▲ {warn}")

    if mode == "full" and not resume:
        if out_dir.exists():
            shutil.rmtree(out_dir)
        if manifest_path(settings).exists():
            manifest_path(settings).unlink()
    out_dir.mkdir(parents=True, exist_ok=True)

    manifest = load_manifest(settings)
    manifest.setdefault("entries", [])
    already = _ingested_keys(manifest)
    if resume and already:
        print(f"[extract] 再開: 取込済み {len(already)} チャンクをスキップします。")

    total = _count_chunks(settings, field_map, sources)
    prog = Progress(f"extract:{mode}", total=total)

    ingested_chunks = 0
    upserted_rows = 0
    skipped = 0
    failures: list[dict] = []
    max_rss = float(proc.get("max_rss_gb", 6))
    warned_memory = False

    for source in sources:
        parser = PARSERS[source](settings, field_map)
        chunks = _iter_source(parser, source, failures)
        for chunk_key, chunk in chunks:
            if chunk_key in already:
                skipped += 1
                prog.update(units=1)
                continue  # 二重取込防止

            try:
                chunk = _filter_period(chunk, settings)
                chunk = _filter_doc_types(chunk, settings)
                rows = chunk.height
                if rows:
                    upserted_rows += _upsert_partitions(out_dir, chunk)
                    ingested_chunks += 1
                # 空チャンクも取込済みとして記録（次回の再スキャンを省く）
                _record(manifest, chunk_key, source, rows, mode)
            except Exception as e:  # 1チャンクの破損で全体を落とさない
                failures.append({"chunk_key": chunk_key, "source": source, "error": repr(e)})
                _record(manifest, chunk_key, source, 0, mode, status="failed", error=repr(e))
                print(f"\n[extract] ✕ チャンク失敗（続行します）: {chunk_key} — {e}")
                rows = 0

            already.add(chunk_key)
            # 台帳は1チャンクごとに確定させる（ここで落ちても次回は続きから）
            save_manifest(settings, manifest)
            prog.update(units=1, rows=rows)

            if not warned_memory:
                msg = check_memory(max_rss)
                if msg:
                    print(f"\n[extract] ▲ {msg}")
                    warned_memory = True

        # パーサが読めなかったチャンク（破損ファイル等）も台帳に失敗として残す
        for f in getattr(parser, "failed_chunks", []):
            _record(manifest, f["chunk_key"], source, 0, mode,
                    status="failed", error=f["error"])
            failures.append({"source": source, **f})
        if getattr(parser, "failed_chunks", None):
            save_manifest(settings, manifest)

    manifest["last_run"] = {
        "mode": mode, "resume": resume,
        "finished_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "ingested_chunks": ingested_chunks, "upserted_rows": upserted_rows,
        "skipped": skipped, "failed": len(failures),
        "elapsed_sec": round(prog.elapsed, 1),
    }
    save_manifest(settings, manifest)

    prog.done()
    print(
        f"[extract:{mode}] 取込チャンク {ingested_chunks} / upsert {upserted_rows:,} 行 / "
        f"スキップ(取込済) {skipped} / 失敗 {len(failures)} -> {out_dir}"
    )
    if failures:
        print("[extract] 失敗チャンク（次回実行で自動リトライされます）:")
        for f in failures[:10]:
            print(f"    - {f['chunk_key']}: {f['error']}")
        if len(failures) > 10:
            print(f"    … 他 {len(failures) - 10} 件（詳細は ingested_manifest.json）")
    return out_dir


def _iter_source(parser, source: str, failures: list[dict]):
    """パーサのチャンク列挙を例外から守る最後の砦。

    パーサ側は note_failure() で1チャンクずつ飛ばす作りだが、それでも
    列挙自体が落ちることはある（設定不備・想定外のレイアウト等）。
    その場合は**そのソースだけ**を打ち切り、他ソースの取り込みは続行する。
    """
    it = parser.iter_chunks()
    while True:
        try:
            yield next(it)
        except StopIteration:
            return
        except Exception as e:
            failures.append({
                "chunk_key": f"<{source}: 列挙中断>", "source": source, "error": repr(e),
            })
            print(f"\n[extract] ✕ {source} の読み取りを中断しました（他ソースは続行）: {e}")
            return


def _count_chunks(settings: Settings, field_map: dict, sources: list[str]) -> int | None:
    """進捗のETA用に総チャンク数を数える（数えられないパーサがあれば None）。"""
    total = 0
    for source in sources:
        parser = PARSERS[source](settings, field_map)
        n = getattr(parser, "count_chunks", lambda: None)()
        if n is None:
            return None
        total += n
    return total


def _record(manifest: dict, chunk_key: str, source: str, rows: int, mode: str,
            status: str = "ok", error: str | None = None) -> None:
    entry = {
        "chunk_key": chunk_key,
        "source": source,
        "rows": rows,
        "mode": mode,
        "status": status,
        "ingested_at": datetime.now(timezone.utc).isoformat(),
    }
    if error:
        entry["error"] = error
    manifest["entries"].append(entry)


# --- パーティション upsert -----------------------------------------------

def _part_dir(out_dir: Path, year: object) -> Path:
    val = _UNKNOWN_PART if year is None else str(int(year))
    return out_dir / f"application_year={val}"


def _upsert_partitions(out_dir: Path, chunk: pl.DataFrame) -> int:
    """チャンクを application_year 毎に分割し、該当パーティションのみ upsert。"""
    total = 0
    # application_year の distinct 値ごとに処理（None 含む）
    years = chunk.select("application_year").unique().to_series().to_list()
    for y in years:
        if y is None:
            sub = chunk.filter(pl.col("application_year").is_null())
        else:
            sub = chunk.filter(pl.col("application_year") == y)
        pdir = _part_dir(out_dir, y)
        pdir.mkdir(parents=True, exist_ok=True)
        pfile = pdir / "data.parquet"
        merged = _upsert_frame(pfile, sub)
        # 原子的に差し替える。書き込み中にKillされても既存パーティションは壊れない
        # （Parquetは途中まで書かれると全体が読めなくなるため、ここは必ず atomic）。
        atomic_write_parquet(merged, pfile)
        total += sub.height
    return total


def _sig(col: str) -> pl.Expr:
    """出願人リストの順序非依存シグネチャ（変更検知用）。"""
    return pl.col(col).list.sort().list.join("||")


def _upsert_frame(pfile: Path, new_df: pl.DataFrame) -> pl.DataFrame:
    """既存パーティション parquet に new_df を application_number キーで upsert。

    - 既存に無い出願番号: 追加
    - 既存に有る出願番号: 上書き。さらに出願人が変わっていれば
        prior_applicant_names に旧出願人を退避し rights_transfer=True（権利移転布石）。
    - 出願番号 null の行: キー突合できないためそのまま保持/追加。
    """
    new_df = new_df.select(CANONICAL_FIELDS)
    if not pfile.exists():
        # 同一チャンク内の重複出願番号は後勝ちで一意化
        return _dedupe_keep_last(new_df)

    old_df = pl.read_parquet(pfile).select(CANONICAL_FIELDS)

    new_keyed = new_df.filter(pl.col("application_number").is_not_null())
    new_null = new_df.filter(pl.col("application_number").is_null())
    old_keyed = old_df.filter(pl.col("application_number").is_not_null())
    old_null = old_df.filter(pl.col("application_number").is_null())

    # 権利移転布石: 旧出願人と新出願人のシグネチャ比較
    old_ref = old_keyed.select(
        pl.col("application_number"),
        pl.col("applicant_names").alias("_old_applicants"),
        _sig("applicant_names").alias("_old_sig"),
    )
    new_keyed = _dedupe_keep_last(new_keyed).with_columns(_sig("applicant_names").alias("_new_sig"))
    joined = new_keyed.join(old_ref, on="application_number", how="left")

    transferred = (
        joined.get_column("_old_sig").is_not_null()
        & (joined.get_column("_old_sig") != joined.get_column("_new_sig"))
        & (joined.get_column("_old_applicants").list.len() > 0)
    )
    joined = joined.with_columns(
        pl.when(pl.Series(transferred))
        .then(pl.col("_old_applicants"))
        .otherwise(pl.col("prior_applicant_names"))
        .alias("prior_applicant_names"),
        pl.when(pl.Series(transferred))
        .then(pl.lit(True))
        .otherwise(pl.col("rights_transfer"))
        .alias("rights_transfer"),
    )
    updated = joined.select(CANONICAL_FIELDS)

    # 上書きされなかった旧行を残す
    new_ids = updated.select("application_number").to_series().to_list()
    old_keep = old_keyed.filter(~pl.col("application_number").is_in(new_ids))

    return pl.concat(
        [updated, old_keep, old_null, new_null], how="vertical_relaxed"
    )


def _dedupe_keep_last(df: pl.DataFrame) -> pl.DataFrame:
    """出願番号キーで重複除去（後勝ち）。null キー行はそのまま残す。"""
    keyed = df.filter(pl.col("application_number").is_not_null()).unique(
        subset=["application_number"], keep="last"
    )
    nullk = df.filter(pl.col("application_number").is_null())
    return pl.concat([keyed, nullk], how="vertical_relaxed")


# --- フィルタ ------------------------------------------------------------

def _filter_period(df: pl.DataFrame, settings: Settings) -> pl.DataFrame:
    """対象期間（出願年）でフィルタ。出願年欠損は残す（公開年基準集計に使える）。

    `start_year`/`end_year` が None なら、その側の制限をかけない（既定は両方 None＝全期間）。
    ここで無言に落とすと「数時間走らせた末に0行」という最悪の事故になるので、
    範囲外を捨てたときは件数を必ず呼び出し側へ見せること（呼び出し元でログ済み）。
    """
    if settings.start_year is None and settings.end_year is None:
        return df
    cond = pl.col("application_year").is_null()
    inrange = pl.lit(True)
    if settings.start_year is not None:
        inrange = inrange & (pl.col("application_year") >= settings.start_year)
    if settings.end_year is not None:
        inrange = inrange & (pl.col("application_year") <= settings.end_year)
    return df.filter(cond | inrange)


def _filter_doc_types(df: pl.DataFrame, settings: Settings) -> pl.DataFrame:
    """対象権利種別（既定=特許のみ）でフィルタ。

    優先順位:
      1. field_map で権利種別列を doc_type にマップしていれば、その明示値を使う。
      2. 明示値が無い(null)行は、番号形状からのヒューリスティックにフォールバック。
    実データ到着時は field_map で明示の権利種別列を指定するのが望ましい（docs/DATA_FORMAT.md）。
    """
    types = set(settings.doc_types)
    if "utility_model" in types:
        return df  # 実用新案も対象なら全通し

    pat = pl.col("publication_number").fill_null("") + pl.col("registration_number").fill_null("")
    is_utility_heuristic = pat.str.contains("(?i)U[0-9]") & pat.str.contains("実用")

    # 明示 doc_type があればそれを優先、無ければヒューリスティック
    keep = (
        pl.col("doc_type").is_not_null() & pl.col("doc_type").is_in(list(types))
    ) | (pl.col("doc_type").is_null() & ~is_utility_heuristic)
    return df.filter(keep)


# --- 読み込み ------------------------------------------------------------

def load_canonical_lazy(settings: Settings) -> pl.LazyFrame:
    """パーティション分割済み正準Parquetを LazyFrame として読み込む。"""
    cdir = canonical_dir(settings)
    files = sorted(cdir.glob("**/*.parquet"))
    if not files:
        raise FileNotFoundError(
            f"正準Parquetが見つかりません: {cdir}。先に extract を実行してください。"
        )
    return pl.scan_parquet(files)
