"""ローカル分析アプリ（会社・期間・指標を選んでグラフを出す）。

## なぜ標準ライブラリだけで書くか
- 依存を増やさない（`requirements.txt` は polars/duckdb/lxml/yaml/matplotlib のみ）
- 本番はCloudflare Pages/Workersの予定。**HTML + JSON API**の形にしておけば、
  サーバ側をWorkersに置き換えるだけで移せる。Streamlit等だと作り直しになる

## 使い方
    set PATENTPIPE_SETTINGS=config\\settings.real.yaml
    python -m patentpipe.webapp
    → http://127.0.0.1:8765 をブラウザで開く

## 設計
- 起動時に**企業帰属フレームを1度だけ**読み、メモリに持つ（会社を変えるたびに
  マスターを読み直すと数十秒かかる）
- 期間の絞り込みと指標の選択はメモリ上で完結するので、体感は即時
- グラフは既存の `viz/` をそのまま使う。**指標コードは一切変更しない**
"""
from __future__ import annotations

import json
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import polars as pl

from .config import Settings, load_companies

HOST, PORT = "127.0.0.1", 8765

# 起動時に一度だけ用意する。会社を変えるたびに読み直さない
_STATE: dict = {}
_LOCK = threading.Lock()


def _load() -> dict:
    """企業帰属フレームと選択肢を用意する。"""
    from . import views

    settings = Settings.load()
    frame = views.company_frame(settings)
    companies = {c.company_id: c.name for c in load_companies()}
    years = sorted(
        y for y in frame.get_column("application_year").drop_nulls().unique().to_list()
    )
    return {
        "settings": settings,
        "frame": frame,
        "companies": companies,
        "years": years,
        "out": settings.output / "app",
    }


def _metrics() -> list[dict]:
    from .analyze.registry import all_metrics

    labels = {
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
    return [{"id": k, "label": labels.get(k, k)} for k in all_metrics()]


def _render(company_ids: list[str], y0: int, y1: int, metric_ids: list[str]) -> dict:
    """選択条件でグラフを作る。既存の指標・描画コードをそのまま使う。"""
    from . import provenance
    from .analyze import apply_field_filter  # noqa: F401  (将来の分野絞り込み用)
    from .analyze.registry import AnalysisContext, get_metric
    from .viz import generate_figures

    st = _STATE
    frame: pl.DataFrame = st["frame"]
    sub = frame.filter(
        pl.col("application_year").is_between(y0, y1)
        & (pl.col("company_id").is_in(company_ids) if company_ids else pl.lit(True))
    )
    if sub.height == 0:
        return {"figures": [], "rows": 0,
                "message": "条件に合う出願がありません（会社・期間を広げてください）"}

    ctx = AnalysisContext(
        company_frame=sub, settings=st["settings"],
        tagged_parquet=None,          # 絞り込み済みなのでDuckDB経路は使わない
        field_id="all", field_name="全分野",
    )
    results: dict[str, pl.DataFrame] = {}
    for name in (metric_ids or [m["id"] for m in _metrics()]):
        try:
            fn = get_metric(name)
        except KeyError:
            continue
        for out_name, table in fn(ctx).items():
            results[out_name] = table.with_columns(
                pl.lit("all").alias("field"), pl.lit("全分野").alias("field_name")
            ).select(["field", "field_name", *table.columns])

    out = st["out"]
    figdir = out / "figures"
    if figdir.exists():
        for f in figdir.glob("*.png"):
            f.unlink(missing_ok=True)
    prov = provenance.build(st["settings"], field_id=None, metrics=list(results))
    generate_figures(results, st["settings"], out_base=out,
                     field_id="all", field_name="全分野", prov=prov)
    figs = sorted(figdir.glob("*.png"))
    return {
        "rows": sub.height,
        "companies": sorted(sub.get_column("company_name").unique().to_list()),
        "figures": [f.name for f in figs],
    }


PAGE = """<!doctype html><html lang="ja"><head><meta charset="utf-8">
<title>特許分析</title><style>
:root{--bg:#faf9f7;--fg:#1a1a1a;--line:#d8d4cd;--accent:#2f5d8a;--muted:#6b6660}
*{box-sizing:border-box}
body{margin:0;font:15px/1.7 system-ui,"Hiragino Sans","Yu Gothic UI",sans-serif;
background:var(--bg);color:var(--fg)}
header{padding:18px 24px;border-bottom:1px solid var(--line);background:#fff}
h1{margin:0;font-size:18px;letter-spacing:.02em}
.sub{color:var(--muted);font-size:13px;margin-top:4px}
main{display:grid;grid-template-columns:290px 1fr;min-height:calc(100vh - 70px)}
aside{padding:20px;border-right:1px solid var(--line);background:#fff}
section{padding:20px 24px}
fieldset{border:1px solid var(--line);border-radius:6px;margin:0 0 16px;padding:12px}
legend{font-size:12px;color:var(--muted);padding:0 6px}
label{display:block;font-size:14px;padding:2px 0;cursor:pointer}
input[type=number]{width:78px;padding:4px 6px;border:1px solid var(--line);border-radius:4px}
button{width:100%;padding:11px;border:0;border-radius:6px;background:var(--accent);
color:#fff;font-size:15px;cursor:pointer}
button:disabled{background:#9aa8b6;cursor:progress}
.fig{margin:0 0 26px;background:#fff;border:1px solid var(--line);border-radius:8px;padding:14px}
.fig img{width:100%;height:auto;display:block}
.fig h3{margin:0 0 10px;font-size:14px;color:var(--muted);font-weight:600}
#status{color:var(--muted);font-size:14px}
.small{font-size:12px;color:var(--muted)}
</style></head><body>
<header><h1>特許分析</h1><div class="sub" id="head"></div></header>
<main>
<aside>
  <fieldset><legend>会社</legend><div id="cos"></div></fieldset>
  <fieldset><legend>期間（出願年）</legend>
    <input type="number" id="y0"> 〜 <input type="number" id="y1">
    <div class="small" id="yrange"></div>
  </fieldset>
  <fieldset><legend>グラフ</legend>
    <label><input type="checkbox" id="allm" checked> すべて</label>
    <div id="mets"></div></fieldset>
  <button id="go">グラフを作る</button>
</aside>
<section><div id="status">左で条件を選んで「グラフを作る」を押してください。</div>
<div id="figs"></div></section>
</main>
<script>
let META = null;
const $ = s => document.querySelector(s);
async function boot(){
  META = await (await fetch('/api/meta')).json();
  $('#head').textContent = `対象 ${Object.keys(META.companies).length} 社 / `
    + `出願年 ${META.years[0]}–${META.years[META.years.length-1]}`;
  $('#cos').innerHTML = Object.entries(META.companies).map(([id,n]) =>
    `<label><input type="checkbox" class="co" value="${id}" checked> ${n}</label>`).join('');
  $('#mets').innerHTML = META.metrics.map(m =>
    `<label><input type="checkbox" class="me" value="${m.id}" checked> ${m.label}</label>`).join('');
  $('#y0').value = META.years[0]; $('#y1').value = META.years[META.years.length-1];
  $('#yrange').textContent = `収録範囲 ${META.years[0]}–${META.years[META.years.length-1]}`;
  $('#allm').onchange = e =>
    document.querySelectorAll('.me').forEach(c => c.checked = e.target.checked);
}
$('#go').onclick = async () => {
  const b = $('#go'); b.disabled = true; b.textContent = '作成中…';
  $('#status').textContent = '集計しています…'; $('#figs').innerHTML = '';
  const q = new URLSearchParams();
  document.querySelectorAll('.co:checked').forEach(c => q.append('company', c.value));
  document.querySelectorAll('.me:checked').forEach(c => q.append('metric', c.value));
  q.set('y0', $('#y0').value); q.set('y1', $('#y1').value);
  try{
    const r = await (await fetch('/api/render?' + q)).json();
    if(r.message){ $('#status').textContent = r.message; }
    else{
      $('#status').textContent =
        `${r.rows.toLocaleString()} 行 / ${r.companies.join('・')} / グラフ ${r.figures.length} 枚`;
      $('#figs').innerHTML = r.figures.map(f =>
        `<div class="fig"><h3>${f.replace('.png','')}</h3>`
        + `<img src="/fig/${f}?t=${Date.now()}"></div>`).join('');
    }
  }catch(e){ $('#status').textContent = 'エラー: ' + e; }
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

    def do_GET(self) -> None:  # noqa: N802
        u = urlparse(self.path)
        q = parse_qs(u.query)
        if u.path in ("/", "/index.html"):
            return self._send(PAGE.encode("utf-8"), "text/html; charset=utf-8")
        if u.path == "/api/meta":
            return self._send(json.dumps({
                "companies": _STATE["companies"],
                "years": _STATE["years"],
                "metrics": _metrics(),
            }, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")
        if u.path == "/api/render":
            with _LOCK:                      # 同時実行でグラフを消し合わないように
                res = _render(
                    q.get("company", []),
                    int(q.get("y0", [_STATE["years"][0]])[0]),
                    int(q.get("y1", [_STATE["years"][-1]])[0]),
                    q.get("metric", []),
                )
            return self._send(json.dumps(res, ensure_ascii=False).encode("utf-8"),
                              "application/json; charset=utf-8")
        if u.path.startswith("/fig/"):
            f = _STATE["out"] / "figures" / Path(u.path[5:]).name
            if f.exists():
                return self._send(f.read_bytes(), "image/png")
        self.send_error(404)

    def log_message(self, *a) -> None:       # アクセスログは出さない
        pass


def main() -> int:
    print("マスターを読み込んでいます…", flush=True)
    _STATE.update(_load())
    print(f"  {_STATE['frame'].height:,} 行 / {len(_STATE['companies'])} 社 / "
          f"出願年 {_STATE['years'][0]}–{_STATE['years'][-1]}", flush=True)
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
