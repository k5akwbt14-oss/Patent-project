"""来歴（プロヴェナンス）: 「この数字の根拠は？」に機械で答えるための刻印。

## 何を解決するか
記事に載せた数字が後から疑われたとき、必要なのは
  「どのデータ版を・いつ抽出し・どの条件で絞った結果か」
を**出力物そのものから**辿れること。人の記憶やチャット履歴に頼らない。

## 仕組み（3点セット）
1. `run_id` … 1回の analyze 実行を指す12桁ID。**全CSVの最終列**に刻む。
2. `run_manifest.json` … run_id をキーに、データ版・抽出日時・絞り込み条件・
   出力ファイル一覧(行数/列/SHA256)を1ファイルにまとめる。CSVはこれと join できる。
3. `dataset_version` … 正準Parquetと取込台帳(manifest)から決まるデータの版。
   `quality_report.json`（doctor）にも同じ版が入るので、
   **「このCSVは、どの健診結果に対応するのか」**が一意に決まる。

dataset_version は「中身」からだけ作る（ファイル名・サイズ・取込台帳の行数）。
再ビルドしても中身が同じなら同じ版になるよう、mtime は混ぜない。
"""
from __future__ import annotations

import hashlib
import json
import subprocess
from dataclasses import asdict, dataclass, field as dc_field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import polars as pl

from .config import Settings, config_dir, load_companies, get_field, repo_root

STAMP_COLUMN = "run_id"
MANIFEST_NAME = "run_manifest.json"


# --- 小道具 ---------------------------------------------------------------

def _sha256_of_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def file_digest(path: Path, chunk: int = 1 << 20) -> str:
    """ファイルのSHA256（先頭16桁）。CSVが差し替えられていないかの確認用。"""
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()[:16]


def _period_text(filters: dict[str, Any]) -> str:
    """来歴表示用の期間文字列。両端 None（＝全期間）を "None–None年" と出さないため。"""
    s, e = filters.get("start_year"), filters.get("end_year")
    if s is None and e is None:
        return "全期間"
    if s is None:
        return f"〜{e}年"
    if e is None:
        return f"{s}年〜"
    return f"{s}–{e}年"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def code_version() -> str:
    """解析コードの版（git の短縮SHA。未コミット変更があれば +dirty）。

    git が無い/リポジトリでない環境でも落ちない（"unknown" を返す）。
    """
    try:
        root = repo_root()
        sha = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], cwd=root,
            capture_output=True, text=True, timeout=10,
        )
        if sha.returncode != 0:
            return "unknown"
        rev = sha.stdout.strip()
        dirty = subprocess.run(
            ["git", "status", "--porcelain"], cwd=root,
            capture_output=True, text=True, timeout=10,
        )
        return rev + ("+dirty" if dirty.stdout.strip() else "")
    except Exception:
        return "unknown"


def config_digest() -> str:
    """config/*.yaml 全体のダイジェスト。設定を変えれば版が変わる＝再現条件の同一性。"""
    h = hashlib.sha256()
    for p in sorted(config_dir().glob("*.yaml")):
        h.update(p.name.encode("utf-8"))
        h.update(p.read_bytes())
    return h.hexdigest()[:12]


# --- データ版 -------------------------------------------------------------

def dataset_version(settings: Settings) -> str:
    """正準Parquet＋取込台帳から決まる「データの版」。

    混ぜるもの: 正準Parquetの(相対パス, バイト数) と 取込台帳の(チャンクキー, 行数, 状態)。
    混ぜないもの: mtime（同じ中身を作り直しただけで版が変わってしまうため）。
    """
    from .extract import canonical_dir, load_manifest

    h = hashlib.sha256()
    cdir = canonical_dir(settings)
    n_files = 0
    total_bytes = 0
    if cdir.exists():
        for p in sorted(cdir.rglob("*.parquet")):
            rel = p.relative_to(cdir).as_posix()
            size = p.stat().st_size
            h.update(f"{rel}:{size}\n".encode("utf-8"))
            n_files += 1
            total_bytes += size
    man = load_manifest(settings)
    for e in man.get("entries", []):
        h.update(
            f"{e.get('chunk_key')}:{e.get('rows')}:{e.get('status')}\n".encode("utf-8")
        )
    return f"ds-{h.hexdigest()[:10]}"


def _extracted_at(settings: Settings) -> str:
    """抽出（extract）が最後に完了した時刻。台帳が無ければ空文字。"""
    from .extract import load_manifest

    man = load_manifest(settings)
    last = (man.get("last_run") or {}).get("finished_at")
    if last:
        return str(last)
    return max((e.get("ingested_at", "") for e in man.get("entries", [])), default="")


# --- 本体 -----------------------------------------------------------------

@dataclass
class RunProvenance:
    """1回の analyze 実行の来歴。CSV・run_manifest・図フッターの三者を結ぶ。"""

    run_id: str
    dataset_version: str
    data_source: str          # synthetic | jpo_bulk（合成データの数字を記事に出さないための印）
    extracted_at: str         # 元データを取り込んだ時刻（＝データの鮮度）
    generated_at: str         # このCSVを作った時刻
    code_version: str
    config_digest: str
    filters: dict[str, Any] = dc_field(default_factory=dict)
    companies: list[str] = dc_field(default_factory=list)
    metrics: list[str] = dc_field(default_factory=list)

    @property
    def is_synthetic(self) -> bool:
        return self.data_source == "synthetic"

    def summary_line(self) -> str:
        """図フッターやコンソールに1行で出す要約。"""
        src = "合成データ" if self.is_synthetic else "特許庁バルク"
        scope = self.filters.get("field_name") or "全分野"
        return (
            f"{self.run_id} · {self.dataset_version} · {src} · {scope} · "
            f"{_period_text(self.filters)}"
        )


def build(
    settings: Settings,
    field_id: str | None = None,
    metrics: list[str] | None = None,
    companies: list[str] | None = None,
    extra_filters: dict[str, Any] | None = None,
) -> RunProvenance:
    """現在の設定・データ状態から来歴を組み立てる（run_id を確定させる）。

    `companies` / `extra_filters` は**検索式アプリ用**の口。
    アプリの対象は `companies.yaml` の5社ではないので、
    「実際に何を対象にした図なのか」をここに書けないと来歴が嘘になる。
    どちらも省略時は従来と完全に同じ（run_id も変わらない）。
    """
    from .quality import _detect_data_source

    dsv = dataset_version(settings)
    fobj = get_field(field_id) if (field_id and field_id != "all") else None
    filters = {
        "field_id": field_id or "all",
        "field_name": fobj.name if fobj else "全分野",
        "field_scheme": fobj.scheme if fobj else None,
        "field_codes": list(fobj.codes) if fobj else [],
        "field_match": settings.field_match,
        "start_year": settings.start_year,
        "end_year": settings.end_year,
        "doc_types": list(settings.doc_types),
        "portfolio_cagr_years": settings.portfolio_cagr_years,
        "grant_lead_time": dict(settings.grant_lead_time),
    }
    # 検索式など追加の絞り込みは filters に載せる（＝run_id に効く）。
    # 空のときは何も足さないので、従来経路の run_id はビット単位で不変。
    if extra_filters:
        filters.update(extra_filters)
    generated_at = _now()
    key = json.dumps(
        {"d": dsv, "f": filters, "t": generated_at, "m": metrics or []},
        ensure_ascii=False, sort_keys=True,
    )
    run_id = "r" + _sha256_of_bytes(key.encode("utf-8"))[:12]
    return RunProvenance(
        run_id=run_id,
        dataset_version=dsv,
        data_source=_detect_data_source(settings),
        extracted_at=_extracted_at(settings),
        generated_at=generated_at,
        code_version=code_version(),
        config_digest=config_digest(),
        filters=filters,
        companies=(list(companies) if companies is not None
                   else [c.company_id for c in load_companies()]),
        metrics=list(metrics or []),
    )


def stamp(table: pl.DataFrame, prov: RunProvenance) -> pl.DataFrame:
    """CSVの最終列に run_id を刻む（既存列は動かさない＝後方互換）。"""
    if STAMP_COLUMN in table.columns:
        return table.with_columns(pl.lit(prov.run_id).alias(STAMP_COLUMN))
    return table.with_columns(pl.lit(prov.run_id).alias(STAMP_COLUMN))


# --- run_manifest.json ----------------------------------------------------

def _quality_link(settings: Settings, prov: RunProvenance) -> dict[str, Any]:
    """doctor の結果（quality_report.json）との突合情報。

    同じ dataset_version なら「この数字はこの健診結果に対応する」と言い切れる。
    違えば stale=True（健診が古い／別データに対するもの）。
    """
    p = settings.output / "quality_report.json"
    if not p.exists():
        return {"exists": False, "hint": "python -m patentpipe.cli doctor で健診を作れます。"}
    try:
        rep = json.loads(p.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as e:
        return {"exists": True, "readable": False, "error": repr(e)}
    dsv = rep.get("dataset_version")
    return {
        "exists": True,
        "path": str(p),
        "generated_at": rep.get("generated_at"),
        "overall": rep.get("overall"),
        "dataset_version": dsv,
        "rows": (rep.get("meta") or {}).get("rows"),
        # 版が一致しない = 健診と数字が別のデータを見ている（記事化前に doctor 再実行）
        "stale": (dsv != prov.dataset_version) if dsv else True,
    }


def write_run_manifest(
    prov: RunProvenance,
    files: list[tuple[str, pl.DataFrame, Path]],
    settings: Settings,
    out_dir: Path,
) -> Path:
    """出力ディレクトリに run_manifest.json を書く（CSVと1:1で対応づく）。"""
    out_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        **asdict(prov),
        "quality_report": _quality_link(settings, prov),
        "outputs": [
            {
                "name": name,
                "file": path.name,
                "rows": table.height,
                "columns": table.columns,
                "bytes": path.stat().st_size if path.exists() else None,
                "sha256_16": file_digest(path) if path.exists() else None,
            }
            for name, table, path in files
        ],
        "how_to_verify": (
            "各CSVの run_id 列がこのファイルの run_id と一致し、"
            "sha256_16 が現物と一致すれば、その数字はここに書かれた条件で作られたもの。"
            "python -m patentpipe.cli audit [--field <id>] で自動照合できる。"
        ),
    }
    path = out_dir / MANIFEST_NAME
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def load_run_manifest(out_dir: Path) -> dict[str, Any] | None:
    p = out_dir / MANIFEST_NAME
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None


# --- 照合（audit） --------------------------------------------------------

def verify(out_dir: Path) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """run_manifest.json と現物CSVを突き合わせる。

    戻り値: (manifest, 検証結果リスト)。結果の status は ok | modified | missing | unstamped。
    """
    man = load_run_manifest(out_dir)
    if man is None:
        return None, []
    run_id = man.get("run_id")
    results: list[dict[str, Any]] = []
    for entry in man.get("outputs", []):
        path = out_dir / entry["file"]
        row: dict[str, Any] = {"file": entry["file"], "rows": entry.get("rows")}
        if not path.exists():
            row["status"] = "missing"
            results.append(row)
            continue
        digest = file_digest(path)
        row["status"] = "ok" if digest == entry.get("sha256_16") else "modified"
        row["sha256_16"] = digest
        if STAMP_COLUMN not in (entry.get("columns") or []):
            row["status"] = "unstamped"
        row["run_id_ok"] = STAMP_COLUMN in (entry.get("columns") or [])
        results.append(row)
    return man, results


def render_audit(man: dict[str, Any], results: list[dict[str, Any]]) -> str:
    """audit コマンドのコンソール表示。"""
    f = man.get("filters", {}) or {}
    q = man.get("quality_report", {}) or {}
    src = "合成データ（記事に出さないこと）" if man.get("data_source") == "synthetic" else "特許庁バルク"
    lines = [
        "─" * 78,
        f" 出力の来歴  run_id={man.get('run_id')}",
        "─" * 78,
        f"  データ版      : {man.get('dataset_version')}   出所: {src}",
        f"  抽出(extract) : {man.get('extracted_at') or '—'}",
        f"  生成(analyze) : {man.get('generated_at')}",
        f"  コード版      : {man.get('code_version')}   設定: {man.get('config_digest')}",
        f"  絞り込み      : 分野={f.get('field_name')}({f.get('field_id')}) "
        f"判定={f.get('field_match')} 期間={_period_text(f)} "
        f"種別={'/'.join(f.get('doc_types') or [])}",
        f"  対象企業      : {len(man.get('companies') or [])}社",
        "",
    ]
    if q.get("exists"):
        mark = "▲ 版ずれ" if q.get("stale") else "✓ 一致"
        lines.append(
            f"  健診との突合  : {mark}  quality_report({q.get('dataset_version') or '版なし'}) "
            f"総合={q.get('overall')} {(q.get('generated_at') or '')[:19]}"
        )
        if q.get("stale"):
            lines.append("                  → doctor を再実行してから記事化してください。")
    else:
        lines.append("  健診との突合  : quality_report.json がありません（doctor 未実行）")
    lines.append("")
    glyph = {"ok": "✓", "modified": "✕", "missing": "✕", "unstamped": "▲"}
    for r in results:
        lines.append(
            f"  {glyph.get(r['status'], '·')} {r['file']:<34} "
            f"{(r.get('rows') or 0):>8,} 行  {r['status']}"
        )
    bad = [r for r in results if r["status"] != "ok"]
    lines.append("")
    if bad:
        lines.append(f"  ✕ {len(bad)} 件が不一致です（手で編集した／再生成が必要）。")
    elif q.get("stale"):
        # ファイルは無傷。ただし健診が別データ版＝「数字の品質」を保証できない状態。
        lines.append("  ▲ CSVは全て一致。ただし健診(doctor)がこのデータ版のものではありません。")
    else:
        lines.append("  ✓ すべて一致。この run_id の数字はマニフェストの条件で再現できます。")
    lines.append("─" * 78)
    return "\n".join(lines)
