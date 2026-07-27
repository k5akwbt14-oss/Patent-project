"""法人番号マスタ（国税庁 法人番号公表サイト 全件データ）の取り込みと突合。

## なぜ Web-API ではなく全件データか
国税庁は2系統を提供している。
  - Web-API      : アプリケーションID必須（申請から発行まで2週間〜1ヶ月）。
                   法人番号指定は1回10件、名称検索も逐次。**数千社の一括突合には不向き**。
  - 全件ダウンロード: ID不要。前月末時点の全件CSV＋日次差分。都道府県別/全国。
本モジュールは後者をローカルParquet索引に落として**オフラインで突合**する。
レート制限も通信も無いので、名寄せのやり直しが何度でもできる（＝精度を詰められる）。
Web-APIは「取得済みマスタの最新確認」用に後から足せる（fetch_by_number のフック）。

## 使い方
    python -m patentpipe.cli houjin-import <全件CSVまたはzip>   # 索引を作る
    python -m patentpipe.cli houjin-match                        # 対象社の候補を出す

突合結果は自動で companies.yaml に書き込まない。**候補CSVとYAML断片を出すだけ**にして、
採用は人が決める（同名法人・関連会社の取り違えは記事の誤りに直結するため）。

## 列位置について（重要）
全件CSVはヘッダ行が無く、列は位置で決まる。既定値は公表仕様の一般的な並びを置いているが、
**実ファイル取得時に「リソース定義書」で必ず検証すること**（settings.yaml の houjin.columns
で上書きできる）。検証は `houjin-import` の出力サンプル（先頭数行）を見れば足りる。
"""
from __future__ import annotations

import csv
import io
import zipfile
from dataclasses import dataclass
from pathlib import Path

import polars as pl

from .config import Settings, load_companies
from .normalize import normalize_name
from .runtime import Progress, atomic_write_parquet

# 0始まりの列位置。※実ファイルのリソース定義書で要検証（settings.yaml で上書き可）
_DEFAULT_COLUMNS = {
    "corporate_number": 1,   # 法人番号(13桁)
    "process": 2,            # 処理区分（01:新規 11:商号変更 21:登記記録の閉鎖 等）
    "update_date": 4,        # 更新年月日
    "name": 6,               # 商号又は名称
    "kind": 8,               # 法人種別
    "prefecture": 9,         # 国内所在地（都道府県）
    "city": 10,              # 国内所在地（市区町村）
    "street": 11,            # 国内所在地（丁目番地等）
    "close_date": 20,        # 登記記録の閉鎖等年月日（廃止法人の判定に使う）
}

_MASTER_COLUMNS = ["corporate_number", "name", "norm_key", "kind",
                   "prefecture", "city", "street", "close_date", "update_date"]

_CHUNK_ROWS = 200_000  # 一度にメモリへ載せる行数（全件は約500万件）


@dataclass
class Candidate:
    company_id: str
    company_name: str
    corporate_number: str
    matched_name: str
    address: str
    score: int  # 3=正規化キー完全一致 / 2=前方一致
    closed: bool


def master_path(settings: Settings) -> Path:
    return settings.ssd_work / "houjin" / "master.parquet"


def _cfg(settings: Settings) -> dict:
    return settings.raw.get("houjin", {}) or {}


def _columns(settings: Settings) -> dict[str, int]:
    cols = dict(_DEFAULT_COLUMNS)
    cols.update({k: int(v) for k, v in (_cfg(settings).get("columns", {}) or {}).items()})
    return cols


def _open_rows(path: Path, encoding: str):
    """CSV（zip可）を1行ずつ返す。全件は数百MB〜GB級なのでストリームで読む。"""
    if path.suffix.lower() == ".zip":
        with zipfile.ZipFile(path) as z:
            names = [n for n in z.namelist() if n.lower().endswith(".csv")]
            if not names:
                raise ValueError(f"zip内にCSVが見つかりません: {path}")
            with z.open(names[0]) as f:
                yield from csv.reader(io.TextIOWrapper(f, encoding=encoding, errors="replace"))
    else:
        with path.open("r", encoding=encoding, errors="replace", newline="") as f:
            yield from csv.reader(f)


def import_master(settings: Settings, source: Path | str | None = None) -> Path:
    """全件CSV/zip → 正規化キー付きのParquet索引。

    正規化キー(norm_key)は名寄せと同じ normalize_name() で作る。ここが揃っていないと
    「特許の出願人名」と「法人番号マスタの商号」が突合できない。
    """
    src = Path(source or _cfg(settings).get("master_csv", ""))
    if not src or not src.exists():
        raise FileNotFoundError(
            f"法人番号の全件データが見つかりません: {src}\n"
            "国税庁 法人番号公表サイトの「全件データダウンロード」から取得してください"
            "（アプリケーションID不要）。settings.yaml の houjin.master_csv にパスを書くか、"
            "引数で渡してください。"
        )
    encoding = str(_cfg(settings).get("encoding", "cp932"))
    cols = _columns(settings)
    need = max(cols.values()) + 1

    out = master_path(settings)
    out.parent.mkdir(parents=True, exist_ok=True)
    prog = Progress("houjin-import")

    buf: list[dict] = []
    parts: list[pl.DataFrame] = []
    skipped = 0

    def flush() -> None:
        if buf:
            parts.append(pl.DataFrame(buf, schema={c: pl.Utf8 for c in _MASTER_COLUMNS}))
            buf.clear()

    for row in _open_rows(src, encoding):
        if len(row) < need:
            skipped += 1  # 見出し行や壊れた行は飛ばす
            continue
        name = (row[cols["name"]] or "").strip()
        number = (row[cols["corporate_number"]] or "").strip()
        if not name or len(number) != 13 or not number.isdigit():
            skipped += 1
            continue
        buf.append({
            "corporate_number": number,
            "name": name,
            "norm_key": normalize_name(name),
            "kind": row[cols["kind"]].strip(),
            "prefecture": row[cols["prefecture"]].strip(),
            "city": row[cols["city"]].strip(),
            "street": row[cols["street"]].strip(),
            "close_date": row[cols["close_date"]].strip(),
            "update_date": row[cols["update_date"]].strip(),
        })
        if len(buf) >= _CHUNK_ROWS:
            flush()
            prog.update(units=1, rows=_CHUNK_ROWS)
    flush()
    prog.done()

    if not parts:
        raise ValueError(
            f"取り込める行がありませんでした（skip {skipped} 行）。"
            "列位置(settings.yaml houjin.columns)がリソース定義書と合っているか確認してください。"
        )
    master = pl.concat(parts, how="vertical")
    atomic_write_parquet(master, out)
    print(f"[houjin] {master.height:,} 法人を索引化 / スキップ {skipped:,} 行 -> {out}")
    print(f"[houjin] 先頭サンプル（列位置の検証用）: {master.head(2).to_dicts()}")
    return out


def load_master(settings: Settings) -> pl.LazyFrame:
    p = master_path(settings)
    if not p.exists():
        raise FileNotFoundError(
            f"法人番号索引がありません: {p}。先に `houjin-import` を実行してください。"
        )
    return pl.scan_parquet(p)


def match_companies(settings: Settings, limit_per_company: int = 5) -> list[Candidate]:
    """companies.yaml の対象社について、法人番号の候補を返す。

    完全一致（正規化キー）を最優先、無ければ前方一致。**自動採用はしない**。
    同名法人・関連会社が並ぶのが普通なので、所在地と法人種別を添えて人に選ばせる。
    """
    master = load_master(settings)
    out: list[Candidate] = []
    for c in load_companies():
        keys = [normalize_name(n) for n in [c.name, *c.aliases]]
        keys = [k for k in keys if k]
        if not keys:
            continue
        exact = master.filter(pl.col("norm_key").is_in(keys)).collect()
        hits = exact.with_columns(pl.lit(3).alias("score"))
        if hits.height == 0:
            head = keys[0]
            hits = (
                master.filter(pl.col("norm_key").str.starts_with(head)).collect()
                .with_columns(pl.lit(2).alias("score"))
            )
        for r in hits.head(limit_per_company).to_dicts():
            out.append(Candidate(
                company_id=c.company_id,
                company_name=c.name,
                corporate_number=r["corporate_number"],
                matched_name=r["name"],
                address=f"{r['prefecture']}{r['city']}{r['street']}".strip(),
                score=int(r["score"]),
                closed=bool(r.get("close_date")),
            ))
    return out


def lookup_corporate_number(name: str, settings: Settings | None = None) -> str | None:
    """社名から法人番号を1つだけ返す（完全一致かつ候補が1件のときのみ）。

    曖昧なら None。ここで無理に1つ選ぶと、別法人の番号がURLに焼き付いて
    後から直せなくなる（/relationship/<法人番号A>-<法人番号B> がページの識別子のため）。
    """
    settings = settings or Settings.load()
    try:
        master = load_master(settings)
    except FileNotFoundError:
        return None
    key = normalize_name(name)
    if not key:
        return None
    hits = master.filter(pl.col("norm_key") == key).collect()
    live = hits.filter(pl.col("close_date").is_null() | (pl.col("close_date") == ""))
    use = live if live.height else hits
    return use.get_column("corporate_number")[0] if use.height == 1 else None


def to_yaml_snippet(cands: list[Candidate]) -> str:
    """companies.yaml に貼れる形の断片を作る（採用は人が判断する）。"""
    lines = ["# houjin-match の結果。内容を確認のうえ companies.yaml へ反映してください。"]
    by_company: dict[str, list[Candidate]] = {}
    for c in cands:
        by_company.setdefault(c.company_id, []).append(c)
    for cid, rows in by_company.items():
        best = rows[0]
        lines.append(f"# {best.company_name}")
        if len(rows) > 1:
            lines.append(f"#   ※候補が {len(rows)} 件あります。所在地で確認してください。")
        for r in rows:
            mark = "" if r is best else "# "
            note = " （閉鎖済み）" if r.closed else ""
            lines.append(f"{mark}  corporate_number: \"{r.corporate_number}\"  "
                         f"# {r.matched_name} / {r.address}{note}")
    return "\n".join(lines)
