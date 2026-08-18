"""グラフの見た目を直すための**速い反復ループ**。

指標の計算（＝マスターを読む部分）は60秒かかるが、見た目の修正には関係ない。
そこで指標の結果をParquetに焼いておき、**描画だけ**を回せるようにする。

    # 1回だけ: 実データから指標を計算してキャッシュ（60秒）
    set PATENTPIPE_SETTINGS=config\\settings.real.yaml
    python scripts/figs_from_cache.py --build "富士フイルム -ビジネス" "日東電工" ...

    # 以降: 描画だけ（2秒）。viz/ を直すたびにこれを回して目で見る
    python scripts/figs_from_cache.py --out output/review

キャッシュは `output/_metric_cache/` に置く。
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import polars as pl  # noqa: E402

from patentpipe.config import Settings  # noqa: E402

DEFAULT_SERIES = [
    "[富士フイルム] 富士フイルム -ビジネスイノベーション",
    "[日東電工] 日東電工",
    "[住友化学] =住友化学",
    "[東レ] 東レ -エンジニアリング",
    "[三井化学] 三井化学",
]


def cache_dir(settings: Settings) -> Path:
    return settings.output / "_metric_cache"


def build(settings: Settings, lines: list[str]) -> dict[str, pl.DataFrame]:
    from patentpipe import views, webapp
    from patentpipe.analyze.registry import AnalysisContext, get_metric

    webapp._STATE.update(webapp._load())
    series = [s for s in webapp.resolve(lines, suggest=False) if s.names]
    print(f"系列 {len(series)}: " + " / ".join(f"{s.label}({len(s.names)}名)" for s in series))

    t0 = time.time()
    frame = views.build_company_frame_for_names(
        settings,
        [(n, s.sid) for s in series for n in s.names],
        {s.sid: s.label for s in series},
    )
    print(f"フレーム {frame.height:,} 行 / {time.time() - t0:.1f}s")

    ctx = AnalysisContext(company_frame=frame, settings=settings, tagged_parquet=None,
                          field_id="all", field_name="全分野")
    results: dict[str, pl.DataFrame] = {}
    for m in ("applications_timeseries", "ipc_composition", "portfolio", "lead_time",
              "grant_lead_time", "inventor_concentration", "problem_solution",
              "tech_lifecycle", "rights_lifecycle", "watchlist"):
        try:
            for name, table in get_metric(m)(ctx).items():
                results[name] = table.with_columns(
                    pl.lit("all").alias("field"), pl.lit("全分野").alias("field_name")
                ).select(["field", "field_name", *table.columns])
        except LookupError:
            continue

    d = cache_dir(settings)
    d.mkdir(parents=True, exist_ok=True)
    for f in d.glob("*.parquet"):
        f.unlink()
    for name, table in results.items():
        table.write_parquet(d / f"{name}.parquet")
    # 系列の並び（＝色）も保存しないと、描き直すたびに色が変わる
    (d / "series.txt").write_text("\n".join(s.sid for s in series), encoding="utf-8")
    print(f"キャッシュ {len(results)} 表 → {d}")
    return results


def load(settings: Settings) -> tuple[dict[str, pl.DataFrame], list[str]]:
    d = cache_dir(settings)
    files = sorted(d.glob("*.parquet"))
    if not files:
        raise SystemExit(f"キャッシュがありません。先に --build してください: {d}")
    order = (d / "series.txt")
    ids = order.read_text(encoding="utf-8").split() if order.exists() else []
    return {f.stem: pl.read_parquet(f) for f in files}, ids


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--build", action="store_true", help="指標を計算し直してキャッシュする")
    ap.add_argument("--out", default="output/review", help="PNGの出力先")
    ap.add_argument("series", nargs="*", help="--build のときの検索式（1つ=1系列）")
    a = ap.parse_args(argv)

    settings = Settings.load()
    if a.build:
        build(settings, a.series or DEFAULT_SERIES)

    from patentpipe import provenance
    from patentpipe.viz import generate_figures, style

    results, ids = load(settings)
    style.set_company_order(ids)
    out = Path(a.out)
    t0 = time.time()
    prov = provenance.build(settings, field_id=None, metrics=list(results),
                            companies=ids, extra_filters={"review": True})
    paths = generate_figures(results, settings, out_base=out,
                             field_id="all", field_name="全分野", prov=prov)
    print(f"\n{len(paths)} 枚 / {time.time() - t0:.1f}s → {out / 'figures'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
