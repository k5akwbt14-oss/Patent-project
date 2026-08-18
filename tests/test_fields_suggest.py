"""分野の提案（`fields_suggest.py`）のテスト。

守りたいのは3点:
1. 提案は**筆頭IPCのサブクラス**で数える（1出願が何分野にも入って薄まらないこと）
2. 選んだ分野が**既存の分野フィルタと同じ道**を通ること（指標側を分岐させない）
3. **分類が付いている割合**を必ず出せること
   （分類の出どころは2001-04〜2019-09しか無い。直近年が空でも「消えた」ではない）
"""
from __future__ import annotations

import polars as pl
import pytest

from patentpipe import fields_suggest as fs
from patentpipe import views
from patentpipe.analyze import apply_field_filter


def frame(rows: list[dict]) -> pl.DataFrame:
    """契約どおりの列を持つ最小フレームを作る（欠けは `_conform` が埋める）。"""
    return views._conform(pl.DataFrame(rows))


@pytest.fixture()
def sample() -> pl.DataFrame:
    def r(company, ipc, title, year=2015, codes=None):
        return {"company_id": company, "company_name": company,
                "application_number": f"{company}-{title}-{year}-{ipc}",
                "application_year": year, "ipc_primary": ipc,
                "ipc_codes": codes if codes is not None else [ipc],
                "invention_title": title}

    rows = []
    rows += [r("nitto", "C09J 7/38", "粘着シート") for _ in range(30)]
    rows += [r("nitto", "C09J 7/38", "粘着テープ") for _ in range(25)]
    rows += [r("nitto", "H01M 10/05", "非水電解液二次電池") for _ in range(22)]
    rows += [r("sumitomo", "C09J 11/06", "接着剤組成物") for _ in range(21)]
    rows += [r("sumitomo", "A01N 43/00", "除草剤組成物") for _ in range(40)]
    rows += [r("sumitomo", "C07D 1/00", "複素環化合物") for _ in range(5)]  # MIN_APPS未満
    # 分類が付いていない出願（近年ぶん）
    rows += [{"company_id": "nitto", "company_name": "nitto",
              "application_number": f"none-{i}", "application_year": 2022,
              "ipc_primary": None, "ipc_codes": [], "invention_title": "無分類"}
             for i in range(10)]
    return frame(rows)


def test_default_grouping_is_the_ipc_main_group(sample: pl.DataFrame):
    """既定は**製品の粒度**。サブクラスだとズームレンズと偏光板が同じ群になる
    （実データで確認済み。`scripts/probe_grouping.py`）。"""
    codes = fs.suggest(sample).get_column("code").to_list()
    assert "C09J7" in codes and "C09J11" in codes, f"メイングループで割れていない: {codes}"
    assert "C09J" not in codes


def test_groups_with_the_same_product_name_are_merged():
    """同じ製品が観点別に複数のメイングループへ割れる（空調・撮像装置で実測）。

    最頻の発明の名称が同じなら1群に畳む。畳まないと上位群が同名で埋まり、
    「その他」に落ちる比率が跳ね上がる。
    """
    rows = []
    for code in ("F24F1", "F24F11", "F24F13"):
        rows += [{"company_id": "a", "company_name": "a",
                  "application_number": f"{code}-{i}", "application_year": 2015,
                  "ipc_primary": f"{code}/00", "ipc_codes": [f"{code}/00"],
                  "invention_title": "空気調和機"} for i in range(25)]
    got = fs.suggest(frame(rows))
    assert got.height == 1, "同名の群が畳まれていない"
    r = got.to_dicts()[0]
    assert r["name"] == "空気調和機" and r["n"] == 75
    assert sorted(r["codes"]) == ["F24F1", "F24F11", "F24F13"]
    assert r["code"] in r["codes"], "代表コードは所属コードのどれか"


def test_merged_group_filters_on_every_member_code():
    """畳んだ群で絞るときは**全コード**を使う。代表コードだけだと取りこぼす。"""
    rows = []
    for code in ("F24F1", "F24F11"):
        rows += [{"company_id": "a", "company_name": "a",
                  "application_number": f"{code}-{i}", "application_year": 2015,
                  "ipc_primary": f"{code}/00", "ipc_codes": [f"{code}/00"],
                  "invention_title": "空気調和機"} for i in range(25)]
    df = frame(rows)
    codes = fs.suggest(df).to_dicts()[0]["codes"]
    assert apply_field_filter(df, fs.field_from_codes(codes), "primary").height == 50


def test_tech_level_falls_back_to_the_subclass(sample: pl.DataFrame):
    got = fs.suggest(sample, level="tech")
    codes = got.get_column("code").to_list()
    assert codes[:3] == ["C09J", "A01N", "H01M"], f"件数順になっていない: {codes}"
    assert got.filter(pl.col("code") == "C09J").to_dicts()[0]["n"] == 76


def test_suggest_drops_tiny_groups(sample: pl.DataFrame):
    """件数が少ない群まで並べると、選ぶ側が読めない。"""
    assert "C07D1" not in fs.suggest(sample).get_column("code").to_list()


def test_group_name_comes_from_the_data_not_the_code_table(sample: pl.DataFrame):
    """群の名前は**その群で最も多い発明の名称**。IPCの分類名ではない。"""
    got = fs.suggest(sample).filter(pl.col("code") == "H01M10").to_dicts()[0]
    assert got["name"] == "非水電解液二次電池"
    assert got["tech"] == "電池・燃料電池", "技術側のヒントは併記する"


@pytest.mark.parametrize("title,name", [
    ("偏光板の製造方法", "偏光板"),
    ("粘着シートおよびその製造方法", "粘着シート"),
    ("ズームレンズおよび撮像装置", "ズームレンズ"),
    ("塩、酸発生剤、レジスト組成物", "塩"),
    ("非水電解液二次電池", "非水電解液二次電池"),
    (None, ""),
])
def test_product_name_strips_how_it_is_made(title, name):
    """「〜の製造方法」は作り方であって製品ではない。"""
    assert fs.product_name(title) == name


def test_suggest_shows_real_invention_titles(sample: pl.DataFrame):
    got = fs.suggest(sample).filter(pl.col("code") == "C09J7").to_dicts()[0]
    assert "粘着シート" in got["examples"]


def test_suggest_shows_which_company_owns_the_field(sample: pl.DataFrame):
    got = fs.suggest(sample).filter(pl.col("code") == "A01N43").to_dicts()[0]
    assert got["companies"].startswith("sumitomo")
    assert got["n_companies"] == 1


def test_suggest_falls_back_to_the_first_ipc_when_primary_is_missing():
    """筆頭が無い出願を捨てない（古い案件は筆頭フラグが付かないことがある）。"""
    df = frame([{"company_id": "a", "company_name": "a",
                 "application_number": f"x{i}", "application_year": 2015,
                 "ipc_primary": None, "ipc_codes": ["G02B 5/30"],
                 "invention_title": "偏光板"} for i in range(25)])
    assert fs.suggest(df).get_column("code").to_list() == ["G02B5"]


def test_coverage_reports_the_classified_share(sample: pl.DataFrame):
    cov = fs.coverage(sample)
    assert cov["rows"] == 153 and cov["classified"] == 143
    assert 0.9 < cov["share"] < 0.95
    assert cov["y1"] == 2015, "分類が付いている出願の最終年を返すこと"


def test_empty_frame_is_not_an_error():
    assert fs.suggest(views.empty_frame()).height == 0
    assert fs.coverage(views.empty_frame())["rows"] == 0


# --- 選んだ分野で絞る -------------------------------------------------------

def test_field_from_codes_feeds_the_existing_filter(sample: pl.DataFrame):
    fld = fs.field_from_codes(["C09J"])
    sub = apply_field_filter(sample, fld, "primary")
    assert sub.height == 76
    assert set(sub.get_column("ipc_primary").to_list()) == {"C09J 7/38", "C09J 11/06"}


def test_field_from_codes_accepts_several_groups(sample: pl.DataFrame):
    fld = fs.field_from_codes(["C09J7", "H01M10"])
    assert apply_field_filter(sample, fld, "primary").height == 77


def test_main_group_does_not_leak_into_a_longer_group():
    """`G02B5`（偏光板）が `G02B50/…` を巻き込まないこと。

    素の前方一致だと当たってしまう。境界（`/`）まで見ているかの番人。
    """
    df = frame([{"company_id": "a", "company_name": "a", "application_number": "p1",
                 "application_year": 2015, "ipc_primary": "G02B5/30",
                 "ipc_codes": ["G02B5/30"], "invention_title": "偏光板"},
                {"company_id": "a", "company_name": "a", "application_number": "p2",
                 "application_year": 2015, "ipc_primary": "G02B50/12",
                 "ipc_codes": ["G02B50/12"], "invention_title": "別物"}])
    got = apply_field_filter(df, fs.field_from_codes(["G02B5"]), "primary")
    assert got.get_column("application_number").to_list() == ["p1"]


def test_codes_match_regardless_of_spacing():
    """実データは `G02B5/30`、設定ファイルは `G02B 5` と書かれうる。"""
    df = frame([{"company_id": "a", "company_name": "a", "application_number": "p1",
                 "application_year": 2015, "ipc_primary": "G02B 5/30",
                 "ipc_codes": ["G02B 5/30"], "invention_title": "偏光板"}])
    assert apply_field_filter(df, fs.field_from_codes(["G02B5"]), "primary").height == 1
    assert apply_field_filter(df, fs.field_from_codes(["g02b 5"]), "primary").height == 1


def test_field_name_prefers_the_product_label_given_by_the_screen():
    """図の題に出る名前。コードだけだと何の分野か分からない。"""
    fld = fs.field_from_codes(["G02B5"], {"G02B5": "偏光板"})
    assert fld.name == "偏光板（G02B5）"


def test_field_name_falls_back_to_the_ipc_hint():
    assert "電池" in fs.field_from_codes(["H01M"]).name


def test_field_name_survives_an_unknown_code():
    fld = fs.field_from_codes(["Z99Z"])
    assert fld.name == "Z99Z" and fld.codes == ["Z99Z"]


def test_yaml_snippet_is_pasteable_into_fields_yaml():
    """IRの事業セグメント名を自前の分野として登録していく口。自動では書かない。"""
    import yaml

    snip = fs.yaml_snippet(["G02B5", "C09J7"], "光学フィルム事業",
                           {"G02B5": "偏光板", "C09J7": "粘着シート"})
    parsed = yaml.safe_load("fields:\n" + snip)["fields"][0]
    assert parsed["name"] == "光学フィルム事業"
    assert parsed["codes"] == ["G02B5", "C09J7"]
    assert "偏光板" in snip


def test_subclass_name_table_is_loadable_and_upper_cased():
    names = fs.load_subclass_names()
    assert names, "config/ipc_subclass_ja.yaml が読めていない"
    assert all(k == k.upper() and len(k) == 4 for k in names), "キーは4桁大文字のサブクラス"
