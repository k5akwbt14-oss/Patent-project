"""マスター構築（P4）。整理標準化ISO → 正規化Parquet。

## なぜ既存の extract を使わないか
`extract._upsert_frame()` はパーティションへ書くたびに `pl.read_parquet()` で
**そのパーティションを丸ごと読み直す**。これは実データでは完走しない:

  週次イメージは「その週に更新のあったレコード」の寄せ集めなので、
  1データファイル（約1,000件）の出願年が20〜30年に散る。
  83,000チャンク × 平均20パーティション ＝ **約166万回のパーティション全書き換え**。
  しかもパーティションは育つので、後になるほど1回が重くなる。

## 二段構えにする
    第1段 取込 : パース結果を**追記専用**の断片Parquetへ流す。読み返さない
    第2段 統合 : 全イメージ読了後、**年ごとに1回だけ** sort-merge で重複解決

書き込み回数が「チャンク×年」から「年×テーブル」に落ちる（166万回 → 数百回）。

## 重複解決の考え方
同じ出願が複数の週次イメージに現れる（更新のたびに再収録される）。
**新しいイメージの内容が正**なので、イメージの発行日で並べて最後を採る。
発行日はファイル名に入っている（例 `P2003-25(01-01)20040317-XML.ISO` → 20040317）。

## 運用前提
数時間〜十数時間の夜間バッチ。途中で電源が落ちても続きから走ること、
壊れたイメージ1本で全体が止まらないこと、メモリ8GBに収まることを満たす。
"""
from __future__ import annotations

import json
import re
import shutil
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Iterator

import polars as pl

from . import schema as sch
from .config import Settings, load_field_map
from .iso_reader import iter_images
from .parsers.seiri_iso import SeiriIsoParser, SeiriRecord

# イメージ名から発行日を取る（P2003-25(01-01)20040317-XML.ISO → 20040317）
IMAGE_DATE = re.compile(r"(\d{8})(?:-XML)?\.(?:ISO|BIN)$", re.I)

# 断片の追跡用（どのイメージ由来か）。マスターには残さない
COL_IMAGE = "_image"

# USB HDDの一過性I/Oエラーに対する再試行（実測: 2026-08-14に86件のEvent ID 51）
IO_RETRIES = 3
IO_RETRY_WAIT = 20   # 秒

# 1テーブルあたり何行たまったら断片を書き出すか。
# 大きくすると断片が減って統合が速くなるが、メモリを食う。8GB機の妥協点
FLUSH_ROWS = 200_000


def image_date_of(path: Path) -> str:
    m = IMAGE_DATE.search(path.name)
    return m.group(1) if m else "00000000"


def staging_dir(settings: Settings) -> Path:
    return settings.ssd_work / "staging"


def manifest_path(settings: Settings) -> Path:
    return settings.ssd_work / "logs" / "build_manifest.json"


# ---------------------------------------------------------------------------
# レコード → 正規化テーブルの行
# ---------------------------------------------------------------------------

# 出願番号は YYYY + 6桁（実測: 1973032882 / 1980127438 / 1989101362）。
# 日付が無いマスタ（cdocm には出願日そのものが無い）でも、ここから年を取れる。
APP_NUMBER_YEAR = re.compile(r"^(\d{4})\d{6}$")

# 出願年として妥当な範囲。範囲外は壊れた値とみなして unknown に落とす
YEAR_MIN, YEAR_MAX = 1885, 2100


def _year_from_app_number(app: str | None) -> int | None:
    if not app:
        return None
    m = APP_NUMBER_YEAR.match(app.strip())
    if not m:
        return None
    y = int(m.group(1))
    return y if YEAR_MIN <= y <= YEAR_MAX else None


def _year(value, app: str | None = None) -> int | None:
    """出願年。日付が無ければ出願番号から補う。

    ★これが無いと **cdocm（引用）は出願日を持たない**ので全行が `year=unknown` に落ち、
      19年分の引用が1パーティションに集まって統合が破裂する。
    """
    if value is not None:
        y = getattr(value, "year", None)
        if y is not None and YEAR_MIN <= y <= YEAR_MAX:
            return y
    return _year_from_app_number(app)


def seiri_to_rows(rec: SeiriRecord, image_date: str, image: str) -> dict[str, list[dict]]:
    """1レコードを、正規化テーブルごとの行に振り分ける。

    出願番号が無いレコードは**捨てる**。全テーブル共通のキーなので、
    これが無いと後で誰にも紐づけられない（件数だけ増えて使えない行になる）。
    """
    app = rec.fields.get("application_number")
    if not app:
        # ★ルート直下のIPC遡及再分類は**公報番号でキーされていて出願番号が無い**。
        #   捨てずに別置きし、あとで applications の公報番号で出願に解決する
        pub = rec.fields.get("publication_number")
        if rec.master == "(root)" and pub and rec.ipc:
            return {"publication_classifications": [{
                "publication_number": pub,
                "publication_kind": rec.fields.get("publication_kind"),
                "scheme": "ipc",
                "code": code, "kind": kind, "is_primary": primary,
                "source": f"seiri:{rec.master}",
                "ingested_at": f"{image_date[:4]}-{image_date[4:6]}-{image_date[6:]}",
                COL_IMAGE: image,
            } for code, kind, primary in rec.ipc]}
        return {}

    # ★law を既定値で埋めない。JPの出願番号は四法をまたいで衝突しうるので、
    #   実用新案を「1（特許）」として入れると主キーが当たって**本物の特許を上書きする**
    law = (rec.fields.get("law") or "").strip()
    if not law:
        return {}
    year = _year(rec.fields.get("application_date"), app)
    # ★勝ち負けの鍵は `ingested_at`（schema が最初から持っている列）。
    #   内部列で持つと本体に残せず、2回目以降の統合で「どちらが新しいか」を
    #   判断できなくなる。イメージの発行日をそのまま入れる
    common = {
        "application_number": app,
        "application_year": year,
        "law_cd": law,
        "ingested_at": f"{image_date[:4]}-{image_date[4:6]}-{image_date[6:]}",
        COL_IMAGE: image,
    }
    src = f"seiri:{rec.master}"
    out: dict[str, list[dict]] = {}

    def add(table: str, row: dict) -> None:
        out.setdefault(table, []).append(row)

    if rec.master == "appm":
        add("applications", {
            **common,
            "application_date": rec.fields.get("application_date"),
            "publication_number": rec.fields.get("publication_number"),
            "publication_date": rec.fields.get("publication_date"),
            "registration_number": rec.fields.get("registration_number"),
            "registration_date": rec.fields.get("registration_date"),
            "invention_title": rec.fields.get("invention_title"),
            "kind_of_application": rec.fields.get("kind_of_application"),
            "claim_count": _int(rec.fields.get("claim_count")),
            "claim_count_registered": _int(rec.fields.get("claim_count_registered")),
            "parent_application_number": None,
            "is_divisional": None,
            "final_disposition": rec.fields.get("final_disposition"),
            "examination_decision": rec.fields.get("examination_decision"),
            "final_disposition_date": _date(rec.fields.get("final_disposition_date")),
            "kind_of_examination": rec.fields.get("kind_of_examination"),
            "request_for_examination_number": rec.fields.get("request_for_examination_number"),
            "examiner_code": rec.fields.get("examiner_code"),
            "designated_states": rec.designated_states or None,
            "attributes": {"keys": list(rec.extras),
                           "values": list(rec.extras.values())},
            "profile": rec.profile,
            "source": src,
        })
        for i, a in enumerate(rec.applicants, 1):
            add("applicants", {
                **common, "seq": i,
                "applicant_id": a.get("id"), "applicant_name": a.get("name"),
                "applicant_name_norm": None, "is_representative": i == 1,
                "profile": rec.profile, "source": src,
            })
        for i, a in enumerate(rec.agents, 1):
            add("agents", {
                **common, "seq": i,
                "agent_id": a.get("id"), "agent_name": a.get("name"),
                "agent_kind": None, "profile": rec.profile, "source": src,
            })
        for i, a in enumerate(rec.inventors, 1):
            add("inventors", {
                **common, "seq": i,
                "inventor_name": a.get("name"), "inventor_addr": a.get("address"),
                "profile": rec.profile, "source": src,
            })
        # 経過情報。同じ (日付, コード, 方向) が重複しうるので、ここで一意にしておく
        # （統合時の主キーと同じ組み合わせ。重複したまま流すと断片が無駄に膨らむ）
        seen_events: set[tuple[str, str, str]] = set()
        for ev in rec.events:
            d = _date(ev.get("date"))
            key = (str(d), ev.get("code", ""), ev.get("direction", ""))
            if key in seen_events:
                continue
            seen_events.add(key)
            attrs = ev.get("attributes") or {}
            add("progress_events", {
                **common,
                "event_date": d,
                "event_code": ev.get("code"),
                "direction": ev.get("direction"),
                "document_number": None,
                # 列挙せずに丸ごと持つ（keys/values の2配列。Parquetでよく縮む）
                "attributes": {"keys": list(attrs), "values": list(attrs.values())},
                "source": src,
            })
        for i, p in enumerate(rec.priorities, 1):
            add("priorities", {
                **common, "seq": i, "priority_kind": "paris",
                "priority_country": p.get("country"),
                "priority_number": p.get("number"),
                "priority_date": _date(p.get("date")),
                "profile": rec.profile, "source": src,
            })

    elif rec.master == "appealm":
        appeal_no = rec.fields.get("appeal_number")
        add("appeals", {
            **common,
            "appeal_number": appeal_no,
            "appeal_type": rec.fields.get("kind_of_appeal"),
            "kind_of_instance": rec.fields.get("kind_of_instance"),
            "request_date": _date(rec.fields.get("appeal_date")),
            "result": rec.fields.get("result"),
            "result_date": _date(rec.fields.get("result_date")),
            "attributes": {"keys": list(rec.extras),
                           "values": list(rec.extras.values())},
            "source": src,
        })
        # ★当事者。無効審判の請求人＝その特許を潰しに来た会社
        for pt in rec.parties:
            add("appeal_parties", {
                **common,
                "appeal_number": appeal_no,
                "role": pt.get("role"),
                "seq": _int(pt.get("seq")) or 1,
                "party_id": pt.get("id"),
                "party_name": pt.get("name"),
                "party_addr": pt.get("address"),
                "source": src,
            })

    elif rec.master == "registrm":
        # 権利者は「いま誰が持っているか」。出願人とは別テーブル
        for i, h in enumerate(rec.applicants, 1):
            add("right_persons", {
                **common, "registration_number": rec.fields.get("registration_number"),
                "seq": i, "right_person_id": h.get("id"),
                "right_person_name": h.get("name"), "share": None, "source": src,
            })

    elif rec.master in ("ipcm", "(root)"):
        # IPC第8版への遡及再分類。案件そのものは他マスタが入れるので、
        # ここは分類だけを足す（下の共通処理が rec.ipc を classifications に流す）
        pass

    elif rec.master == "cdocm":
        for c in rec.citations:
            add("citations", {
                **common,
                "cited_doc_number": c.get("document"),
                "citation_type": c.get("citation_type"),
                "cited_kind": "patent",
                "drafted_date": _date(c.get("drafted_date")),
                "source": src,
            })

    for ft in rec.fterms:
        add("classifications", {
            **common, "scheme": "fterm", "code": ft, "kind": "search",
            "is_primary": False, "version": None,
            "profile": rec.profile, "source": src,
        })

    for code, kind, primary in rec.ipc:
        add("classifications", {
            **common, "scheme": "ipc", "code": code, "kind": kind,
            "is_primary": primary, "version": None,
            "profile": rec.profile, "source": src,
        })

    return out


def _int(v) -> int | None:
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        return None


def _date(v):
    from .parsers.seiri_iso import parse_yyyymmdd
    return parse_yyyymmdd(v) if isinstance(v, str) else v


# ---------------------------------------------------------------------------
# 第1段: 取込（追記専用）
# ---------------------------------------------------------------------------

@dataclass
class Buffer:
    """テーブルごとの行をためて、たまったら断片Parquetへ吐く。

    **読み返しは一切しない。** ここで読み返す設計にすると166万回問題が再発する。
    """

    settings: Settings
    image: str
    rows: dict[str, list[dict]] = field(default_factory=dict)
    written: dict[str, int] = field(default_factory=dict)
    _seq: int = 0

    def add(self, batch: dict[str, list[dict]]) -> None:
        for table, rows in batch.items():
            buf = self.rows.setdefault(table, [])
            buf.extend(rows)
            if len(buf) >= FLUSH_ROWS:
                self._flush_table(table)

    def _flush_table(self, table: str) -> None:
        rows = self.rows.get(table)
        if not rows:
            return
        self._seq += 1
        if table.startswith("_"):
            # スキーマ外の一時置き場（公報番号キーの再分類など）。
            # 出願年が決まらないので年で分けず、そのまま置く
            d = staging_dir(self.settings) / table
            d.mkdir(parents=True, exist_ok=True)
            pl.DataFrame(rows, infer_schema_length=None).write_parquet(
                d / f"{self.image}__{self._seq:04d}.parquet", compression="zstd")
            self.written[table] = self.written.get(table, 0) + len(rows)
            self.rows[table] = []
            return
        tbl = sch.get(table)
        want = {c.name: c.dtype for c in tbl.columns}
        df = pl.DataFrame(rows, infer_schema_length=None)
        # 定義に無い内部列は残す（統合で使う）。定義列は型を固定する
        for name, dtype in want.items():
            if name not in df.columns:
                df = df.with_columns(pl.lit(None, dtype=dtype).alias(name))
            else:
                df = df.with_columns(pl.col(name).cast(dtype, strict=False))
        df = df.select([*want, COL_IMAGE])

        if not tbl.partition_by:
            # 出願年に紐づかないテーブル（公報キーの分類など）は分けずに置く
            d = staging_dir(self.settings) / table / "year=all"
            d.mkdir(parents=True, exist_ok=True)
            df.write_parquet(d / f"{self.image}__{self._seq:04d}.parquet",
                             compression="zstd")
            self.written[table] = self.written.get(table, 0) + len(rows)
            self.rows[table] = []
            return

        # 年ごとに分けて置く（統合が年単位で回るので、ここで分けておくと読む量が減る）
        for (year,), part in df.group_by(["application_year"]):
            y = "unknown" if year is None else str(year)
            d = staging_dir(self.settings) / table / f"year={y}"
            d.mkdir(parents=True, exist_ok=True)
            part.write_parquet(d / f"{self.image}__{self._seq:04d}.parquet",
                               compression="zstd")
        self.written[table] = self.written.get(table, 0) + len(rows)
        self.rows[table] = []

    def flush_all(self) -> dict[str, int]:
        for table in list(self.rows):
            self._flush_table(table)
        return dict(self.written)


def ingest_image(
    settings: Settings, parser: SeiriIsoParser, iso_path: Path, masters: Iterable[str]
) -> dict[str, int]:
    """1イメージを読んで断片へ流す。戻り値はテーブル別の行数。"""
    image = iso_path.stem
    idate = image_date_of(iso_path)

    # ★このイメージの古い断片を先に消す。
    #   前回失敗したイメージは、途中まで書いた断片を staging に残したまま
    #   manifest に failed と記録される。そのまま統合すると
    #   **中途半端な取込結果が本体に入る**。再挑戦時は必ず作り直す
    stale = list(staging_dir(settings).rglob(f"{image}__*.parquet"))
    for f in stale:
        f.unlink(missing_ok=True)

    # ★USB HDDは一過性のI/Oエラーを起こす。
    #   2026-08-14の通し実行では、開始2分後に D: が Event ID 51 を86件出し、
    #   そのとき処理中だった**4イメージだけ**が落ちた（残り1,075本は15時間無事）。
    #   数秒待って開き直せば通る種類の障害なので、ここで数回粘る。
    #   実体は Start-Process で独立起動しているので、待っても他を止めない。
    last_io: OSError | None = None
    for attempt in range(1, IO_RETRIES + 1):
        # 再試行のたびにバッファを作り直す。前回の書きかけを引き継がないため
        buf = Buffer(settings=settings, image=image)
        try:
            return _ingest_once(settings, parser, iso_path, masters, buf, idate, image)
        except OSError as e:
            last_io = e
            if attempt < IO_RETRIES:
                print(f"[build] I/Oエラー（{attempt}/{IO_RETRIES}回目、{IO_RETRY_WAIT}秒待って再試行）"
                      f": {iso_path.name} — {e}", flush=True)
                time.sleep(IO_RETRY_WAIT)
                for f in staging_dir(settings).rglob(f"{image}__*.parquet"):
                    f.unlink(missing_ok=True)
    raise last_io  # type: ignore[misc]


def _ingest_once(settings: Settings, parser, iso_path: Path, masters,
                 buf: "Buffer", idate: str, image: str) -> dict[str, int]:
    """1イメージを1回読み切る（再試行は呼び出し側が管理する）。"""

    total_seen = 0
    present: list[str] = []
    for master in masters:
        try:
            parser.profiles_for(master)
        except KeyError:
            continue  # そのマスタの設定が無い（＝まだ対応していない）
        seen = produced = 0
        for rec in parser.iter_records(iso_path, master):
            seen += 1
            rows = seiri_to_rows(rec, idate, image)
            if rows:
                produced += 1
                buf.add(rows)
        # ★レコードは読めたのに1行も作れなかった＝そのマスタの振り分けが未実装か、
        #   出願番号・法コードの取り出しに失敗している。黙って status=ok にすると
        #   数百GBを読んで何も残らないまま「成功」になる
        if seen and not produced:
            raise ValueError(
                f"{iso_path.name}/{master}: {seen:,}レコード読めたが1行も作れなかった。"
                "seiri_to_rows にそのマスタの振り分けが無いか、"
                "出願番号/法コードの取り出しに失敗している"
            )
        total_seen += seen
        if seen:
            present.append(master)

    # ★1レコードも読めなかったイメージを status=ok にしない。
    #   実測: 2005年以降のSGMLイメージ492本は **appealm しか入っていない**。
    #   `--masters appm,...` で回すと当然0件になるが、ok で台帳に残ると
    #   後から appealm を足したときに**黙ってスキップされ、永久に欠ける**。
    #   `P2005-99*.BIN` 6本（データがルート直下）も同じ経路で落ちる。
    if total_seen == 0:
        raise NoRecordsInImage(
            f"{iso_path.name}: 指定マスタ({','.join(masters)})のレコードが0件。"
            "このイメージが持たないマスタを指定したか、"
            "データが /patent/<master>/ の外に置かれている"
        )
    return buf.flush_all()


class NoRecordsInImage(ValueError):
    """指定マスタのレコードが1件も無かった。

    **取込済みとして台帳に残さない**ためのもの。ok にしてしまうと、
    後からマスタを足したときに再訪されず、そのイメージが永久に欠ける。
    """


def _ingest_worker(args: tuple) -> tuple[str, dict | None, str | None]:
    """別プロセスで1イメージを取り込む。

    プロセス並列にするのは、パースがCPU律速で GIL に阻まれるため
    （実測: 17.5MB/s のうち抽出処理が37%、残りが lxml のパース）。
    設定とパーサはプロセスごとに組み直す（pickle できないものを渡さない）。
    """
    ssd_work, iso_str, masters = args
    import dataclasses

    settings = dataclasses.replace(Settings.load(), ssd_work=Path(ssd_work))
    parser = SeiriIsoParser(load_field_map())
    iso = Path(iso_str)
    try:
        return iso.stem, ingest_image(settings, parser, iso, masters), None
    except Exception as e:  # noqa: BLE001 - 1本の破損で夜間バッチを止めない
        return iso.stem, None, repr(e)


# ---------------------------------------------------------------------------
# 第2段: 統合（年ごとに1回だけ）
# ---------------------------------------------------------------------------

def staged_years(settings: Settings, table: str) -> list[str]:
    """`year=YYYY` 形式のパーティションだけを返す。

    ★staging には中間作業用のディレクトリも同居する
      （`_std/aa` `_std/ae` など。`biblog` の記事別振り分け）。
      `year=` の付かない名前を年として切り出そうとして
      `list index out of range` で統合が丸ごと止まった。
    """
    d = staging_dir(settings) / table
    if not d.exists():
        return []
    return sorted(p.name.split("=", 1)[1] for p in d.iterdir()
                  if p.is_dir() and p.name.startswith("year="))


def _aligned(lf: pl.LazyFrame, table: str, cols: list[str]) -> pl.LazyFrame:
    """欲しい列だけを、**無い列はNullで補って**取り出す。

    ★スキーマに列を足すと、それ以前に書いた断片・本体パーティションには
      その列が無い。素の `.select(cols)` は `ColumnNotFoundError` で落ちるので、
      **列を1本足すだけで539,053,911行の作り直し**になってしまう。
      実際 `examination_decision` を足した時に統合が全部落ちた。
      追記運用では「古い断片と新しいスキーマが混ざる」のが普通の状態なので、
      ここで吸収する（型はスキーマの宣言に合わせる）。
    """
    have = set(lf.collect_schema().names())
    missing = [c for c in cols if c not in have]
    if missing:
        types = {c.name: c.dtype for c in sch.get(table).columns}
        lf = lf.with_columns(
            [pl.lit(None, dtype=types.get(c, pl.Utf8)).alias(c) for c in missing]
        )
    return lf.select(cols)


def merge_table_year(settings: Settings, table: str, year: str) -> int:
    """断片をまとめ、主キーで重複解決して本体パーティションを書く。

    **同じ出願が複数の週次イメージに現れる**（更新のたびに再収録される）。
    イメージの発行日（`ingested_at`）で並べて最後を採る＝新しい内容が勝つ。

    ★**既存の本体パーティションも入力に含める。**
      含めないと、2回目以降の実行（失敗イメージの再挑戦や、後から
      イメージを足したとき）に、新しい断片の内容だけで本体を上書きしてしまい、
      前回取り込んだぶんが**丸ごと消える**。追記運用では致命的。
    """
    tbl = sch.get(table)
    cols = [c.name for c in tbl.columns]
    src = staging_dir(settings) / table / f"year={year}"
    frames: list[pl.LazyFrame] = []

    read_cols = [*cols, COL_IMAGE]
    if any(src.glob("*.parquet")):
        frames.append(_aligned(pl.scan_parquet(src / "*.parquet"), table, read_cols))

    out_dir = sch.table_dir(settings.ssd_work, table) / f"application_year={year}"
    existing = out_dir / "data.parquet"
    if existing.exists():
        # 既に本体になっている行は「最も古い世代」として扱う。
        # 本体に _image は残していないので、同点時に断片側が勝つよう空文字を置く
        frames.append(_aligned(pl.scan_parquet(existing), table, cols)
                      .with_columns(pl.lit("").alias(COL_IMAGE)))

    if not frames:
        return 0

    keys = [k for k in tbl.primary_key if k in set(cols)]
    lf = pl.concat(frames, how="vertical_relaxed")

    # ★勝ち負けは (ingested_at, _image) で決める。
    #   実測: 563日ある発行日のうち **511日は同日に複数イメージがある**（最大30枚組）。
    #   ingested_at だけでは同点だらけで、どれが残るかが実行ごとに変わる。
    #   `sort().unique(keep="last")` は非ストリーミングかつ順序保証も弱いので、
    #   **キーごとの max-by** に書き換える（ストリーミングで走り、結果が決定的）。
    order = [pl.col("ingested_at"), pl.col(COL_IMAGE)]

    if tbl.replace_by_application:
        # ★整理標準化の各レコードは「その出願の完全なスナップショット」。
        #   主キーごとに新しい方を残すだけだと、**新しいイメージで消えた行が残り続ける**
        #   （共同出願人が3→2に訂正されても3人目が永久に残る）。
        #   出願単位で勝者を決め、その世代の行だけを採る
        app_keys = [k for k in ("law_cd", "application_number") if k in set(cols)]
        winner = lf.group_by(app_keys).agg(
            pl.max_horizontal(pl.col("ingested_at")).max().alias("_win_at"),
            pl.col(COL_IMAGE).sort_by(order).last().alias("_win_image"),
        )
        lf = (
            lf.join(winner, on=app_keys, how="inner")
            .filter((pl.col("ingested_at") == pl.col("_win_at"))
                    & (pl.col(COL_IMAGE) == pl.col("_win_image")))
            .drop("_win_at", "_win_image")
        )

    merged_lf = lf.group_by(keys).agg(
        [pl.col(c).sort_by(order).last() for c in cols if c not in keys]
    ).select(cols)

    out_dir.mkdir(parents=True, exist_ok=True)
    tmp = out_dir / "data.parquet.tmp"
    # sink_parquet でストリーミング書き出し。collect() だと重複解決**前**の
    # 年パーティション全体（数千万行規模）をメモリに載せることになり、
    # 15.4GB機では十数時間かけた取込のあとに落ちる
    try:
        merged_lf.sink_parquet(tmp, compression="zstd")
    except Exception:
        # ストリーミングで書けない構成のときだけ従来経路に落ちる
        merged_lf.collect().write_parquet(tmp, compression="zstd")
    tmp.replace(existing)  # 途中で落ちても壊れた本体を残さない
    return pl.scan_parquet(existing).select(pl.len()).collect().item()


# ---------------------------------------------------------------------------
# 台帳
# ---------------------------------------------------------------------------

def load_manifest(settings: Settings) -> dict:
    p = manifest_path(settings)
    if not p.exists():
        return {"images": {}, "merged": {}}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"images": {}, "merged": {}}


def save_manifest(settings: Settings, manifest: dict) -> None:
    p = manifest_path(settings)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(p)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ---------------------------------------------------------------------------
# 通し実行
# ---------------------------------------------------------------------------

def build(
    settings: Settings,
    root: str | Path,
    masters: Iterable[str] = ("appm",),
    limit: int = 0,
    merge: bool = True,
    keep_staging: bool = False,
    workers: int = 1,
) -> dict:
    """取込→統合を通しで実行する。

    `limit` を与えると先頭N本だけ（小規模検証用）。
    途中で落ちても、台帳に載っているイメージは次回スキップする。

    `workers` > 1 でイメージ単位のプロセス並列。**HDDの読み出しが律速**なので、
    上げすぎるとシークが増えて逆に遅くなる（3〜4が目安）。
    """
    masters = list(masters)
    parser = SeiriIsoParser(load_field_map())
    manifest = load_manifest(settings)
    manifest.setdefault("images", {})
    manifest.setdefault("merged", {})

    images = list(iter_images(root))
    if limit:
        images = images[:limit]
    # 取込済み（ok）は飛ばす。failed は再挑戦する（一時的なI/O不調で落ちた分を拾う）
    done_ok = {k for k, v in manifest["images"].items() if v.get("status") == "ok"}
    todo = [p for p in images if p.stem not in done_ok]

    print(f"[build] イメージ {len(images)} 本 / 取込済み {len(images) - len(todo)} / "
          f"残り {len(todo)}  masters={','.join(masters)}", flush=True)

    t0 = time.time()
    total_rows = 0
    failed = 0

    def _record(stem: str, written: dict | None, err: str | None, secs: float) -> int:
        nonlocal total_rows, failed
        if err is None and written is not None:
            n = sum(written.values())
            total_rows += n
            manifest["images"][stem] = {
                "status": "ok", "rows": n, "tables": written,
                "at": _now(), "seconds": round(secs, 1),
            }
            return n
        failed += 1
        manifest["images"][stem] = {"status": "failed", "error": err, "at": _now()}
        print(f"[build] ✕ {stem}: {err}", flush=True)
        return 0

    def _progress(done: int) -> None:
        el = time.time() - t0
        eta = el / done * (len(todo) - done) if done else 0
        print(f"  {done}/{len(todo)}  累計 {total_rows:,}行  "
              f"{el / 60:,.1f}分経過  残り約 {eta / 60:,.0f}分", flush=True)

    if workers > 1 and todo:
        # ★HDDからの読み出しが律速。並列を上げすぎるとシークが増えて逆に遅くなる。
        #   3〜4が目安（`docs/MASTER_PLAN.md` P4）。
        from concurrent.futures import ProcessPoolExecutor

        args = [(str(settings.ssd_work), str(p), masters) for p in todo]
        with ProcessPoolExecutor(max_workers=workers) as pool:
            for i, (stem, written, err) in enumerate(
                    pool.map(_ingest_worker, args), 1):
                _record(stem, written, err, 0.0)
                save_manifest(settings, manifest)  # 1本ごとに確定（電源断に備える）
                _progress(i)
    else:
        for i, iso in enumerate(todo, 1):
            t_img = time.time()
            try:
                written = ingest_image(settings, parser, iso, masters)
                err = None
            except Exception as e:  # noqa: BLE001 - 1本の破損で夜間バッチを止めない
                written, err = None, repr(e)
            _record(iso.stem, written, err, time.time() - t_img)
            save_manifest(settings, manifest)
            _progress(i)

    result = {"images": len(todo), "failed": failed, "rows": total_rows, "merged": {}}
    if not merge:
        return result

    print("[build] 統合（年ごとに1回）", flush=True)
    for table in sorted({t for t in _staged_tables(settings)}):
        for year in staged_years(settings, table):
            n = merge_table_year(settings, table, year)
            result["merged"][f"{table}/{year}"] = n
            manifest["merged"][f"{table}/{year}"] = {"rows": n, "at": _now()}
        print(f"  {table}: {sum(v for k, v in result['merged'].items() if k.startswith(table + '/')):,}行",
              flush=True)
    save_manifest(settings, manifest)

    if not keep_staging:
        shutil.rmtree(staging_dir(settings), ignore_errors=True)
    return result


def _staged_tables(settings: Settings) -> Iterator[str]:
    """統合対象のテーブル名。**先頭が `_` のものは作業用なので除く。**

    `_std`（biblog の記事別中間データ）や `_std_tmp` を
    テーブルとして扱うと `schema.get()` で落ちる。
    """
    d = staging_dir(settings)
    if d.exists():
        for p in d.iterdir():
            if p.is_dir() and not p.name.startswith("_"):
                yield p.name
