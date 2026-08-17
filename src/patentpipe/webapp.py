"""ローカル分析アプリ（**検索式**で会社を決めてグラフを出す）。

## なぜ標準ライブラリだけで書くか
- 依存を増やさない（`requirements.txt` は polars/duckdb/lxml/yaml/matplotlib のみ）
- 本番はCloudflare Pages/Workersの予定。**HTML + JSON API**の形にしておけば、
  サーバ側をWorkersに置き換えるだけで移せる。Streamlit等だと作り直しになる

## 使い方
    set PATENTPIPE_SETTINGS=config\\settings.real.yaml
    python -m patentpipe.webapp
    → http://127.0.0.1:8765 をブラウザで開く

## 会社の決め方（2026-08-17 変更）
以前は `companies.yaml` の5社をチェックボックスで選ばせていた。
**やめた。** 分析対象は実データにある94.8万の出願人名すべてであって、
設定ファイルに書いた5社ではない。いまは **1行 = 1系列の検索式**で書く。

    [富士フイルム] 富士フイルム -ビジネスイノベーション
    日東電工
    id:000005821

`companies.yaml` はこのアプリからは**もう読まない**（`viz/style.py` の色順だけ、
明示指定で上書きしている）。

## グループ会社の選択
式を書くと、当たった出願人名の一覧と**グループ会社の候補**が右に出る。
チェックを外す／入れると、その操作が**検索式に書き戻される**。

    [富士フイルム] (富士フイルム) -="富士フイルムビジネスイノベーション株式会社"

状態を「式」と「チェック」の2箇所に持つと必ずズレるので、**式だけを正**にした。
除外は必ず括弧の外に置く（`A OR B -=C` は AND が OR より強いので
`A OR (B AND NOT C)` になり、Aに除外がかからない）。

## 三段構え（速さの設計）
    1. 索引     出願人名94.8万件・メモリ常駐 …… 検索式の当たり判定は 10〜50ms
    2. フレーム マスターから横持ちを組む   …… 実測 16万行で54秒。だからキャッシュする
    3. 指標→図  メモリ上のフレームだけで完結 …… 期間・グラフを変えるのは速い

**式を打っている間はマスターを触らない。** 触るのは「グラフを作る」を押した時だけ。
"""
from __future__ import annotations

import json
import threading
import webbrowser
from collections import OrderedDict
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import polars as pl

from . import applicant_index as ai
from . import query as q
from .config import Settings

HOST, PORT = "127.0.0.1", 8765

# 系列の上限。カテゴリカルパレットが8色で、9本目から灰色に落ちる（style.CATEGORICAL）。
MAX_SERIES = 8
# 出願件数の目安。これを超えるとフレームがメモリを食い潰すので止める。
HARD_LIMIT = 3_000_000
SOFT_LIMIT = 500_000
# 横持ちフレームのキャッシュ（合計行数で頭を打つ。1行あたり概ね1KB弱）
CACHE_MAX_ROWS = 2_000_000
# 画面のチェックリストに並べる件数（多すぎると選べない）
LIST_MAX = 50
SUGGEST_MAX = 20
SUGGEST_COUNT_MAX = 500   # 「ほか◯名」を正しく出すために数える上限
# グループ会社の提案を出す上限。何百も当たっている式に候補は要らない
SUGGEST_WHEN_UNDER = 200

# **この年より前の出願は、識別番号から引いた社名が信用できない。**
# 実測(2026-08-17): 「エーザイ株式会社」名義の出願をIPCセクション別に数えると、
# 1994年以前は医薬系(A/C)とそれ以外がほぼ半々。1995年以降は 1,091 対 307、
# 2000年以降は 830 対 89 と正常になる。1986年の「ユニツト住宅」（積水化学系の
# 住環境研究所との共同出願）に applicant_name=エーザイ株式会社 が付く。
#
# 取り込みバグではない。生データ(`staging/_std/aa`)の時点で
# abaa_appl_atty_id=000000217 が入っており、9桁で、当方は0詰めもしていない。
# 現在の申請人登録マスタで古い識別番号を引くと別会社に化ける、という筋。
# 直すには当時の番号体系との対応表が要る（未入手）。
ID_NAME_UNRELIABLE_BEFORE = 1995

# **分類（＝製品群）が付いているのはこの年まで。** 実測(2026-08-17):
# 分類の出所は整理標準化データ(2001-04〜2019-09)がほぼ全てで、
# 出願年別の分類率は 2017年 79% → 2022年以降 11% に落ちる。
# 2020年以降に残っているのは補完データ（国内移行PCTのFI/Fターム）だけ。
CLASSIFIED_UNTIL = 2019

_STATE: dict = {}
_LOCK = threading.Lock()          # 描画は直列化する（同時に走るとPNGを消し合う）
_CACHE: "OrderedDict[tuple, pl.DataFrame]" = OrderedDict()

EXAMPLES = [
    ("表記ゆれをまとめる", "日東電工 OR nitto"),
    ("紛らわしい社を外す", "富士フイルム -ビジネスイノベーション"),
    ("完全一致で1社だけ", "=住友化学"),
    ("識別番号で名寄せ", "id:000005821"),
    ("前方一致", "三菱ケミカル*"),
    ("ラベルを付ける", "[パナソニック] id:000005821"),
]


# ---------------------------------------------------------------------------
# 系列（1行の検索式 = 1系列）
# ---------------------------------------------------------------------------

@dataclass
class Series:
    """検索式1本と、その解決結果。"""

    sid: str
    line: str
    line_index: int
    label: str
    expr: str
    node: q.Node | None = None
    names: list[str] = field(default_factory=list)
    n_apps: int = 0
    top: list[dict] = field(default_factory=list)
    suggest: list[dict] = field(default_factory=list)
    n_suggest: int = 0
    slot: int | None = None
    error: str = ""

    def to_json(self) -> dict:
        return {
            "sid": self.sid, "line_index": self.line_index,
            "label": self.label, "expr": self.expr,
            "reading": q.to_text(self.node) if self.node else "",
            "n_names": len(self.names), "n_apps": self.n_apps,
            "names": self.top, "suggest": self.suggest, "n_suggest": self.n_suggest,
            "slot": self.slot, "error": self.error,
        }


def _split_label(line: str) -> tuple[str, str]:
    """`[ラベル] 式` を分ける。ラベルが無ければ空文字。

    区切りに `:` を使わないのは `id:` と衝突するから。`=` も完全一致と衝突する。
    """
    s = line.strip()
    for lb, rb in (("[", "]"), ("［", "］"), ("【", "】")):
        if s.startswith(lb) and rb in s:
            j = s.index(rb)
            return s[1:j].strip(), s[j + 1:].strip()
    return "", s


# 凡例用に落とす法人格（表示名なので、正規化と違って大小文字や空白は保つ）
_LEGAL_DISPLAY = [
    "株式会社", "（株）", "(株)", "有限会社", "（有）", "(有)", "合同会社",
    "Corporation", "CORPORATION", "Corp.", "Corp", "Incorporated", "Inc.", "Inc",
    "Co., Ltd.", "Co.,Ltd.", "Co., Ltd", "CO., LTD.", "Ltd.", "LTD.", "Limited",
]


def _short_name(name: str) -> str:
    """凡例に載せる短い名前（法人格だけ落とす）。"""
    s = name
    for tok in _LEGAL_DISPLAY:
        s = s.replace(tok, "")
    return s.strip(" 　,.、") or name


def _default_label(node: q.Node, top: list[dict]) -> str:
    """ラベル未指定のときの表示名。

    - 語で書いたなら**最初の語**。式をそのまま凡例に出すと
      `富士フイルム -ビジネスイノベーション` のような長い文字列が図に載る
    - `id:` で書いたなら**当たった中で一番出願の多い社名**。
      グラフの凡例が `id:000003207` では何の会社か分からない
    """
    for leaf in q.leaves(node):
        if isinstance(leaf, q.Term):
            return leaf.raw
        if isinstance(leaf, q.IdTerm):
            return _short_name(top[0]["name"]) if top else f"id:{leaf.applicant_id}"
    return "?"


def _rows(df, n: int | None = None) -> list[dict]:
    it = (df if n is None else df.head(n)).iter_rows(named=True)
    return [{"name": r["applicant_name"], "n": r["n_apps"], "id": r["applicant_id"],
             "y0": r["y0"], "y1": r["y1"], "reason": r.get("reason", "")} for r in it]


def resolve(lines: list[str], topn: int = LIST_MAX, suggest: bool = True) -> list[Series]:
    """検索式の各行を索引に当てる。**マスターは触らない**（10〜50ms）。"""
    idx: ai.ApplicantIndex = _STATE["index"]
    out: list[Series] = []
    slot = 0
    for k, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        label, expr = _split_label(line)
        s = Series(sid=f"q{k}", line=line, line_index=k - 1, label=label, expr=expr)
        try:
            s.node = q.parse(expr)
            hit = idx.search(expr)
        except q.QueryError as e:
            s.error = str(e)
            # ラベルには**打ちかけの式そのもの**を出す。「?」だと
            # 何行も書いているときにどの行が壊れているのか分からない
            s.label = label or (expr[:24] + ("…" if len(expr) > 24 else "")) or "(空)"
            out.append(s)
            continue
        s.names = hit.get_column("applicant_name").to_list()
        s.n_apps = int(hit.get_column("n_apps").sum() or 0)
        s.top = _rows(hit, topn)
        s.label = label or _default_label(s.node, s.top)
        if not s.names:
            s.error = "当たる出願人名がありません"
        else:
            s.slot = slot
            slot += 1
        # 提案は「1社を指したつもりの式」にだけ意味がある。
        # 何百も当たっている式に候補を出しても読めないし、索引を舐める意味もない
        if suggest and 0 < len(s.names) <= SUGGEST_WHEN_UNDER:
            # 全件を数えてから上位だけ返す。上限ぴったりで打ち切ると
            # 「ほか1名」と出て、実際は数十名残っているのに見落とす
            cand = idx.group_candidates(s.names, limit=SUGGEST_COUNT_MAX)
            s.n_suggest = cand.height
            s.suggest = _rows(cand, SUGGEST_MAX)
        out.append(s)
    return out


# ---------------------------------------------------------------------------
# フレーム（マスターを読む・キャッシュする）
# ---------------------------------------------------------------------------

def _cache_key(series: list[Series]) -> tuple:
    """同じ「名前の集合」なら作り直さない。ラベルの変更だけで54秒待たせない。"""
    return tuple((s.sid, tuple(sorted(s.names))) for s in series)


def _frame_for(series: list[Series]) -> pl.DataFrame:
    key = _cache_key(series)
    if key in _CACHE:
        _CACHE.move_to_end(key)
        return _CACHE[key]

    from . import views

    pairs = [(n, s.sid) for s in series for n in s.names]
    labels = {s.sid: s.label for s in series}
    frame = views.build_company_frame_for_names(_STATE["settings"], pairs, labels)

    _CACHE[key] = frame
    while len(_CACHE) > 1 and sum(f.height for f in _CACHE.values()) > CACHE_MAX_ROWS:
        _CACHE.popitem(last=False)
    return frame


def _relabel(frame: pl.DataFrame, series: list[Series]) -> pl.DataFrame:
    """キャッシュを使い回すとラベルだけ古いことがあるので貼り直す。"""
    labels = {s.sid: s.label for s in series}
    return frame.with_columns(
        pl.col("company_id").replace_strict(labels, default=None).alias("company_name")
    )


# ---------------------------------------------------------------------------
# 指標とグラフ
# ---------------------------------------------------------------------------

_METRIC_LABELS = {
    "applications_timeseries": "出願件数の推移",
    "ipc_composition": "技術分野の構成（IPC）",
    "portfolio": "ポートフォリオ（相対優位・成長）",
    "lead_time": "出願→公開のリードタイム",
    "grant_lead_time": "出願→登録のリードタイム",
    "inventor_concentration": "発明者の集中度",
    "problem_solution": "課題×解決手段（Fターム）",
    "tech_lifecycle": "技術のライフサイクル",
    "rights_lifecycle": "権利の生存曲線",
    "watchlist": "注目特許の一覧",
}


def _metrics() -> list[dict]:
    from .analyze.registry import all_metrics

    return [{"id": k, "label": _METRIC_LABELS.get(k, k)} for k in all_metrics()]


def _field_of(codes: list[str], preset: str):
    """選ばれた分野 → `Field`（無ければ None＝全分野）。

    提案から選んだ分野も `fields.yaml` のプリセットも、**同じ `Field` に畳んでから**
    既存の `apply_field_filter()` に渡す。指標側は分野の出どころを知らない。
    """
    from . import fields_suggest as fsg
    from .config import get_field

    if preset and preset not in ("all", "suggest"):
        return get_field(preset)
    picked = [c for c in codes if c.strip()]
    if not picked:
        return None
    # 製品群は複数のIPCコードに割れている（撮像装置=12コード等）。
    # 画面が送ってくる代表コードを、直近の提案で覚えた**全コード**へ展開する
    members = _STATE.get("field_members", {})
    labels = _STATE.get("field_labels", {})
    expanded: list[str] = []
    names: dict[str, str] = {}
    for c in picked:
        for m in members.get(c, [c]):
            if m not in expanded:
                expanded.append(m)
                names[m] = labels.get(c, "")
    fld = fsg.field_from_codes(expanded, names)
    # 題は代表コードの製品名だけにする（12コード分並べると読めない）
    fld.name = " + ".join(labels.get(c, c) for c in picked)
    return fld


def _render(series: list[Series], y0: int, y1: int, metric_ids: list[str],
            field_codes: list[str] | None = None, preset: str = "") -> dict:
    """検索式でグラフを作る。既存の指標・描画コードはそのまま使う。"""
    from . import provenance
    from .analyze import apply_field_filter
    from .analyze.registry import AnalysisContext, get_metric
    from .viz import figure_title, generate_figures, style

    st = _STATE
    ok = [s for s in series if s.names and not s.error]
    if not ok:
        return {"figures": [], "rows": 0, "message": "有効な検索式がありません"}
    if len(ok) > MAX_SERIES:
        return {"figures": [], "rows": 0,
                "message": f"系列は{MAX_SERIES}本までです（色が足りません）。"
                           f"いまは{len(ok)}本あります"}
    total = sum(s.n_apps for s in ok)
    if total > HARD_LIMIT:
        return {"figures": [], "rows": 0,
                "message": f"対象が大きすぎます（約{total:,}件）。"
                           f"{HARD_LIMIT:,}件以下になるよう式を絞ってください"}

    frame = _relabel(_frame_for(ok), ok)
    sub = frame.filter(pl.col("application_year").is_between(y0, y1))
    field = _field_of(field_codes or [], preset)
    field_id, field_name = "all", "全分野"
    if field is not None:
        sub = apply_field_filter(sub, field, st["settings"].field_match)
        field_id, field_name = field.field_id, field.name
    if sub.height == 0:
        return {"figures": [], "rows": 0,
                "message": ("条件に合う出願がありません（期間を広げてください）"
                            if field is None else
                            f"『{field_name}』に該当する出願がありません")}

    ctx = AnalysisContext(
        company_frame=sub, settings=st["settings"],
        tagged_parquet=None,          # 絞り込み済みなのでDuckDB経路は使わない
        field_id=field_id, field_name=field_name,
    )
    results: dict[str, pl.DataFrame] = {}
    for name in (metric_ids or [m["id"] for m in _metrics()]):
        try:
            fn = get_metric(name)
        except LookupError:
            continue
        for out_name, table in fn(ctx).items():
            results[out_name] = table.with_columns(
                pl.lit(field_id).alias("field"), pl.lit(field_name).alias("field_name")
            ).select(["field", "field_name", *table.columns])

    out = st["out"]
    figdir = out / "figures"
    if figdir.exists():
        for f in figdir.glob("*.png"):
            f.unlink(missing_ok=True)

    # 色は「式を書いた順」に固定する。これを宣言しないと companies.yaml の5社が
    # スロット0〜4を占めたままで、6本目以降が灰色になる
    style.set_company_order([s.sid for s in ok])
    prov = provenance.build(
        st["settings"], field_id=None, metrics=list(results),
        companies=[s.sid for s in ok],
        extra_filters={
            "series": [{"sid": s.sid, "label": s.label, "expr": s.expr,
                        "n_names": len(s.names)} for s in ok],
            "app_year_range": [y0, y1],
            "field_id": field_id, "field_name": field_name,
            "field_codes": list(field.codes) if field else [],
        },
    )
    generate_figures(results, st["settings"], out_base=out,
                     field_id=field_id, field_name=field_name, prov=prov)

    # 「この図は何を対象にしたのか」を必ず残す。式を変えながら見るので、
    # PNGだけ手元に残ると出所が分からなくなる
    (out / "series.json").write_text(
        json.dumps({"run_id": prov.run_id, "app_year_range": [y0, y1],
                    "field": {"id": field_id, "name": field_name,
                              "codes": list(field.codes) if field else []},
                    "series": [dict(s.to_json(), names=s.names) for s in ok]},
                   ensure_ascii=False, indent=2), encoding="utf-8")

    figs = sorted(figdir.glob("*.png"))
    counts = (sub.group_by("company_id").len()
              .to_dict(as_series=False) if sub.height else {"company_id": [], "len": []})
    per = dict(zip(counts["company_id"], counts["len"]))
    warn = []
    if y0 < ID_NAME_UNRELIABLE_BEFORE:
        warn.append(f"{ID_NAME_UNRELIABLE_BEFORE}年より前は社名の解決が信用できません"
                    f"（別会社の出願が混じります）。開始年を"
                    f"{ID_NAME_UNRELIABLE_BEFORE}年以降にすることを勧めます")
    if total > SOFT_LIMIT:
        warn.append(f"対象 {total:,} 件は大きめです。時間がかかります")
    return {
        "rows": sub.height,
        "run_id": prov.run_id,
        "field_name": field_name,
        "warn": " ／ ".join(warn),
        "series": [{"sid": s.sid, "label": s.label, "rows": per.get(s.sid, 0)} for s in ok],
        "figures": [{"name": f.name, "title": figure_title(f.name)} for f in figs],
    }


def _fields(series: list[Series], y0: int, y1: int, level: str = "product") -> dict:
    """会社と期間から製品群の候補を出す。**フレームが要る**ので初回は1分ほどかかる。

    描画と同じキャッシュを使うので、一度グラフを作ってあれば即答する。
    """
    from . import fields_suggest as fsg

    ok = [s for s in series if s.names and not s.error]
    if not ok:
        return {"message": "先に会社の検索式を書いてください", "fields": []}
    if sum(s.n_apps for s in ok) > HARD_LIMIT:
        return {"message": "対象が大きすぎます。式を絞ってください", "fields": []}

    frame = _relabel(_frame_for(ok), ok)
    sub = frame.filter(pl.col("application_year").is_between(y0, y1))
    cov = fsg.coverage(sub)
    cand = fsg.suggest(sub, level=level)
    rows = [
        {"code": r["code"], "codes": list(r["codes"] or [r["code"]]),
         "name": r["name"] or r["code"], "tech": r["tech"] or "",
         "n": r["n"], "share": r["share"], "companies": r["companies"],
         "examples": r["examples"]}
        for r in cand.iter_rows(named=True)
    ]
    # 選ばれたときに図の題へ出す名前と、絞り込みに使う全コードを覚えておく
    # （1つの製品群が複数のIPCコードに割れているので、代表コードだけでは足りない）
    _STATE["field_labels"] = {r["code"]: r["name"] for r in rows}
    _STATE["field_members"] = {r["code"]: r["codes"] for r in rows}
    covered = sum(r["n"] for r in rows)
    return {
        "coverage": cov, "level": level, "presets": fsg.presets(), "fields": rows,
        "covered": covered,
        "covered_share": covered / cov["classified"] if cov["classified"] else 0.0,
    }


# ---------------------------------------------------------------------------
# 画面
# ---------------------------------------------------------------------------

PAGE = r"""<!doctype html><html lang="ja"><head><meta charset="utf-8">
<title>特許分析</title><style>
:root{--bg:#faf9f7;--fg:#1a1a1a;--line:#d8d4cd;--accent:#2f5d8a;--muted:#6b6660;
--bad:#a4382f;--warn:#8a5a12}
*{box-sizing:border-box}
body{margin:0;font:15px/1.7 system-ui,"Hiragino Sans","Yu Gothic UI",sans-serif;
background:var(--bg);color:var(--fg)}
header{padding:16px 24px;border-bottom:1px solid var(--line);background:#fff}
h1{margin:0;font-size:18px;letter-spacing:.02em}
.sub{color:var(--muted);font-size:13px;margin-top:4px}
main{display:grid;grid-template-columns:380px 1fr;min-height:calc(100vh - 68px)}
aside{padding:18px;border-right:1px solid var(--line);background:#fff;
overflow-y:auto;max-height:calc(100vh - 68px)}
section{padding:20px 24px}
fieldset{border:1px solid var(--line);border-radius:6px;margin:0 0 14px;padding:10px 12px}
legend{font-size:12px;color:var(--muted);padding:0 6px}
label{display:block;font-size:14px;padding:1px 0;cursor:pointer}
textarea{width:100%;min-height:118px;padding:8px;border:1px solid var(--line);
border-radius:4px;font:13px/1.75 "BIZ UDGothic",Consolas,monospace;resize:vertical}
input[type=number]{width:78px;padding:4px 6px;border:1px solid var(--line);border-radius:4px}
button{width:100%;padding:11px;border:0;border-radius:6px;background:var(--accent);
color:#fff;font-size:15px;cursor:pointer}
button:disabled{background:#9aa8b6;cursor:progress}
button.sub-btn{margin-top:7px;padding:7px;background:#fff;color:var(--accent);
border:1px solid var(--accent);font-size:13px}
button.sub-btn:disabled{background:#f2f1ed;color:var(--muted);border-color:var(--line)}
select{width:100%;padding:5px;border:1px solid var(--line);border-radius:4px;font-size:13.5px}
#fsel{margin-top:5px}
details{font-size:12.5px;color:var(--muted);margin-top:8px}
details summary{cursor:pointer;color:var(--accent)}
details table{border-collapse:collapse;margin-top:6px;width:100%}
details td{padding:2px 6px 2px 0;vertical-align:top}
details code{background:#f1efe9;padding:1px 4px;border-radius:3px;
font-family:Consolas,monospace}
.ex{display:inline-block;margin:3px 4px 0 0;padding:2px 7px;border:1px solid var(--line);
border-radius:11px;background:#f6f5f1;font-size:12px;cursor:pointer;color:var(--fg)}
.ex:hover{background:#eceae3}
.card{background:#fff;border:1px solid var(--line);border-radius:8px;padding:10px 12px;
margin:0 0 10px}
.card h4{margin:0 0 2px;font-size:14px}
.card .rd{color:var(--muted);font-size:12px;font-family:Consolas,monospace}
.card .ct{font-size:13px;margin:4px 0 6px}
.card h5{margin:10px 0 3px;font-size:12px;color:var(--muted);font-weight:600;
display:flex;justify-content:space-between;align-items:baseline}
.card h5 a{font-weight:400;color:var(--accent);cursor:pointer;text-decoration:none;
font-size:11.5px}
.list{max-height:186px;overflow-y:auto;border:1px solid #eeece6;border-radius:5px;
padding:3px 6px}
.list.sug{background:#fbfaf7}
.row{display:flex;align-items:baseline;gap:7px;font-size:12.5px;padding:1px 0}
.row input{margin:0;flex:none}
.row .n{width:66px;text-align:right;font-variant-numeric:tabular-nums;flex:none}
.row .nm{flex:1 1 auto}
.row .why{color:var(--muted);font-size:11px;white-space:nowrap}
.row.off .nm{color:var(--muted)}
.err{color:var(--bad)}
.warn{color:var(--warn)}
.chip{display:inline-block;width:9px;height:9px;border-radius:2px;margin-right:6px}
.fig{margin:0 0 22px;background:#fff;border:1px solid var(--line);border-radius:8px;padding:14px}
.fig img{width:100%;height:auto;display:block}
.fig h3{margin:0 0 10px;font-size:14px;color:var(--muted);font-weight:600}
#status{font-size:14px;margin-bottom:14px}
.small{font-size:12px;color:var(--muted)}
</style></head><body>
<header><h1>特許分析</h1><div class="sub" id="head">読み込み中…</div></header>
<main>
<aside>
  <fieldset><legend>会社（検索式・1行1系列）</legend>
    <textarea id="qs" spellcheck="false"
      placeholder="日東電工&#10;富士フイルム -ビジネスイノベーション&#10;[パナソニック] id:000005821"></textarea>
    <div id="exs"></div>
    <details><summary>書き方</summary>
      <table>
      <tr><td><code>日東電工</code></td><td>正規化した社名に部分一致</td></tr>
      <tr><td><code>=住友化学</code></td><td>完全一致（子会社を巻き込まない）</td></tr>
      <tr><td><code>三菱ケミカル*</code></td><td><code>*</code> は前方/後方/中間一致</td></tr>
      <tr><td><code>「nitto denko」</code></td><td>引用符の中はそのまま1語</td></tr>
      <tr><td><code>id:000005821</code></td><td>出願人識別番号（旧社名もまとまる）</td></tr>
      <tr><td><code>A OR B</code> / <code>A B</code></td><td>どちらか（省略時もOR）</td></tr>
      <tr><td><code>A AND B</code></td><td>両方を含む名前</td></tr>
      <tr><td><code>A -B</code> / <code>A NOT B</code></td><td>B を除く</td></tr>
      <tr><td><code>[ラベル] 式</code></td><td>凡例に出す名前を決める</td></tr>
      </table>
      <p>判定は<b>出願人名</b>に対して行います。<code>A AND B</code> は
      「AとBの共同出願」ではなく「AもBも含む<b>名前</b>」です。</p>
      <p>右のチェックを外すと <code>-="社名"</code>、候補を入れると
      <code>OR ="社名"</code> がこの式に書き足されます。<b>式が唯一の正</b>なので、
      直接書き換えても構いません。</p>
    </details>
  </fieldset>
  <fieldset><legend>期間（出願年）</legend>
    <input type="number" id="y0"> 〜 <input type="number" id="y1">
    <div class="small" id="yrange"></div>
    <div class="small warn" id="ywarn"></div>
  </fieldset>
  <fieldset><legend>分野（製品群）</legend>
    <select id="preset"></select>
    <div class="small" id="fsel">全分野</div>
    <label class="small"><input type="radio" name="lv" value="product" checked>
      製品群で分ける（IPCメイングループ）</label>
    <label class="small"><input type="radio" name="lv" value="tech">
      技術分野で粗く分ける（IPCサブクラス）</label>
    <button id="askf" class="sub-btn">この会社の製品群を調べる</button>
  </fieldset>
  <fieldset><legend>グラフ</legend>
    <label><input type="checkbox" id="allm" checked> すべて</label>
    <div id="mets"></div></fieldset>
  <button id="go">グラフを作る</button>
</aside>
<section><div id="status">左に会社の検索式を書いてください。</div>
<div id="prev"></div><div id="flds"></div><div id="figs"></div></section>
</main>
<script>
let META = null, TIMER = null, FIELDS = [];   // FIELDS = 選んだIPCサブクラス
const $ = s => document.querySelector(s);
const COLORS = ["#2a78d6","#eb6834","#1baf7a","#eda100","#e87ba4","#008300",
                "#4a3aa7","#e34948"];
const esc = s => String(s).replace(/[&<>"]/g, c =>
  ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const lines = () => $('#qs').value.split('\n');

async function boot(){
  META = await (await fetch('/api/meta')).json();
  $('#head').textContent = `出願人名 ${META.n_names.toLocaleString()} 件 / `
    + `出願年 ${META.years[0]}–${META.years[1]}`;
  $('#mets').innerHTML = META.metrics.map(m =>
    `<label><input type="checkbox" class="me" value="${m.id}" checked> ${m.label}</label>`
  ).join('');
  $('#exs').innerHTML = META.examples.map(([t,e]) =>
    `<span class="ex" data-e="${esc(e)}" title="${esc(t)}">${esc(e)}</span>`).join('');
  document.querySelectorAll('.ex').forEach(el => el.onclick = () => {
    const t = $('#qs');
    t.value = (t.value.trim() ? t.value.replace(/\n*$/, '\n') : '') + el.dataset.e + '\n';
    t.focus(); preview();
  });
  $('#y0').value = META.default_years[0]; $('#y1').value = META.default_years[1];
  $('#yrange').innerHTML = `収録は ${META.years[0]}–${META.years[1]} 年。`
    + `既定を <b>${META.default_years[0]}–${META.default_years[1]}</b> にしているのは、`
    + `${META.id_unreliable_before}年より前は社名が化け、`
    + `${META.classified_until}年より後は分類が付いていないためです`;
  $('#allm').onchange = e =>
    document.querySelectorAll('.me').forEach(c => c.checked = e.target.checked);
  $('#qs').oninput = () => { clearTimeout(TIMER); TIMER = setTimeout(preview, 350); };
  $('#preset').innerHTML = '<option value="all">全分野</option>'
    + '<option value="suggest">データから提案（右で選ぶ）</option>'
    + META.presets.map(p =>
        `<option value="${p.field_id}">${esc(p.name)}（${p.codes.join(',')}）</option>`
      ).join('');
  $('#preset').onchange = syncField;
  $('#y0').oninput = syncYearWarn;
  syncField();
  restore();
  syncYearWarn();
}

// URLに条件を載せる。式を作り込むと再入力が苦になるので、
// ブックマークとブラウザの戻るで同じ条件に戻れるようにしておく
function restore(){
  const u = new URLSearchParams(location.search);
  const qs = u.getAll('q');
  if(qs.length) $('#qs').value = qs.join('\n');
  if(u.get('y0')) $('#y0').value = u.get('y0');
  if(u.get('y1')) $('#y1').value = u.get('y1');
  if(u.get('level')) document.querySelector(
    `input[name=lv][value="${u.get('level')}"]`).checked = true;
  if(qs.length) preview();
  // `?fields=1` 付きで開いたら製品群の抽出まで自動で走らせる
  // （1分かかる操作なので、条件をブックマークしたときに押し直さずに済む）
  if(qs.length && u.get('fields')) $('#askf').click();
}

function params(){
  const q = new URLSearchParams();
  lines().forEach(l => { if(l.trim()) q.append('q', l); });
  q.set('y0', $('#y0').value); q.set('y1', $('#y1').value);
  const pre = $('#preset').value;
  if(pre && pre !== 'all' && pre !== 'suggest') q.set('preset', pre);
  if(pre === 'suggest') FIELDS.forEach(c => q.append('field', c));
  return q;
}

// --- 分野 -------------------------------------------------------------------
// 分野の候補は**その会社の実データ**から作る（IRの事業区分ではなく）。
// フレームが要るので初回は1分ほどかかるが、描画とキャッシュを共有する。
function fieldLabel(){
  const pre = $('#preset').value;
  if(pre === 'suggest')
    return FIELDS.length ? '選択中: ' + FIELDS.join(' + ') : '下の候補から選んでください';
  if(pre && pre !== 'all')
    return '選択中: ' + $('#preset').selectedOptions[0].textContent;
  return '全分野';
}

function syncField(){ $('#fsel').textContent = fieldLabel(); }

// 古い出願は識別番号から引いた社名が信用できない（別会社が混じる）。
// 期間を触るたびに出す。1994年以前を含むかどうかで結論が変わるので黙っていられない
function syncYearWarn(){
  const y0 = parseInt($('#y0').value, 10);
  $('#ywarn').textContent = (y0 && y0 < META.id_unreliable_before)
    ? `⚠ ${META.id_unreliable_before}年より前は社名の解決が信用できません`
      + `（別会社の出願が混じります）` : '';
}

$('#askf').onclick = async () => {
  const b = $('#askf'); b.disabled = true; b.textContent = '調べています…';
  $('#status').textContent = 'マスターを読んで製品群を数えています（初回は1分ほど）…';
  const lv = document.querySelector('input[name=lv]:checked').value;
  try{
    const q = params(); q.set('level', lv);
    const r = await (await fetch('/api/fields?' + q)).json();
    if(r.message){ $('#status').innerHTML = `<span class="err">${esc(r.message)}</span>`; }
    else{
      $('#preset').value = 'suggest'; FIELDS = []; syncField();
      const c = r.coverage;
      $('#status').innerHTML = `分類が付いている出願 ${c.classified.toLocaleString()} 件`
        + `（対象の ${(c.share * 100).toFixed(0)}%・出願年 ${c.y0}–${c.y1}）から`
        + ` ${r.fields.length} 群を抽出（上位群で ${(r.covered_share * 100).toFixed(0)}% を占める）`;
      const head = lv === 'product' ? '製品群の候補' : '技術分野の候補';
      $('#flds').innerHTML = `<div class="card"><h4>${head}</h4>`
        + '<div class="small">群の名前は<b>その群で最も多い発明の名称</b>です'
        + '（分類の名前ではありません）。実物は「例」で確かめてください</div>'
        + '<div class="list fld">' + r.fields.map(f =>
          `<label class="row off"><input type="checkbox" class="fc" value="${f.code}"`
          + ` data-nm="${esc(f.name)}">`
          + `<span class="n">${f.n.toLocaleString()}</span>`
          + `<span class="nm"><b>${esc(f.name)}</b>`
          + `<span class="why"> ${f.code}${f.tech ? ' / ' + esc(f.tech) : ''}`
          + ` ・ ${(f.share * 100).toFixed(1)}%</span><br>`
          + `<span class="why">${esc(f.companies)}</span><br>`
          + `<span class="why">例: ${esc(f.examples.slice(0, 70))}</span></span></label>`
        ).join('') + '</div>'
        + '<div class="small" id="fnote"></div></div>';
      $('#flds').querySelectorAll('.fc').forEach(el => el.onchange = () => {
        const on = [...$('#flds').querySelectorAll('.fc:checked')];
        FIELDS = on.map(c => c.value);
        syncField();
        // 選んだ群は fields.yaml に登録できる。IRの事業セグメント名を
        // 付けたい場合の入口（自動では書き込まない＝採否は人が決める）
        $('#fnote').textContent = FIELDS.length
          ? '選択: ' + on.map(c => `${c.dataset.nm}(${c.value})`).join(' + ')
          : '';
      });
    }
  }catch(e){ $('#status').innerHTML = `<span class="err">エラー: ${esc(e)}</span>`; }
  b.disabled = false; b.textContent = 'この会社の製品群を調べる';
};

// 式を打っている間は索引だけを引く（マスターは触らないので即答）
async function preview(){
  if(!lines().some(l => l.trim())){ $('#prev').innerHTML = ''; return; }
  const r = await (await fetch('/api/preview?' + params())).json();
  // 描き直しでスクロールが先頭に戻ると、候補を1つ選ぶたびに位置を見失う
  const tops = [...$('#prev').querySelectorAll('.list')].map(e => e.scrollTop);
  $('#prev').innerHTML = r.series.map(card).join('')
    + (r.total ? `<div class="small">合計 約 ${r.total.toLocaleString()} 件`
        + (r.warn ? ` — <span class="warn">${esc(r.warn)}</span>` : '') + '</div>' : '');
  $('#prev').querySelectorAll('.list').forEach((e, k) => { e.scrollTop = tops[k] || 0; });
  $('#prev').querySelectorAll('input[type=checkbox]').forEach(el =>
    el.onchange = () => setName(+el.dataset.li, [el.dataset.nm], el.checked));
  $('#prev').querySelectorAll('a[data-all]').forEach(el => el.onclick = () => {
    const li = +el.dataset.all;
    const names = [...$('#prev').querySelectorAll(
      `.sug input[data-li="${li}"]`)].map(c => c.dataset.nm);
    if(names.length) setName(li, names, true);
  });
  const bad = r.series.filter(s => s.error).length;
  const ok = r.series.length - bad;
  $('#status').innerHTML = bad
    ? `<span class="err">${bad} 行が未完成です</span>（残り ${ok} 系列で作れます）`
    : ok ? '候補を確かめてから「グラフを作る」を押してください。'
         : '左に会社の検索式を書いてください。';
}

function row(s, t, on){
  const why = t.reason ? `<span class="why">〔${esc(t.reason)}〕</span>` : '';
  return `<label class="row${on ? '' : ' off'}">`
    + `<input type="checkbox" ${on ? 'checked' : ''} data-li="${s.line_index}"`
    + ` data-nm="${esc(t.name)}">`
    + `<span class="n">${t.n.toLocaleString()}</span>`
    + `<span class="nm">${esc(t.name)}</span>${why}</label>`;
}

function card(s){
  const c = s.slot == null ? '#c3c2b7' : COLORS[s.slot % COLORS.length];
  const chip = `<span class="chip" style="background:${c}"></span>`;
  if(s.error) return `<div class="card"><h4>${chip}${esc(s.label)}</h4>`
    + `<div class="err">${esc(s.error)}</div></div>`;

  const shown = s.names.map(t => row(s, t, true)).join('');
  const more = s.n_names > s.names.length
    ? `<div class="small">ほか ${s.n_names - s.names.length} 名（多いので個別の選択は上位`
      + `${s.names.length}名まで。式で絞ってください）</div>` : '';
  let sug = '';
  if(s.suggest.length){
    const rest = s.n_suggest > s.suggest.length
      ? `<div class="small">ほか ${s.n_suggest - s.suggest.length} 名</div>` : '';
    sug = `<h5>グループ会社の候補<a data-all="${s.line_index}">すべて含める</a></h5>`
      + `<div class="list sug">${s.suggest.map(t => row(s, t, false)).join('')}</div>${rest}`;
  }
  return `<div class="card"><h4>${chip}${esc(s.label)}</h4>`
    + `<div class="rd">${esc(s.reading)}</div>`
    + `<div class="ct">${s.n_names} 名 / 出願 ${s.n_apps.toLocaleString()} 件</div>`
    + `<h5>含める出願人名</h5><div class="list">${shown}</div>${more}${sug}</div>`;
}

// --- チェックの結果を検索式に書き戻す ---------------------------------------
// 状態を式とチェックボックスの2箇所に持つと必ずズレる。**式だけを正**にして、
// チェックは式を書き換える操作にする。だから手で式を直しても矛盾しない。
//
//   正準形:  [ラベル] (もとの式 OR ="含める社") -="外す社" -="外す社"
//
// 除外は必ず括弧の外側に置く。`A OR B -=C` は `A OR (B AND NOT C)` と解釈され、
// Aに除外がかからない（演算子の優先順位は AND > OR）。
function balanced(s){
  if(!(s.startsWith('(') && s.endsWith(')'))) return false;
  let d = 0;
  for(let k = 0; k < s.length; k++){
    if(s[k] === '(') d++;
    else if(s[k] === ')'){ d--; if(d === 0) return k === s.length - 1; }
  }
  return false;
}

function parts(line){
  const m0 = line.match(/^\s*[[［【]([^\]］】]*)[\]］】]\s*(.*)$/s);
  const label = m0 ? m0[1].trim() : '';
  let rest = (m0 ? m0[2] : line).trim(), exc = [], inc = [], m;
  while((m = rest.match(/\s*-\s*=\s*"([^"]*)"\s*$/))){
    exc.unshift(m[1]); rest = rest.slice(0, m.index);
  }
  rest = rest.trim();
  if(balanced(rest)){
    let inner = rest.slice(1, -1);
    while((m = inner.match(/\s+OR\s+=\s*"([^"]*)"\s*$/i))){
      inc.unshift(m[1]); inner = inner.slice(0, m.index);
    }
    rest = inner.trim();
  }
  return {label, base: rest, inc, exc};
}

function build(p){
  let s = p.base;
  if(p.inc.length || p.exc.length){
    s = '(' + p.base + p.inc.map(n => ` OR ="${n}"`).join('') + ')'
        + p.exc.map(n => ` -="${n}"`).join('');
  }
  return (p.label ? `[${p.label}] ` : '') + s;
}

function setName(lineIndex, names, want){
  const ls = lines();
  const p = parts(ls[lineIndex] || '');
  // 「まず直前の操作を取り消す。取り消すものが無ければ新しく足す」。
  // 素直に「含める＝OR追加／外す＝NOT追加」にすると、足した社を外したときに
  // `(… OR ="X") -="X"` という自分と矛盾する式が残る
  for(const name of names){
    if(want){
      if(p.exc.includes(name)) p.exc = p.exc.filter(x => x !== name);
      else if(!p.inc.includes(name)) p.inc.push(name);
    }else{
      if(p.inc.includes(name)) p.inc = p.inc.filter(x => x !== name);
      else if(!p.exc.includes(name)) p.exc.push(name);
    }
  }
  ls[lineIndex] = build(p);
  $('#qs').value = ls.join('\n');
  preview();
}

$('#go').onclick = async () => {
  const b = $('#go'); b.disabled = true; b.textContent = '作成中…';
  $('#status').textContent = 'マスターを読んで集計しています（初回は1分ほど）…';
  $('#figs').innerHTML = '';
  const q = params();
  history.replaceState(null, '', '?' + q);
  document.querySelectorAll('.me:checked').forEach(c => q.append('metric', c.value));
  try{
    const r = await (await fetch('/api/render?' + q)).json();
    if(r.message){ $('#status').innerHTML = `<span class="err">${esc(r.message)}</span>`; }
    else{
      const per = r.series.map(s => `${esc(s.label)} ${s.rows.toLocaleString()}`).join(' / ');
      $('#status').innerHTML = `<b>${esc(r.field_name)}</b> ・ `
        + `${r.rows.toLocaleString()} 行（${per}） `
        + `・ グラフ ${r.figures.length} 枚 ・ <span class="small">${r.run_id}</span>`
        + (r.warn ? `<br><span class="warn">${esc(r.warn)}</span>` : '');
      $('#figs').innerHTML = r.figures.map(f =>
        `<div class="fig"><h3>${esc(f.title)}<span class="small"> — ${f.name}</span></h3>`
        + `<img src="/fig/${f.name}?t=${Date.now()}" loading="lazy"></div>`).join('');
    }
  }catch(e){ $('#status').innerHTML = `<span class="err">エラー: ${esc(e)}</span>`; }
  b.disabled = false; b.textContent = 'グラフを作る';
};
boot();
</script></body></html>"""


class Handler(BaseHTTPRequestHandler):
    def _send(self, body: bytes, ctype: str) -> None:
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj) -> None:
        self._send(json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8")

    def do_GET(self) -> None:  # noqa: N802
        u = urlparse(self.path)
        p = parse_qs(u.query, keep_blank_values=True)
        if u.path in ("/", "/index.html"):
            return self._send(PAGE.encode("utf-8"), "text/html; charset=utf-8")

        if u.path == "/api/meta":
            from . import fields_suggest as fsg

            return self._json({
                "n_names": _STATE["index"].height,
                "years": _STATE["years"],
                "metrics": _metrics(),
                "examples": EXAMPLES,
                "presets": fsg.presets(),
                "id_unreliable_before": ID_NAME_UNRELIABLE_BEFORE,
                "classified_until": CLASSIFIED_UNTIL,
                "default_years": _STATE["default_years"],
            })

        if u.path == "/api/preview":
            series = resolve(p.get("q", []))
            total = sum(s.n_apps for s in series if not s.error)
            return self._json({
                "series": [s.to_json() for s in series],
                "total": total,
                "warn": (f"{HARD_LIMIT:,}件を超えています。式を絞ってください"
                         if total > HARD_LIMIT else
                         "件数が多いので集計に数分かかります" if total > SOFT_LIMIT else ""),
            })

        if u.path == "/api/fields":
            y0, y1 = _STATE["years"]
            series = resolve(p.get("q", []), suggest=False)
            with _LOCK:               # フレーム構築を描画と直列化する
                res = _fields(series,
                              int(p.get("y0", [y0])[0] or y0),
                              int(p.get("y1", [y1])[0] or y1),
                              level=(p.get("level", ["product"])[0] or "product"))
            return self._json(res)

        if u.path == "/api/render":
            y0, y1 = _STATE["years"]
            series = resolve(p.get("q", []), suggest=False)
            with _LOCK:               # 同時実行でグラフを消し合わないように
                res = _render(series,
                              int(p.get("y0", [y0])[0] or y0),
                              int(p.get("y1", [y1])[0] or y1),
                              p.get("metric", []),
                              field_codes=p.get("field", []),
                              preset=(p.get("preset", [""])[0] or ""))
            return self._json(res)

        if u.path.startswith("/fig/"):
            f = _STATE["out"] / "figures" / Path(u.path[5:]).name
            if f.exists():
                return self._send(f.read_bytes(), "image/png")
        self.send_error(404)

    def log_message(self, *a) -> None:       # アクセスログは出さない
        pass


def _load() -> dict:
    settings = Settings.load()
    idx = ai.load(settings)
    years = [int(idx.df.get_column("y0").min()), int(idx.df.get_column("y1").max())]
    # 既定は**信頼できる窓**にする。全期間を既定にすると、
    # 社名が化ける1994年以前と、分類が無い2020年以降を黙って含んでしまう
    default = [max(years[0], ID_NAME_UNRELIABLE_BEFORE),
               min(years[1], CLASSIFIED_UNTIL)]
    return {"settings": settings, "index": idx, "years": years,
            "default_years": default, "out": settings.output / "app"}


def main() -> int:
    print("出願人名インデックスを用意しています…", flush=True)
    try:
        _STATE.update(_load())
    except FileNotFoundError as e:
        # 既定の settings.yaml は合成サンプル向き。実データを見に行っていない
        # だけのことが多いので、原因と対処を1行で言う
        print(f"\n  {e}\n"
              "  実データを見るには先に環境変数を設定してください:\n"
              "      set PATENTPIPE_SETTINGS=config\\settings.real.yaml\n", flush=True)
        return 1
    print(f"  出願人名 {_STATE['index'].height:,} 件 / "
          f"出願年 {_STATE['years'][0]}–{_STATE['years'][1]}", flush=True)
    url = f"http://{HOST}:{PORT}"
    print(f"\n  {url}  をブラウザで開いてください（Ctrl+C で終了）\n", flush=True)
    try:
        webbrowser.open(url)
    except Exception:  # noqa: BLE001 - 開けなくても手動で開けばよい
        pass
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
