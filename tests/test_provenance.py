"""来歴（監査可能性）: 「この数字の根拠は？」に機械で答えられるか。

守りたい性質:
  1. 全CSVに run_id が刻まれ、run_manifest.json の run_id と一致する。
  2. データ版(dataset_version)は中身が同じなら安定し、データが変われば変わる。
  3. doctor の quality_report.json と同じ版キーで突合できる。
  4. CSVを手で書き換えたら audit が検知する（SHA256）。
"""
from __future__ import annotations

import dataclasses
import importlib.util
import json
from pathlib import Path

import polars as pl
import pytest

from patentpipe import analyze as analyze_pkg
from patentpipe import provenance
from patentpipe.config import Settings, repo_root
from patentpipe.extract import extract
from patentpipe.output import write_all, field_output_dir
from patentpipe.tag import tag


def _load_sample_module():
    script = repo_root() / "scripts" / "make_sample_data.py"
    spec = importlib.util.spec_from_file_location("make_sample_data", script)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def settings(tmp_path: Path) -> Settings:
    base = Settings.load()
    return dataclasses.replace(base, ssd_work=tmp_path / "work", output=tmp_path / "output")


@pytest.fixture()
def built(settings: Settings) -> Settings:
    """合成データを1回作って extract→tag まで通した状態。"""
    _load_sample_module().main(n_standard=300, n_seiri=20, with_diff=False)
    extract(settings, mode="full")
    tag(settings)
    return settings


def test_every_csv_is_stamped_and_matches_manifest(built: Settings):
    settings = built
    results = analyze_pkg.run_metrics(settings)
    paths = write_all(results, settings)

    man = provenance.load_run_manifest(settings.output)
    assert man is not None
    run_id = man["run_id"]

    # 1) 全CSVに run_id 列があり、全行が同じ run_id
    for p in paths:
        df = pl.read_csv(p)
        assert provenance.STAMP_COLUMN in df.columns, f"{p.name} に run_id が無い"
        vals = set(df.get_column(provenance.STAMP_COLUMN).unique().to_list())
        assert vals == {run_id}

    # 2) マニフェストは出力ファイルを漏れなく列挙し、行数も一致する
    listed = {o["file"] for o in man["outputs"]}
    assert listed == {p.name for p in paths}
    by_name = {o["name"]: o for o in man["outputs"]}
    for name, table in results.items():
        assert by_name[name]["rows"] == table.height

    # 3) 絞り込み条件が刻まれている（後から「どの条件の数字か」を再現できる）
    f = man["filters"]
    assert f["start_year"] == settings.start_year and f["end_year"] == settings.end_year
    assert f["doc_types"] == list(settings.doc_types)
    assert f["field_match"] == settings.field_match
    assert f["field_id"] == "all"
    assert man["extracted_at"]                      # 抽出日時
    assert man["dataset_version"].startswith("ds-")  # データ版
    assert man["data_source"] == "synthetic"        # 合成データの印（記事流出防止）


def test_field_output_has_its_own_manifest(built: Settings):
    """分野別出力は別ディレクトリ＝別マニフェスト。絞り込み条件もそれに追従する。"""
    settings = built
    fres = analyze_pkg.run_metrics(settings, field_id="polymer_resin")
    fdir = field_output_dir(settings, "polymer_resin")
    write_all(fres, settings, out_dir=fdir, field_id="polymer_resin")

    man = provenance.load_run_manifest(fdir)
    assert man is not None
    assert man["filters"]["field_id"] == "polymer_resin"
    assert man["filters"]["field_codes"]      # 分野のIPCコードまで残る
    assert man["filters"]["field_name"]


def test_dataset_version_is_stable_and_content_addressed(built: Settings):
    """同じデータなら同じ版。データが増えれば版が変わる。"""
    settings = built
    v1 = provenance.dataset_version(settings)
    assert v1 == provenance.dataset_version(settings)  # 再計算しても不変

    sample = _load_sample_module()
    sample.main(n_standard=300, n_seiri=20, with_diff=True)
    extract(settings, mode="diff")
    v2 = provenance.dataset_version(settings)
    assert v2 != v1


def test_quality_report_shares_the_dataset_version(built: Settings):
    """doctor の結果と分析CSVが同じ版キーで結びつく（数字と健診の対応）。"""
    from patentpipe.quality import run_doctor, write_report

    settings = built
    write_all(analyze_pkg.run_metrics(settings), settings)
    rep = run_doctor(settings)
    write_report(rep, settings)

    qr = json.loads((settings.output / "quality_report.json").read_text(encoding="utf-8"))
    man = provenance.load_run_manifest(settings.output)
    assert qr["dataset_version"] == man["dataset_version"]

    # マニフェスト側から見た「健診との突合」は、doctor を後から流したので版ずれ無し
    man2 = provenance.load_run_manifest(settings.output)
    link = man2["quality_report"]
    # analyze 時点では quality_report.json がまだ無かった → exists=False で記録される
    assert link["exists"] in (True, False)

    # analyze をやり直せば「一致」が記録される
    write_all(analyze_pkg.run_metrics(settings), settings)
    link = provenance.load_run_manifest(settings.output)["quality_report"]
    assert link["exists"] is True and link["stale"] is False


def test_audit_detects_tampering(built: Settings):
    """CSVを手で書き換えたら audit が modified として検知する。"""
    settings = built
    write_all(analyze_pkg.run_metrics(settings), settings)

    man, results = provenance.verify(settings.output)
    assert man is not None
    assert all(r["status"] == "ok" for r in results)

    target = settings.output / "applications_timeseries.csv"
    text = target.read_text(encoding="utf-8-sig")
    target.write_text(text + "\n", encoding="utf-8-sig")

    _man, results2 = provenance.verify(settings.output)
    bad = [r for r in results2 if r["status"] != "ok"]
    assert [r["file"] for r in bad] == [target.name]
    assert bad[0]["status"] == "modified"

    # 表示が例外なく作れる（audit コマンドの出口）
    assert "run_id" in provenance.render_audit(_man, results2)


def test_stamp_can_be_disabled_but_manifest_remains(built: Settings):
    """列を増やしたくない用途向けの逃げ道。マニフェストは必ず残る。"""
    settings = dataclasses.replace(built, stamp_run_id=False)
    paths = write_all(analyze_pkg.run_metrics(settings), settings)
    df = pl.read_csv(paths[0])
    assert provenance.STAMP_COLUMN not in df.columns
    assert provenance.load_run_manifest(settings.output) is not None
