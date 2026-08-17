"""記事図版をまとめて作る。

    set PATENTPIPE_SETTINGS=config\\settings.real.yaml
    python scripts/build_article_figures.py                # 既定(グループ含む)で全図
    python scripts/build_article_figures.py --only G1 G5   # 図を選ぶ
    python scripts/build_article_figures.py --scope solo   # 単体のみ
    python scripts/build_article_figures.py --unmapped     # 対応表を育てる材料
"""
from __future__ import annotations

import traceback
from pathlib import Path

import polars as pl

from ..config import Settings
from ..viz import _setup_font
from ..viz import style
from . import segments as seg
from .context import ArticleConfig, ArticleContext, build_context
from .registry import FigureResult, all_figures, get_figure

from . import figures  # noqa: F401  ← import した瞬間に各図が register される

_INDEX_CSS = """
  :root { --surface:#fcfcfb; --ink:#0b0b0b; --ink2:#52514e; --line:#e1e0d9; }
  body { margin:0; padding:32px; background:#f9f9f7; color:var(--ink);
         font-family:"BIZ UDPGothic","Yu Gothic UI","Segoe UI",system-ui,sans-serif; }
  h1 { font-size:20px; margin:0 0 4px; }
  p.lead { color:var(--ink2); font-size:13px; margin:0 0 20px; }
  .note { background:#fdf1ea; border:1px solid #eb6834; color:#8a3a12;
          padding:10px 14px; border-radius:8px; font-size:13px; margin:0 0 12px;
          line-height:1.7; }
  .grid { display:grid; gap:24px; grid-template-columns:1fr; max-width:1100px; }
  figure { margin:0; background:var(--surface); border:1px solid var(--line);
           border-radius:10px; padding:16px; }
  figcaption { font-size:14px; font-weight:700; margin-bottom:10px; }
  figcaption span { display:block; font-weight:400; color:var(--ink2);
                    font-size:12px; margin-top:3px; line-height:1.6; }
  img { width:100%; height:auto; display:block; }
  .warn { color:#8a3a12; font-size:12px; margin-top:8px; line-height:1.6; }
"""


def _write_index(ctx: ArticleContext, made: list[tuple[str, str, FigureResult]]) -> Path:
    cards = []
    for key, title, res in made:
        png = next((p for p in res.paths if p.suffix == ".png"), None)
        if png is None:
            continue
        warn = ""
        if res.warnings:
            warn = ('<p class="warn">⚠ ' +
                    "<br>".join(w.replace("&", "&amp;").replace("<", "&lt;")
                                for w in res.warnings) + "</p>")
        cards.append(
            f'  <figure><figcaption>{key}. {title}'
            f'<span>{res.caption}</span></figcaption>'
            f'<img src="figures/{png.name}" alt="{title}">{warn}</figure>')

    notes = ""
    if ctx.notes:
        notes = '<p class="note">' + "<br>".join(ctx.notes) + "</p>"

    html = f"""<!doctype html>
<html lang="ja"><head><meta charset="utf-8">
<title>{ctx.config.company} 記事図版</title><style>{_INDEX_CSS}</style></head><body>
<h1>{ctx.config.company} 記事図版（{ctx.scope_label}）</h1>
<p class="lead">出願日ベース ／ {ctx.years[0]}–{ctx.years[-1]}年 ／
{ctx.incomplete_from}年以降は未確定（公開まで最長18ヶ月）。
入稿用の PNG(300dpi) と SVG、対応CSVは同じフォルダに出ています。</p>
{notes}
<div class="grid">
{chr(10).join(cards)}
</div></body></html>
"""
    p = ctx.config.out_dir() / "index.html"
    p.write_text(html, encoding="utf-8")
    return p


def build(cfg: ArticleConfig, settings: Settings | None = None,
          scope: str = "group", only: list[str] | None = None,
          rebuild: bool = False) -> ArticleContext:
    settings = settings or Settings.load()
    style.apply_base_rc()
    if not _setup_font():
        print("[article] ⚠ 日本語フォントが無い。記事用の図は日本語が要る。中断する。")
        raise RuntimeError("日本語フォント未検出")

    ctx = build_context(cfg, settings, scope=scope, rebuild=rebuild)
    print(f"[article] {cfg.company}（{ctx.scope_label}） "
          f"{ctx.frame.height:,}行 / {ctx.years[0]}–{ctx.years[-1]}年")
    for n in ctx.notes:
        print(f"[article] ※ {n}")

    figs = [get_figure(k) for k in only] if only else all_figures()
    made: list[tuple[str, str, FigureResult]] = []
    for f in figs:
        try:
            res: FigureResult = f.fn(ctx)
        except Exception as e:
            print(f"[article] ✗ {f.key} {f.title}: {type(e).__name__}: {e}")
            traceback.print_exc()
            continue
        if res is None:
            print(f"[article] – {f.key} {f.title}: この記事では描けない（スキップ）")
            continue
        csv = ctx.csv_dir() / f"{f.key.lower()}_{_slug(f.title)}.csv"
        res.table.write_csv(csv)
        print(f"[article] ✓ {f.key} {f.title}")
        for p in res.paths:
            print(f"          {p}")
        print(f"          {csv}")
        for w in res.warnings:
            print(f"          ⚠ {w}")
        made.append((f.key, f.title, res))

    if made:
        print(f"[article] 一覧: {_write_index(ctx, made)}")
    return ctx


def _slug(s: str) -> str:
    keep = "".join(c if c.isalnum() else "_" for c in s)
    return keep.strip("_")[:40]


def report_unmapped(cfg: ArticleConfig, settings: Settings | None = None,
                    scope: str = "group") -> pl.DataFrame:
    """対応表に足すべきサブクラスを件数順に出す（`--unmapped`）。"""
    settings = settings or Settings.load()
    ctx = build_context(cfg, settings, scope=scope, with_national=False)
    got = seg.unmapped_subclasses(ctx.frame, ctx.smap, top=40)
    tot = ctx.frame.unique(subset=["application_number"]).height
    print(f"「その他」に落ちているサブクラス（母数 {tot:,}件）")
    print(f"  config/segments/{cfg.segment_map}.yaml に足すと構成比が変わる")
    for sc, n, ex in got.iter_rows():
        print(f"  {sc}  {n:6,}件  例: {str(ex)[:44]}")
    return got
