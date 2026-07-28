"""ライフサイクル2指標のテスト（打ち切りの扱いを間違えないこと）。"""
from __future__ import annotations

import dataclasses

import polars as pl

from patentpipe.analyze.registry import AnalysisContext
from patentpipe.analyze.rights_lifecycle import rights_lifecycle
from patentpipe.analyze.tech_lifecycle import _moving_average, _slope, _stage
from patentpipe.config import Settings


def _settings(as_of: str) -> Settings:
    base = Settings.load()
    return dataclasses.replace(base, grant_lead_time={**base.grant_lead_time, "as_of": as_of})


def _frame(rows: list[dict]) -> pl.DataFrame:
    return pl.DataFrame(rows, schema={
        "company_id": pl.Utf8, "company_name": pl.Utf8, "application_number": pl.Utf8,
        "application_date": pl.Utf8, "publication_date": pl.Utf8, "registration_date": pl.Utf8,
    })


def test_stage_needs_both_axes():
    """件数だけでは成長と成熟を区別しない（この指標の存在理由）。"""
    assert _stage(0.5, 0.5) == "成長期"      # 件数も参入も増
    assert _stage(0.5, 0.0) == "成熟期"      # 件数は増えるが顔ぶれは増えない
    assert _stage(-0.5, -0.5) == "衰退期"
    assert _stage(-0.5, 0.0) == "再編期"
    assert _stage(None, 0.5) is None         # 判定に足る年数が無ければ黙って None


def test_moving_average_and_slope():
    ma = _moving_average([1.0, 2.0, 3.0, 4.0, 5.0], window=3)
    assert ma[:2] == [None, None]
    assert ma[2] == 2.0 and ma[-1] == 4.0
    assert _slope([None, None, 2.0, 3.0, 4.0, 5.0], span=3) == (5.0 - 2.0) / 2.0


def test_rights_lifecycle_excludes_unobserved_from_denominator():
    """まだ m ヶ月経っていない出願を分母に入れない（入れると到達率が過少に出る）。"""
    rows = []
    # 2015年出願 20件: 全件18ヶ月で公開・36ヶ月で登録（基準日から十分経過）
    for i in range(20):
        rows.append({
            "company_id": "toray", "company_name": "東レ", "application_number": f"OLD{i}",
            "application_date": "2015-01-01", "publication_date": "2016-07-01",
            "registration_date": "2018-01-01",
        })
    # 2020年6月出願 20件: 基準日(2020-12-31)まで6ヶ月しか経っておらず未公開
    for i in range(20):
        rows.append({
            "company_id": "toray", "company_name": "東レ", "application_number": f"NEW{i}",
            "application_date": "2020-06-01", "publication_date": None, "registration_date": None,
        })
    ctx = AnalysisContext(company_frame=_frame(rows), settings=_settings("2020-12-31"))
    out = rights_lifecycle(ctx)["rights_lifecycle"]

    m24 = out.filter(pl.col("months") == 24).row(0, named=True)
    # 24ヶ月ぶん観測できているのは古い20件だけ。新しい20件は分母から外れる
    assert m24["at_risk"] == 20
    assert abs(m24["published_rate"] - 1.0) < 1e-9   # 20/20（新しい分を混ぜれば 20/40 になる）
    m0 = out.filter(pl.col("months") == 0).row(0, named=True)
    assert m0["at_risk"] == 40                        # 0ヶ月時点では全件が分母
    assert m0["published_rate"] == 0.0


def test_rights_lifecycle_ignores_dates_after_as_of():
    """基準日より後の登録日は『まだ起きていない』として数えない。"""
    rows = [{
        "company_id": "toray", "company_name": "東レ", "application_number": f"A{i}",
        "application_date": "2015-01-01", "publication_date": "2016-07-01",
        "registration_date": "2025-01-01",     # 基準日(2020-12-31)より後
    } for i in range(15)]
    ctx = AnalysisContext(company_frame=_frame(rows), settings=_settings("2020-12-31"))
    out = rights_lifecycle(ctx)["rights_lifecycle"]
    assert out.get_column("granted_rate").max() == 0.0
    assert out.get_column("published_rate").max() == 1.0


def test_rights_lifecycle_drops_thin_denominators():
    """分母が薄い点は出さない（数件で率を語らない）。"""
    rows = [{
        "company_id": "toray", "company_name": "東レ", "application_number": f"A{i}",
        "application_date": "2015-01-01", "publication_date": "2016-07-01",
        "registration_date": "2018-01-01",
    } for i in range(3)]
    ctx = AnalysisContext(company_frame=_frame(rows), settings=_settings("2020-12-31"))
    assert rights_lifecycle(ctx)["rights_lifecycle"].height == 0
