"""マスター → 派生ビュー → 指標 → グラフ が通ることを確かめる。

## なぜ要るか
「マスターに入れた」と「グラフが出る」は別。
間に派生ビュー層(`views.py`)があり、既存17指標は**横持ち1枚**を前提に書かれている。
スキーマを何度も足したので、その契約が崩れていないかを**実際に絵まで出して**確認する。

本番マスターは構築中に触れないので、
**現在のスキーマ定義そのまま**の小さなマスターを作って通す。
列やテーブルを足したときにここが落ちれば、契約が壊れたと分かる。

    python scripts/verify_master_to_graph.py
"""
from __future__ import annotations

import dataclasses
import shutil
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import polars as pl  # noqa: E402

from patentpipe import schema as sch  # noqa: E402
from patentpipe import views  # noqa: E402
from patentpipe.config import Settings, load_companies  # noqa: E402

OUT = Path(__file__).resolve().parents[1] / "data" / "work_verify"


def _write(work: Path, table: str, rows: list[dict], year: int = 2020) -> None:
    """現在のスキーマ定義に合わせて1パーティション書く。"""
    tbl = sch.get(table)
    want = {c.name: c.dtype for c in tbl.columns}
    df = pl.DataFrame(rows, infer_schema_length=None)
    for col, dtype in want.items():
        if col not in df.columns:
            df = df.with_columns(pl.lit(None, dtype=dtype).alias(col))
        else:
            df = df.with_columns(pl.col(col).cast(dtype, strict=False))
    d = sch.table_dir(work, table)
    d = d / f"application_year={year}" if tbl.partition_by else d
    d.mkdir(parents=True, exist_ok=True)
    df.select(list(want)).write_parquet(d / "data.parquet")


def main() -> int:
    companies = load_companies()
    if not companies:
        print("companies.yaml に対象社がありません")
        return 2
    target = companies[0]
    print(f"対象社: {target.name} ({target.company_id})")

    shutil.rmtree(OUT, ignore_errors=True)
    settings = dataclasses.replace(Settings.load(), ssd_work=OUT, output=OUT / "output")

    apps, applicants, cls, inv = [], [], [], []
    for i in range(1, 25):
        num = f"2020{i:06d}"
        apps.append({
            "application_number": num, "application_year": 2020, "law_cd": "1",
            "application_date": date(2020, 1 + i % 12, 10),
            "publication_number": f"2021{i:06d}", "publication_date": date(2021, 7, 10),
            "registration_number": (f"7{i:06d}" if i % 3 else None),
            "registration_date": (date(2023, 3, 1) if i % 3 else None),
            "invention_title": f"テスト発明{i}",
            "final_disposition": "1" if i % 3 else "2",
            "claim_count": 5 + i % 7,
            "source": "seiri:appm", "ingested_at": "2019-09-25",
        })
        applicants.append({
            "application_number": num, "application_year": 2020, "law_cd": "1",
            "seq": 1, "applicant_name": target.name, "applicant_id": "000000001",
            "is_representative": True, "source": "seiri:appm", "ingested_at": "2019-09-25",
        })
        for j, code in enumerate(("C08J7/04", "G02B5/30", "H01L21/00")[: 1 + i % 3]):
            cls.append({
                "application_number": num, "application_year": 2020, "law_cd": "1",
                "scheme": "ipc", "code": code, "kind": "unexamined",
                "is_primary": j == 0, "source": "seiri:appm", "ingested_at": "2019-09-25",
            })
        for k in range(1, 1 + i % 4):
            inv.append({
                "application_number": num, "application_year": 2020, "law_cd": "1",
                "seq": k, "inventor_name": f"発明者{k}",
                "source": "seiri:appm", "ingested_at": "2019-09-25",
            })

    _write(settings.ssd_work, "applications", apps)
    _write(settings.ssd_work, "applicants", applicants)
    _write(settings.ssd_work, "classifications", cls)
    _write(settings.ssd_work, "inventors", inv)
    print(f"仮マスター: 出願{len(apps)} / 出願人{len(applicants)} / "
          f"分類{len(cls)} / 発明者{len(inv)}")

    # --- 1. マスター → 派生ビュー ---------------------------------------
    frame = views.company_frame(settings)
    assert list(frame.columns) == views.COMPANY_FRAME_COLUMNS, "列構成が契約とズレた"
    print(f"派生ビュー: {frame.height} 行 / {len(frame.columns)} 列  ✓契約どおり")

    # --- 2. 指標 --------------------------------------------------------
    from patentpipe import analyze as analyze_pkg

    results = analyze_pkg.run_metrics(settings)
    print(f"指標: {len(results)} 本の表を生成")
    for name in sorted(results)[:6]:
        print(f"    {name}: {results[name].height} 行")

    # --- 3. グラフ ------------------------------------------------------
    from patentpipe import provenance
    from patentpipe.viz import generate_figures

    prov = provenance.build(settings, field_id=None, metrics=list(results))
    generate_figures(results, settings, out_base=settings.output,
                     field_id="all", field_name="全分野", prov=prov)
    figs = sorted((settings.output / "figures").glob("*.png"))
    print(f"グラフ: {len(figs)} 枚")
    for f in figs[:8]:
        print(f"    {f.name}  {f.stat().st_size / 1024:,.0f}KB")
    print(f"\n出力先: {settings.output / 'figures'}")
    return 0 if figs else 1


if __name__ == "__main__":
    sys.exit(main())
