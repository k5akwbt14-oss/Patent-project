"""通しテスト: generate → extract(full) → tag → analyze、および差分upsert。

実行: pytest （pyproject の pythonpath=src により patentpipe を解決）
"""
from __future__ import annotations

import dataclasses
import importlib.util
from pathlib import Path

import polars as pl
import pytest

from patentpipe.config import Settings, repo_root
from patentpipe.extract import extract, load_canonical_lazy, canonical_dir, load_manifest
from patentpipe.tag import tag, load_tagged
from patentpipe import analyze as analyze_pkg
from patentpipe.output import write_all


def test_company_matcher_avoids_false_positives():
    """名寄せ: 短社名の緩い部分一致で他社を誤って拾わないこと。"""
    from patentpipe.config import load_companies
    from patentpipe.normalize import CompanyMatcher

    m = CompanyMatcher(load_companies())

    # 正しくマッチする（完全一致・法人格/旧名/英字）
    assert m.match_one("東レ株式会社") == "toray"
    assert m.match_one("東洋レーヨン") == "toray"          # 旧名
    assert m.match_one("日東電工株式会社") == "nitto_denko"
    assert m.match_one("Sumitomo Chemical Co., Ltd.") == "sumitomo_chemical"
    assert m.match_one("東レ・ダウコーニング株式会社") == "toray"  # 子会社→親へ統合

    # 誤マッチしない（"東レ"等の短キーが無関係社名の一部に埋まっていても拾わない）
    assert m.match_one("東和薬品株式会社") is None
    assert m.match_one("三菱化学株式会社") is None       # "三井化学"と別
    assert m.match_one("日立製作所") is None
    assert m.match_one("東京エレクトロン株式会社") is None
    assert m.match_one("") is None


def _load_sample_module():
    script = repo_root() / "scripts" / "make_sample_data.py"
    spec = importlib.util.spec_from_file_location("make_sample_data", script)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def settings(tmp_path: Path) -> Settings:
    """既定設定を読み、作業/出力先だけ一時ディレクトリへ振り替える。"""
    base = Settings.load()
    return dataclasses.replace(
        base,
        ssd_work=tmp_path / "work",
        output=tmp_path / "output",
    )


def _canonical_rows(settings: Settings) -> int:
    return load_canonical_lazy(settings).collect().height


def test_full_pipeline_and_diff(settings: Settings):
    sample = _load_sample_module()

    # --- 初回フル ---
    sample.main(n_standard=500, n_seiri=40, with_diff=False)
    extract(settings, mode="full")
    tag(settings)
    results = analyze_pkg.run_metrics(settings)
    paths = write_all(results, settings)

    # 期待する2種＋追加指標のCSVが出ている
    names = {p.stem for p in paths}
    assert "applications_timeseries" in names
    assert "ipc_composition" in names
    assert "lead_time" in names

    # CSVは UTF-8 BOM 付き（Excel文字化け防止）
    ts_csv = settings.output / "applications_timeseries.csv"
    with ts_csv.open("rb") as f:
        assert f.read(3) == b"\xef\xbb\xbf"

    tagged = load_tagged(settings)
    # 対象5社が集計に現れる（横比較可能）
    assert tagged.select("company_id").n_unique() >= 4
    assert tagged.height > 0

    # --- 指標②: IPC/FI構成比は (basis, ipc_basis, scheme, company, year) で合計≈1.0 ---
    ipc = results["ipc_composition"]
    assert ipc.height > 0
    # basis(application|publication) と ipc_basis(primary|all) が両方出ている
    assert set(ipc.get_column("basis").unique().to_list()) == {"application", "publication"}
    assert set(ipc.get_column("ipc_basis").unique().to_list()) == {"primary", "all"}
    grp = ipc.group_by(["basis", "ipc_basis", "scheme", "company_id", "year"]).agg(
        pl.col("ratio").sum().alias("s")
    )
    assert grp.select((pl.col("s") - 1.0).abs().max()).item() < 1e-6

    # --- 指標①: 出願年/公開年 両基準がある。単独/共同内訳の比率は company×year で ≈1.0 ---
    ts = results["applications_timeseries"]
    assert set(ts.get_column("basis").unique().to_list()) == {"application", "publication"}
    sj = results["applications_solo_joint"]
    sgrp = sj.group_by(["basis", "company_id", "year"]).agg(pl.col("ratio").sum().alias("s"))
    assert sgrp.select((pl.col("s") - 1.0).abs().max()).item() < 1e-6

    # --- 指標③: リードタイムは非負・妥当範囲(0〜120ヶ月) ---
    lt = results["lead_time"]
    assert lt.height > 0
    assert lt.select(pl.col("lead_time_months_min").min()).item() >= 0
    assert lt.select(pl.col("lead_time_months_max").max()).item() <= 120
    # median <= mean+誤差 のような分布妥当性ではなく、単純に非負を担保
    assert lt.select(pl.col("lead_time_months_median").min()).item() >= 0

    # ウォッチリスト（本文取得の入口）が出る
    assert "watchlist" in names

    # --- 個人依存度（キーパーソン）: シェアは[0,1]、HHIは(0,1] ---
    ic = results["inventor_concentration"]
    assert ic.height > 0
    for col in ("top1_share", "top5_share", "hhi"):
        assert ic.select(pl.col(col).min()).item() >= 0.0
        assert ic.select(pl.col(col).max()).item() <= 1.0
    assert ic.select(pl.col("hhi").min()).item() > 0.0
    # top1_share <= top5_share（上位1は上位5に含まれる）
    assert ic.filter(pl.col("top1_share") > pl.col("top5_share") + 1e-9).height == 0
    # 発明者の実名列は出力に含めない（プライバシー: 集約値のみ。n_inventorsは人数=集約値でOK）
    assert "inventor_names" not in ic.columns
    assert "inventor" not in ic.columns
    # rank系4列は合計≈1.0（4桁丸め誤差を許容）、cr3>=top1_share
    rk = ["rank1_share", "rank2_3_share", "rank4_5_share", "others_share"]
    assert ic.select((pl.sum_horizontal(rk) - 1.0).abs().max()).item() < 1e-3
    assert ic.filter(pl.col("cr3") < pl.col("top1_share") - 1e-9).height == 0

    # --- 個人依存度 分布(パレート用): 匿名ランク・累積単調増加・最終=1.0・実名なし ---
    dist = results["inventor_distribution"]
    assert dist.height > 0
    assert "inventor" not in dist.columns  # 実名列なし（inventor_rank は匿名番号でありOK）
    assert "inventor_names" not in dist.columns
    for _cid, g in dist.group_by("company_id"):
        cs = g.sort("inventor_rank").get_column("cumulative_share").to_list()
        assert all(b >= a - 1e-9 for a, b in zip(cs, cs[1:]))  # 単調増加
        assert abs(cs[-1] - 1.0) < 1e-6                          # 最終=1.0

    # --- 技術ポートフォリオ: rta>0、count合計整合、rta算術、CSV生成 ---
    pf = results["portfolio"]
    assert pf.height > 0
    assert {"field", "ipc_subclass"} <= set(pf.get_column("tech_axis").unique().to_list())
    assert pf.select(pl.col("rta").drop_nulls().min()).item() > 0.0
    # ipc_subclass 軸: 各特許=1サブクラス → count合計 == 有効ipc_primary件数
    cframe = analyze_pkg.build_company_frame(settings)
    valid = cframe.filter(
        pl.col("ipc_primary").is_not_null() & (pl.col("ipc_primary").str.len_chars() >= 4)
    ).height
    sub = pf.filter(pl.col("tech_axis") == "ipc_subclass")
    assert sub.select(pl.col("count").sum()).item() == valid
    # rta 算術: (count/company_total)/(all_count_t/all_total)
    r = sub.row(0, named=True)
    company_total = cframe.filter(pl.col("company_id") == r["company_id"]).height
    all_total = cframe.height
    all_count_t = sub.filter(pl.col("tech_code") == r["tech_code"]).select(pl.col("count").sum()).item()
    expected_rta = (r["count"] / company_total) / (all_count_t / all_total)
    assert abs(expected_rta - r["rta"]) < 1e-3

    # --- グラフ生成が例外なく走り、PNGが出る（新チャート含む）---
    from patentpipe.viz import generate_figures

    figs = generate_figures(results, settings)
    assert len(figs) >= 1
    assert all(p.exists() and p.suffix == ".png" for p in figs)
    fignames = {p.name for p in figs}
    assert "inventor_dependence_stacked.png" in fignames
    assert "inventor_cr3_ranking.png" in fignames
    assert any(n.startswith("inventor_pareto_") for n in fignames)
    assert "portfolio_rta_heatmap.png" in fignames

    # --- 分野(技術セグメント)フィルタ ---
    from patentpipe.analyze import apply_field_filter
    from patentpipe.config import get_field
    from patentpipe.output import field_output_dir

    fld = get_field("polymer_resin")
    assert fld is not None
    prim_n = apply_field_filter(cframe, fld, "primary").height
    any_n = apply_field_filter(cframe, fld, "any").height
    assert prim_n <= cframe.height          # 分野で絞ると全体以下
    assert any_n >= prim_n                    # any は primary 以上のメンバー

    fres = analyze_pkg.run_metrics(settings, field_id="polymer_resin")
    # 分野内でも IPC構成比の比率合計≈1
    fipc = fres["ipc_composition"]
    fg = fipc.group_by(["basis", "ipc_basis", "scheme", "company_id", "year"]).agg(
        pl.col("ratio").sum().alias("s")
    )
    if fg.height:
        assert fg.select((pl.col("s") - 1.0).abs().max()).item() < 1e-6
    # 件数は全体以下
    assert (
        fres["applications_timeseries"].select(pl.col("count").sum()).item()
        <= results["applications_timeseries"].select(pl.col("count").sum()).item()
    )
    # 分野別 output/fields/<id>/ が生成される
    fdir = field_output_dir(settings, "polymer_resin")
    write_all(fres, settings, out_dir=fdir)
    assert (fdir / "ipc_composition.csv").exists()
    assert (fdir / "portfolio.csv").exists()
    # meta 列に分野名が入る
    assert fres["applications_timeseries"].get_column("field")[0] == "polymer_resin"

    rows_before = _canonical_rows(settings)

    # --- 差分 upsert ---
    meta = sample.main(n_standard=500, n_seiri=40, with_diff=True)
    diff_new = meta["diff_new"]
    updated_ids = meta["updated_app_nums"]
    assert diff_new > 0 and len(updated_ids) > 0

    extract(settings, mode="diff")
    rows_after = _canonical_rows(settings)

    # upsert: 新規 diff_new 件だけ純増（更新は件数を増やさない）
    assert rows_after - rows_before == diff_new

    # 既存案件が「更新」されている（タイトルに（更新）が付く）
    canon = load_canonical_lazy(settings).collect()
    updated = canon.filter(pl.col("application_number").is_in(updated_ids))
    assert updated.height == len(updated_ids)
    assert updated.filter(pl.col("invention_title").str.contains("（更新）")).height == len(updated_ids)

    # 権利移転布石: 先頭2件は出願人変更 → rights_transfer=True / prior_applicant_names 非空
    transferred = updated.filter(pl.col("rights_transfer"))
    assert transferred.height >= 1
    assert transferred.select(pl.col("prior_applicant_names").list.len().min()).item() >= 1

    # --- 二重取込防止（manifestで同一差分の再取込をスキップ）---
    rows_mid = _canonical_rows(settings)
    extract(settings, mode="diff")  # 同じ差分をもう一度
    rows_again = _canonical_rows(settings)
    assert rows_again == rows_mid  # 件数不変＝二重取込されていない

    # manifest に取込記録が残る（監査可能）
    manifest = load_manifest(settings)
    assert len(manifest["entries"]) > 0
