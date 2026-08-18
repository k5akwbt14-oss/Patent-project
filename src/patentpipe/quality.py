"""データ健診（doctor）: 実データを流す前後に最初に叩く診断コマンドの本体。

なぜ必要か:
  数字を売る以上、「この数字は信用できるか」に自分で答えられなければならない。
  実データ（特許庁バルク）は必ず汚れており、欠損・重複・日付矛盾・名寄せ漏れは
  **静かに**指標を歪める。グラフになってから気づくのでは遅い。

診断する4つ:
  ① データ概要   件数・年範囲・ソース内訳・取込台帳（いつ・何を取り込んだか）
  ② 欠損        列ごとの欠損率。閾値超えは警告/要対応
  ③ 整合性      出願番号の重複、日付の前後関係、期間外の年、未来日
  ④ 名寄せ      対象社ごとのヒット件数・表記ゆれ数、**誤マッチ候補**、
                 alias 追加候補（惜しい未マッチ）、未マッチ出願人ランキング
  ⑤ 分野判定    fields.yaml の各分野のヒット件数と未分類率

出力:
  - コンソール（人間が読む。次に打つコマンドまで提示する）
  - output/quality_report.json（監査用。実行時刻・データ出所・全チェック結果）
    ※ data_source は synthetic / jpo_bulk を必ず刻む。合成データの数字が
      そのまま記事や公開物に流れるのを、後段が機械的に弾けるようにするため。

閾値は config/settings.yaml の `quality:` で上書きできる（既定は _DEFAULT_THRESHOLDS）。
"""
from __future__ import annotations

import difflib
import json
from dataclasses import dataclass, field as dc_field
from datetime import date, datetime, timezone
from pathlib import Path

import polars as pl

from .config import Settings, load_companies, load_fields, period_label
from .extract import canonical_dir, load_canonical_lazy, load_manifest
from .normalize import CompanyMatcher, normalize_name

# 状態。表示順の優先度も兼ねる（FAIL > WARN > OK > INFO）
OK, WARN, FAIL, INFO = "OK", "WARN", "FAIL", "INFO"

_GLYPH = {OK: "✓", WARN: "▲", FAIL: "✕", INFO: "·"}
_JP = {OK: "良好", WARN: "注意", FAIL: "要対応", INFO: "情報"}

_DEFAULT_THRESHOLDS = {
    # 欠損率（0〜1）: warn を超えたら注意、fail を超えたら要対応
    "missing_application_date": {"warn": 0.005, "fail": 0.05},
    "missing_applicant_names": {"warn": 0.01, "fail": 0.10},
    "missing_ipc": {"warn": 0.05, "fail": 0.20},
    # 整合性
    "date_order_violation": {"warn": 0.001, "fail": 0.01},
    "duplicate_application_number": {"warn": 0.0, "fail": 0.001},
    "out_of_period": {"warn": 0.0, "fail": 0.05},
    # 分野未分類率（分野軸で記事を書く以上、高すぎると事業別が成立しない）
    "field_unclassified": {"warn": 0.40, "fail": 0.70},
}

_ALIAS_SIMILARITY = 0.62  # alias候補として拾う正規化キーの類似度
_TOP_N = 15


@dataclass
class Check:
    """1つの診断項目。value は人間向けの短い値、hint は次の一手。"""

    key: str
    label: str
    status: str
    value: str
    hint: str = ""


@dataclass
class Report:
    generated_at: str
    data_source: str            # synthetic | jpo_bulk
    dataset_version: str = ""   # 正準データの版（run_manifest.json と突合するキー）
    sections: list[tuple[str, list[Check]]] = dc_field(default_factory=list)
    tables: dict[str, list[dict]] = dc_field(default_factory=dict)  # JSON向け明細
    meta: dict = dc_field(default_factory=dict)

    def add(self, section: str, check: Check) -> None:
        for title, checks in self.sections:
            if title == section:
                checks.append(check)
                return
        self.sections.append((section, [check]))

    @property
    def worst(self) -> str:
        seen = {c.status for _, checks in self.sections for c in checks}
        for s in (FAIL, WARN, OK):
            if s in seen:
                return s
        return INFO


# --- 補助 -----------------------------------------------------------------

def _thresholds(settings: Settings) -> dict:
    th = dict(_DEFAULT_THRESHOLDS)
    for k, v in (settings.raw.get("quality", {}) or {}).items():
        if k in th and isinstance(v, dict):
            th[k] = {**th[k], **v}
    return th


def _rate_status(rate: float, key: str, th: dict) -> str:
    t = th.get(key)
    if not t:
        return INFO
    if rate > t["fail"]:
        return FAIL
    if rate > t["warn"]:
        return WARN
    return OK


def _pct(n: int, d: int) -> str:
    return f"{(n / d * 100):.2f}%" if d else "—"


def _detect_data_source(settings: Settings) -> str:
    """合成サンプルか実バルクかを判定する。記事・公開物への流出を後段で弾くための印。"""
    p = str(settings.hdd_raw).replace("\\", "/").lower()
    return "synthetic" if "/data/sample/" in p or p.endswith("/data/sample") else "jpo_bulk"


# --- ① 概要 ---------------------------------------------------------------

def _section_overview(rep: Report, settings: Settings, lz: pl.LazyFrame) -> int:
    agg = lz.select(
        pl.len().alias("rows"),
        pl.col("application_year").min().alias("y_min"),
        pl.col("application_year").max().alias("y_max"),
        pl.col("application_number").n_unique().alias("uniq"),
        pl.col("registration_date").is_not_null().sum().alias("registered"),
    ).collect()
    rows = int(agg["rows"][0])
    y_min, y_max = agg["y_min"][0], agg["y_max"][0]
    registered = int(agg["registered"][0])

    rep.meta.update({
        "rows": rows, "unique_applications": int(agg["uniq"][0]),
        "year_min": y_min, "year_max": y_max, "registered": registered,
        "canonical_dir": str(canonical_dir(settings)),
        "period_setting": [settings.start_year, settings.end_year],
        "doc_types": settings.doc_types, "field_match": settings.field_match,
    })

    rep.add("① データ概要", Check(
        "rows", "正準レコード数", OK if rows else FAIL, f"{rows:,} 件",
        hint="" if rows else "extract が空です。hdd_raw のパスと parser の対応を確認してください。",
    ))
    rep.add("① データ概要", Check(
        "period", "出願年の範囲", INFO, f"{y_min}–{y_max} 年"
        if y_min is not None else "—",
    ))
    rep.add("① データ概要", Check(
        "registered", "登録日あり", INFO,
        f"{registered:,} 件 ({_pct(registered, rows)})",
        hint="権利化リードタイムはこの母数で計算されます（未登録は打ち切り扱い）。",
    ))

    # ソース内訳（どのバルク種別から何件入ったか）
    by_src = lz.group_by("source").agg(pl.len().alias("n")).sort("n", descending=True).collect()
    rep.tables["source_breakdown"] = by_src.to_dicts()
    rep.add("① データ概要", Check(
        "sources", "ソース内訳", INFO,
        " / ".join(f"{r['source']}: {r['n']:,}" for r in by_src.to_dicts()) or "—",
    ))

    # 取込台帳（差分運用の監査ポイント）
    man = load_manifest(settings)
    entries = man.get("entries", [])
    last = max((e.get("ingested_at", "") for e in entries), default="")
    rep.meta["manifest_entries"] = len(entries)
    rep.meta["last_ingested_at"] = last
    rep.add("① データ概要", Check(
        "manifest", "取込チャンク数", INFO,
        f"{len(entries)} 件" + (f" / 最終 {last[:19]}" if last else ""),
    ))
    return rows


# --- ② 欠損 ---------------------------------------------------------------

def _section_missing(rep: Report, lz: pl.LazyFrame, rows: int, th: dict) -> None:
    def empty_list(col: str) -> pl.Expr:
        return (pl.col(col).is_null() | (pl.col(col).list.len() == 0)).sum().alias(col)

    def empty_str(col: str) -> pl.Expr:
        return (pl.col(col).is_null() | (pl.col(col).str.strip_chars() == "")).sum().alias(col)

    agg = lz.select(
        empty_str("application_date"), empty_str("publication_date"),
        empty_str("registration_number"), empty_str("application_number"),
        empty_list("applicant_names"), empty_list("ipc_codes"),
        empty_list("inventor_names"),
    ).collect().to_dicts()[0]

    spec = [
        ("application_date", "出願日", "missing_application_date",
         "出願年が作れない＝全指標から落ちます。field_map の日付列対応を確認。"),
        ("applicant_names", "出願人名", "missing_applicant_names",
         "名寄せ不能＝企業に紐づきません。applicant テーブルの結合キーを確認。"),
        ("ipc_codes", "IPC分類", "missing_ipc",
         "分野（事業）判定が効きません。classification テーブルの取り込みを確認。"),
        ("publication_date", "公開日", None, ""),
        ("inventor_names", "発明者名", None, ""),
    ]
    miss = {}
    for col, label, thkey, hint in spec:
        n = int(agg.get(col, 0))
        rate = n / rows if rows else 0.0
        miss[col] = {"missing": n, "rate": rate}
        status = _rate_status(rate, thkey, th) if thkey else INFO
        rep.add("② 欠損", Check(
            f"missing_{col}", f"{label} 欠損", status,
            f"{n:,} 件 ({_pct(n, rows)})",
            hint=hint if status in (WARN, FAIL) else "",
        ))
    rep.tables["missing"] = [{"column": k, **v} for k, v in miss.items()]


# --- ③ 整合性 -------------------------------------------------------------

def _section_consistency(rep: Report, settings: Settings, lz: pl.LazyFrame,
                         rows: int, th: dict) -> None:
    today = date.today().isoformat()
    # 日付はISO文字列なので辞書順比較でよい（空文字/NULLは比較対象外）
    def ok(col: str) -> pl.Expr:
        return pl.col(col).is_not_null() & (pl.col(col).str.strip_chars() != "")

    def _out_of_period_expr(s) -> pl.Expr:
        """期間制限が無い（両端 None）なら、期間外は定義上ゼロ件。"""
        if s.start_year is None and s.end_year is None:
            return pl.lit(0, dtype=pl.UInt32)
        cond = pl.lit(False)
        if s.start_year is not None:
            cond = cond | (pl.col("application_year") < s.start_year)
        if s.end_year is not None:
            cond = cond | (pl.col("application_year") > s.end_year)
        return (pl.col("application_year").is_not_null() & cond).sum()

    agg = lz.select(
        (pl.col("application_number").len() - pl.col("application_number").n_unique()).alias("dup"),
        (ok("application_date") & ok("publication_date")
         & (pl.col("application_date") > pl.col("publication_date"))).sum().alias("app_after_pub"),
        (ok("application_date") & ok("registration_date")
         & (pl.col("application_date") > pl.col("registration_date"))).sum().alias("app_after_reg"),
        (ok("application_date") & (pl.col("application_date") > pl.lit(today))).sum().alias("future"),
        _out_of_period_expr(settings).alias("out_of_period"),
    ).collect().to_dicts()[0]

    dup = int(agg["dup"])
    rep.add("③ 整合性", Check(
        "duplicate", "出願番号の重複", _rate_status(dup / rows if rows else 0,
                                                "duplicate_application_number", th),
        f"{dup:,} 件",
        hint="upsert キーが重複しています。差分取込が二重に走っていないか manifest を確認。"
        if dup else "",
    ))

    bad_order = int(agg["app_after_pub"]) + int(agg["app_after_reg"])
    rep.add("③ 整合性", Check(
        "date_order", "日付の前後矛盾", _rate_status(bad_order / rows if rows else 0,
                                                 "date_order_violation", th),
        f"{bad_order:,} 件（出願>公開 {agg['app_after_pub']:,} / 出願>登録 {agg['app_after_reg']:,}）",
        hint="日付列の対応ミス（和暦・元号混在・列取り違え）が典型です。" if bad_order else "",
    ))

    future = int(agg["future"])
    rep.add("③ 整合性", Check(
        "future_date", "未来日の出願日", FAIL if future else OK, f"{future:,} 件",
        hint="日付パースの誤り（年2桁・和暦）を疑ってください。" if future else "",
    ))

    oop = int(agg["out_of_period"])
    rep.add("③ 整合性", Check(
        "out_of_period", f"対象期間外（{period_label(settings)}）",
        _rate_status(oop / rows if rows else 0, "out_of_period", th), f"{oop:,} 件",
        hint="期間フィルタが効いていない可能性があります。" if oop else "",
    ))
    rep.tables["consistency"] = [dict(agg)]


# --- ④ 名寄せ -------------------------------------------------------------

def _section_matching(rep: Report, settings: Settings, lz: pl.LazyFrame) -> None:
    """出願人名の実体と companies.yaml の突合状況を可視化する。

    有料プロダクトで最初に見られるのは「自社の件数が合っているか」なので、
    ここが最重要。取りこぼし（alias不足）と誤爆（緩い部分一致）の両方を出す。
    """
    companies = load_companies()
    matcher = CompanyMatcher(companies)
    id2name = {c.company_id: c.name for c in companies}

    names = (
        lz.select("applicant_names").explode("applicant_names", empty_as_null=True)
        .drop_nulls().rename({"applicant_names": "name"})
        .filter(pl.col("name").str.strip_chars() != "")
        .group_by("name").agg(pl.len().alias("n"))
        .collect()
    )
    total_mentions = int(names["n"].sum()) if names.height else 0

    matched_rows, loose_rows, unmatched_rows = [], [], []
    per_company: dict[str, dict] = {
        c.company_id: {"company_id": c.company_id, "company_name": c.name,
                       "mentions": 0, "variants": 0} for c in companies
    }
    for nm, n in names.iter_rows():
        d = matcher.match_detail(nm)
        if d is None:
            unmatched_rows.append({"name": nm, "n": n})
            continue
        cid, score, key = d
        per_company[cid]["mentions"] += n
        per_company[cid]["variants"] += 1
        row = {"name": nm, "n": n, "company_id": cid, "score": score, "key": key}
        matched_rows.append(row)
        if score == CompanyMatcher.SCORE_LOOSE:
            loose_rows.append(row)

    matched_mentions = sum(r["n"] for r in matched_rows)
    rep.tables["company_coverage"] = sorted(
        per_company.values(), key=lambda r: r["mentions"], reverse=True)
    rep.tables["loose_matches"] = sorted(loose_rows, key=lambda r: r["n"], reverse=True)[:_TOP_N]
    rep.tables["unmatched_top"] = sorted(
        unmatched_rows, key=lambda r: r["n"], reverse=True)[:_TOP_N]

    zero = [r["company_name"] for r in per_company.values() if r["mentions"] == 0]
    rep.add("④ 名寄せ", Check(
        "company_hit", "対象社のヒット", FAIL if zero else OK,
        f"{len(companies) - len(zero)}/{len(companies)} 社",
        hint=("ヒット0件: " + "、".join(zero) + " — aliases か対象期間を確認してください。")
        if zero else "",
    ))
    rep.add("④ 名寄せ", Check(
        "coverage", "対象社に紐づいた出願人記載", INFO,
        f"{matched_mentions:,} / {total_mentions:,} 件 ({_pct(matched_mentions, total_mentions)})",
        hint="残りは対象外企業（個人・大学・他社）。低くて当然の値です。",
    ))
    rep.add("④ 名寄せ", Check(
        "variants", "表記ゆれの畳み込み", INFO,
        f"{len(matched_rows)} 表記 → {len(companies)} 社",
    ))
    rep.add("④ 名寄せ", Check(
        "loose", "誤マッチ候補（緩い部分一致）", WARN if loose_rows else OK,
        f"{len(loose_rows)} 表記",
        hint="下の一覧を目視し、他社なら companies.yaml で除外/別社として定義してください。"
        if loose_rows else "",
    ))

    # 法人番号の付与状況（Webの識別子 /relationship/<法人番号A>-<法人番号B> に直結）
    with_number = [c for c in companies if c.corporate_number]
    rep.add("④ 名寄せ", Check(
        "corporate_number", "法人番号の付与", WARN if len(with_number) < len(companies) else OK,
        f"{len(with_number)}/{len(companies)} 社",
        hint="`houjin-import` で国税庁の全件データを索引化し、`houjin-match` で候補を出せます。"
        if len(with_number) < len(companies) else "",
    ))

    # alias 追加候補: 未マッチだが対象社の正規化キーに「惜しい」もの
    keys = [(c.company_id, normalize_name(c.name)) for c in companies]
    cands = []
    for r in sorted(unmatched_rows, key=lambda r: r["n"], reverse=True)[:4000]:
        n = normalize_name(r["name"])
        if not n:
            continue
        for cid, key in keys:
            if not key:
                continue
            ratio = difflib.SequenceMatcher(None, n, key).ratio()
            if ratio >= _ALIAS_SIMILARITY:
                cands.append({"name": r["name"], "n": r["n"], "company_id": cid,
                              "company_name": id2name.get(cid, cid),
                              "similarity": round(ratio, 3)})
                break
    cands.sort(key=lambda r: (r["n"], r["similarity"]), reverse=True)
    rep.tables["alias_candidates"] = cands[:_TOP_N]
    rep.add("④ 名寄せ", Check(
        "alias_candidates", "alias 追加候補（惜しい未マッチ）", WARN if cands else OK,
        f"{len(cands)} 表記",
        hint="companies.yaml の aliases に足すと件数が増えます（下の一覧参照）。" if cands else "",
    ))


# --- ⑤ 分野判定 -----------------------------------------------------------

def _section_fields(rep: Report, settings: Settings) -> None:
    """事業（分野）別に語る以上、分野が付かない特許の割合を知る必要がある。"""
    from .analyze import apply_field_filter
    from .tag import load_tagged

    fields = load_fields()
    if not fields:
        rep.add("⑤ 分野判定", Check("fields", "分野定義", INFO, "未定義（fields.yaml）"))
        return
    try:
        frame = load_tagged(settings)
    except FileNotFoundError:
        rep.add("⑤ 分野判定", Check(
            "fields", "分野判定", INFO, "tagged.parquet 未生成",
            hint="`python -m patentpipe.cli tag` を先に実行してください。"))
        return

    total = frame.height
    rows, classified_keys = [], set()
    for f in fields:
        sub = apply_field_filter(frame, f, settings.field_match)
        rows.append({"field_id": f.field_id, "name": f.name, "n": sub.height,
                     "rate": (sub.height / total if total else 0.0)})
        classified_keys |= set(sub.get_column("application_number").to_list())
    unclassified = total - len(classified_keys) if total else 0
    rate = unclassified / total if total else 0.0

    rep.tables["fields"] = rows
    dead = [r["name"] for r in rows if r["n"] == 0]
    rep.add("⑤ 分野判定", Check(
        "field_hits", "定義済み分野", INFO, f"{len(rows)} 分野（内訳は下表）",
    ))
    # 1件も当たらない分野定義は「事業別で語れない」ことを意味するので必ず気付かせる
    rep.add("⑤ 分野判定", Check(
        "field_dead", "ヒット0件の分野", WARN if dead else OK,
        f"{len(dead)} 分野" + (f"（{'、'.join(dead)}）" if dead else ""),
        hint="fields.yaml の codes が実データの分類体系と合っていません。"
             "対象社がその事業をやっていない場合もあるので、まず codes を疑ってください。"
        if dead else "",
    ))
    rep.add("⑤ 分野判定", Check(
        "field_unclassified", "どの分野にも入らない", _rate_status(rate, "field_unclassified", _thresholds(settings)),
        f"{unclassified:,} 件 ({_pct(unclassified, total)})",
        hint="fields.yaml の codes を広げるか、field_match を any にしてください。"
        if rate > 0.4 else "",
    ))


# --- 実行 -----------------------------------------------------------------

def run_doctor(settings: Settings | None = None) -> Report:
    settings = settings or Settings.load()
    th = _thresholds(settings)
    from .provenance import dataset_version

    rep = Report(
        generated_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        data_source=_detect_data_source(settings),
        # 健診結果を「どのデータ版に対するものか」で識別する。
        # 分析CSV側(run_manifest.json)と同じ版なら、数字と健診が対応していると言い切れる。
        dataset_version=dataset_version(settings),
    )
    lz = load_canonical_lazy(settings)
    rows = _section_overview(rep, settings, lz)
    if rows:
        _section_missing(rep, lz, rows, th)
        _section_consistency(rep, settings, lz, rows, th)
        _section_matching(rep, settings, lz)
        _section_fields(rep, settings)
    return rep


def write_report(rep: Report, settings: Settings) -> Path:
    """監査用JSON。実行時刻・データ出所・全チェック・明細を1ファイルに残す。"""
    out = settings.output / "quality_report.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "generated_at": rep.generated_at,
        "data_source": rep.data_source,
        "dataset_version": rep.dataset_version,
        "overall": rep.worst,
        "meta": rep.meta,
        "checks": [
            {"section": title, **vars(c)}
            for title, checks in rep.sections for c in checks
        ],
        "tables": rep.tables,
    }
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return out


# --- コンソール表示 -------------------------------------------------------

_W = 78


def _rule(char: str = "─") -> str:
    return char * _W


def render(rep: Report, settings: Settings) -> str:
    lines: list[str] = []
    src = "合成サンプル" if rep.data_source == "synthetic" else "特許庁バルク"
    lines.append("")
    lines.append(f"  特許データ健診  {_rule('─')[:_W - 18]}")
    lines.append(f"  データ出所: {src}（{rep.data_source}） ・ 実行 {rep.generated_at[:19]}Z")
    if rep.dataset_version:
        lines.append(f"  データ版  : {rep.dataset_version}（分析CSVの run_manifest.json と同じ版なら対応が取れています）")
    lines.append("")

    for title, checks in rep.sections:
        lines.append(f"  {title}")
        for c in checks:
            glyph = _GLYPH.get(c.status, "·")
            pad = max(1, 32 - _width(c.label))
            lines.append(f"    {glyph} {c.label}{' ' * pad}{c.value}")
            if c.hint:
                lines.append(f"        → {c.hint}")
        lines.append("")

    # 明細（人間が目で見て直すためのリスト）
    for key, title, cols in (
        ("fields", "分野別の件数（事業軸の当たり具合）",
         [("name", 30), ("n", 10), ("rate_pct", 10)]),
        ("loose_matches", "誤マッチ候補（緩い部分一致で拾った出願人名）",
         [("name", 34), ("n", 8), ("company_id", 20)]),
        ("alias_candidates", "alias 追加候補（似ているのに未マッチ）",
         [("name", 34), ("n", 8), ("company_name", 20)]),
        ("unmatched_top", "未マッチ出願人 上位（対象社の追加候補）",
         [("name", 44), ("n", 8)]),
    ):
        rows = rep.tables.get(key) or []
        if not rows:
            continue
        lines.append(f"  {title}")
        for r in rows[:10]:
            cells = []
            for col, w in cols:
                if col == "rate_pct":
                    v = f"{r.get('rate', 0) * 100:.1f}%"
                elif col == "n":
                    v = f"{r.get('n', 0):,}"
                else:
                    v = str(r.get(col, ""))
                cells.append(_fit(v, w))
            lines.append("    " + " ".join(cells))
        lines.append("")

    verdict = {
        FAIL: "要対応の項目があります。指標を出す前に潰してください。",
        WARN: "致命ではないが確認したい項目があります。",
        OK: "問題は見つかりませんでした。",
        INFO: "判定対象がありません。",
    }[rep.worst]
    lines.append(f"  総合判定: {_JP[rep.worst]} — {verdict}")
    lines.append(f"  監査用レポート: {settings.output / 'quality_report.json'}")
    if rep.data_source == "synthetic":
        lines.append("  ※ 合成データです。この数値を記事・公開物に使わないでください。")
    lines.append("")
    return "\n".join(lines)


def _width(s: str) -> int:
    """日本語（全角）を2幅として数え、コンソールの桁を揃える。"""
    import unicodedata

    return sum(2 if unicodedata.east_asian_width(ch) in "WFA" else 1 for ch in s)


def _fit(s: str, width: int) -> str:
    """全角混じりでも見た目の幅で切り詰め＋左詰めする。"""
    out = ""
    w = 0
    for ch in s:
        cw = _width(ch)
        if w + cw > width - 1:
            out += "…"
            w += 1
            break
        out += ch
        w += cw
    return out + " " * max(0, width - w)
