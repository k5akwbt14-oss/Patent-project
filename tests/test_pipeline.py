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


def _grant_frame() -> pl.DataFrame:
    """権利化リードタイム指標用の最小フレーム（tagged と同じ列を手で組む）。

    基準日 2020-06-30 を前提に、次の3グループを仕込む。
      A) 2011年出願 10件 … 8件が 30ヶ月で登録 / 2件は未登録   → 観測十分＝打ち切りでない
      B) 2011年出願  1件 … 登録日が 2025-01-01（基準日より後）→ 「未観測」扱いになるべき
      C) 2019年出願 10件 … 6件が 12ヶ月で登録 / 4件は未登録   → 観測不足＝打ち切り
    """
    rows = []

    def add(n: int, app: str, year: int, reg: str | None):
        for _ in range(n):
            rows.append(
                {
                    "company_id": "toray",
                    "company_name": "東レ",
                    "application_date": app,
                    "application_year": year,
                    "publication_date": app,
                    "registration_date": reg,
                    "ipc_codes": ["C08L"],
                    "fi_codes": ["C08J5/18"],
                    "ipc_primary": "C08L",
                    "fi_primary": "C08J5/18",
                }
            )

    add(8, "2011-03-01", 2011, "2013-09-01")   # A: 約30ヶ月
    add(2, "2011-03-01", 2011, None)           # A: 未登録
    add(1, "2011-03-01", 2011, "2025-01-01")   # B: 基準日より後の登録日
    add(6, "2019-03-01", 2019, "2020-03-01")   # C: 約12ヶ月
    add(4, "2019-03-01", 2019, None)           # C: 未登録
    return pl.DataFrame(rows)


def _grant_result(**cfg_overrides) -> pl.DataFrame:
    from patentpipe.analyze.grant_lead_time import grant_lead_time
    from patentpipe.analyze.registry import AnalysisContext

    cfg = {"as_of": "2020-06-30", "censor_quantile": 0.9, "horizons_months": [36, 60], "min_granted": 5}
    cfg.update(cfg_overrides)
    settings = dataclasses.replace(Settings.load(), grant_lead_time=cfg)
    ctx = AnalysisContext(company_frame=_grant_frame(), settings=settings)
    return grant_lead_time(ctx)["grant_lead_time"]


def test_grant_lead_time_handles_right_censoring():
    """近年出願の「まだ登録されていない」を打ち切りとして扱えているか。"""
    out = _grant_result()
    allseg = out.filter(pl.col("segment_id") == "all")
    y11 = allseg.filter((pl.col("cohort") == "year") & (pl.col("application_year") == 2011)).row(0, named=True)
    y19 = allseg.filter((pl.col("cohort") == "year") & (pl.col("application_year") == 2019)).row(0, named=True)

    # (d) 基準日より後の登録日は「未観測」＝未登録として数える（分母には残る）
    assert y11["application_count"] == 11
    assert y11["granted_count"] == 8
    assert abs(y11["grant_rate"] - 8 / 11) < 1e-3

    # (a) 権利化率の分母は「その年の全出願」。登録済みだけを分母にしない
    assert y19["application_count"] == 10 and y19["granted_count"] == 6

    # 主指標＝中央値。30ヶ月 / 12ヶ月がそれぞれ再現される（±1ヶ月は月長換算の誤差）
    assert abs(y11["grant_months_median"] - 30) <= 1.0
    assert abs(y19["grant_months_median"] - 12) <= 1.0
    assert y11["grant_months_p25"] <= y11["grant_months_median"] <= y11["grant_months_p75"]

    # (b) 打ち切りフラグ: 2019年出願は基準日まで6ヶ月しか見えていない → True
    assert y19["censored"] is True
    assert y11["censored"] is False
    assert y19["observable_months"] < y11["observable_months"]

    # ★バイアスそのものの再現: 打ち切り年だけ見ると「最近ほど速い」という誤読になる。
    #   フラグが無ければ 12ヶ月 < 30ヶ月 を「短縮した」と読んでしまう。
    assert y19["grant_months_median"] < y11["grant_months_median"]
    assert y19["grant_rate"] < y11["grant_rate"]  # 実際は登録がまだ出揃っていないだけ

    # (c) 観測窓が足りない年は「Nヶ月以内登録率」を出さない
    assert y19["granted_within_36m"] is None
    assert y11["granted_within_36m"] is not None
    assert abs(y11["granted_within_36m"] - 8 / 11) < 1e-3  # 30ヶ月<36ヶ月なので8件が該当

    # 通算行は打ち切り年(2019)を除いて作られる
    pooled = allseg.filter(pl.col("cohort") == "pooled").row(0, named=True)
    assert pooled["application_count"] == 11
    assert pooled["year_from"] == 2011 and pooled["year_to"] == 2011
    assert pooled["censored"] is False
    assert pooled["application_year"] is None


def test_grant_lead_time_segments_and_thin_cells():
    """事業(分野)軸が1つの表に同居すること、件数の薄いセルは統計値を出さないこと。"""
    out = _grant_result()
    # "all"(全分野) と 高分子・樹脂(C08) の両方が同じ表から引ける
    seg_ids = set(out.get_column("segment_id").to_list())
    assert "all" in seg_ids
    assert "polymer_resin" in seg_ids  # ipc_primary=C08L が fields.yaml の C08 に前方一致
    # 分野セグメントは全分野の部分集合（件数が超えることはない）
    a = out.filter((pl.col("segment_id") == "all") & (pl.col("cohort") == "pooled")).row(0, named=True)
    p = out.filter((pl.col("segment_id") == "polymer_resin") & (pl.col("cohort") == "pooled")).row(0, named=True)
    assert p["application_count"] <= a["application_count"]

    # min_granted を大きくすると、登録件数が足りないセルの中央値は null（件数列は残る）
    thin = _grant_result(min_granted=100)
    y11 = thin.filter(
        (pl.col("segment_id") == "all") & (pl.col("cohort") == "year") & (pl.col("application_year") == 2011)
    ).row(0, named=True)
    assert y11["grant_months_median"] is None
    assert y11["application_count"] == 11 and y11["granted_count"] == 8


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

    # --- 指標: 権利化リードタイム（出願→登録）。打ち切り扱いの通し確認 ---
    assert "grant_lead_time" in names
    glt = results["grant_lead_time"]
    assert glt.height > 0
    # 事業(分野)軸が1つのCSVに同居する: "all"(全分野) と 個別分野の両方が引ける
    seg_ids = set(glt.get_column("segment_id").to_list())
    assert "all" in seg_ids and len(seg_ids) > 1
    # 権利化率は [0,1]、分母は「その年の全出願」なので granted<=application
    assert glt.select(pl.col("grant_rate").min()).item() >= 0.0
    assert glt.select(pl.col("grant_rate").max()).item() <= 1.0
    assert glt.filter(pl.col("granted_count") > pl.col("application_count")).height == 0
    # 中央値は非負・妥当範囲
    med = glt.get_column("grant_months_median").drop_nulls()
    assert med.min() >= 0 and med.max() <= 240
    # 直近出願年は打ち切りフラグが立ち、十分に古い年は立たない（新しい年ほど短く見えるバイアス対策）
    yearly = glt.filter((pl.col("segment_id") == "all") & (pl.col("cohort") == "year"))
    assert yearly.filter(pl.col("censored")).height > 0
    assert yearly.filter(~pl.col("censored")).height > 0
    newest = yearly.get_column("application_year").max()
    assert yearly.filter(pl.col("application_year") == newest).get_column("censored")[0]
    # 通算(pooled)行は打ち切り年を除いて作るので censored=False、application_year は null
    pooled = glt.filter(pl.col("cohort") == "pooled")
    assert pooled.height > 0
    assert not any(pooled.get_column("censored").to_list())
    assert pooled.get_column("application_year").null_count() == pooled.height
    # 観測窓が足りない年の「Nヶ月以内登録率」は null（測れないものを数字にしない）
    short = yearly.filter(pl.col("observable_months") < 36)
    if short.height:
        assert short.get_column("granted_within_36m").null_count() == short.height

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
    # デザイナー提案で入れ替えた/足した図
    assert "portfolio_growth_dots.png" in fignames      # 旧: 会社別バブル
    assert "timeseries_index.png" in fignames           # 起点年=100の指数
    assert "ipc_section_trend.png" in fignames          # 主戦場1セクションの折れ線
    # ライフサイクル2種
    assert "tech_lifecycle.png" in fignames
    assert "rights_lifecycle.png" in fignames
    assert "problem_solution_map.png" in fignames
    assert any(n.startswith("inventor_pareto_") for n in fignames)
    assert "portfolio_rta_heatmap.png" in fignames
    assert "grant_lead_time_by_field.png" in fignames
    assert "grant_lead_time_censoring.png" in fignames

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
