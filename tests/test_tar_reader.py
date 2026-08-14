"""tar.gz リーダーのテスト。

実データ（1本30GB級）では試せない性質を、小さな合成tarで確かめる。
特に見たいのは「1回の通しで複数ファイルを拾えること」と
「途中で落ちても半端なファイルを済みに見せないこと」。
"""
from __future__ import annotations

import io
import tarfile
from pathlib import Path

import pytest

from patentpipe import tar_reader as tr


def _make_tar(path: Path, files: dict[str, str]) -> None:
    with tarfile.open(path, "w:gz") as t:
        for name, text in files.items():
            data = text.encode("utf-8")
            info = tarfile.TarInfo(name=name)
            info.size = len(data)
            t.addfile(info, io.BytesIO(data))


@pytest.fixture()
def archive(tmp_path: Path) -> Path:
    p = tmp_path / "01.tar.gz"
    _make_tar(p, {
        "01/a.tsv": "law_cd\tapp_num\tapp_dt\n1\t2020000001\t20200110\n1\t2020000002\t20200220\n",
        "01/b.tsv": "law_cd\tcode\n1\tC08J\n",
        "01/c.txt": "readme\n",
    })
    return p


def test_members_lists_files_without_reading_them(archive: Path):
    ms = {m.name: m for m in tr.members(archive)}
    assert set(ms) == {"01/a.tsv", "01/b.tsv", "01/c.txt"}
    assert ms["01/a.tsv"].archive == "01.tar.gz"
    assert ms["01/a.tsv"].ext == "tsv"
    assert ms["01/a.tsv"].stem == "a.tsv"


def test_iter_selected_reads_multiple_members_in_one_pass(archive: Path):
    """gzはシークできないので、複数ファイルは1回の通しで拾えないと困る。"""
    got: dict[str, int] = {}
    for mem, fh in tr.iter_selected(archive, ["01/a.tsv", "01/b.tsv"]):
        got[mem.name] = len(fh.read())
    assert set(got) == {"01/a.tsv", "01/b.tsv"}
    assert all(v > 0 for v in got.values())


def test_iter_selected_accepts_a_predicate(archive: Path):
    names = [m.name for m, _fh in tr.iter_selected(archive, lambda m: m.ext == "tsv")]
    assert sorted(names) == ["01/a.tsv", "01/b.tsv"]


def test_iter_rows_uses_the_header_line(archive: Path):
    with tr.open_member(archive, "01/a.tsv") as fh:
        rows = list(tr.iter_rows(fh))
    assert rows == [
        {"law_cd": "1", "app_num": "2020000001", "app_dt": "20200110"},
        {"law_cd": "1", "app_num": "2020000002", "app_dt": "20200220"},
    ]


def test_iter_batches_splits_without_losing_rows(archive: Path):
    with tr.open_member(archive, "01/a.tsv") as fh:
        batches = list(tr.iter_batches(fh, size=1))
    assert [len(b) for b in batches] == [1, 1]
    assert batches[0][0]["app_num"] == "2020000001"


def test_open_member_raises_for_unknown_name(archive: Path):
    with pytest.raises(KeyError):
        with tr.open_member(archive, "01/nope.tsv"):
            pass


def test_peek_columns(archive: Path):
    assert tr.peek_columns(archive, "01/a.tsv") == ["law_cd", "app_num", "app_dt"]


def test_double_quotes_in_free_text_do_not_swallow_rows(tmp_path: Path):
    """★自由記述の `"` でデータが消えないこと。

    特許庁のTSVは引用符で囲む形式ではないが、非特許文献の書名などに `"` が
    そのまま入る。csv の既定はこれを引用符の開始とみなし、次の `"` まで
    **改行をまたいで**1フィールドとして飲み込む。
    実データ(08/upd_non_p_bib.tsv)では 416,317行（16%）が静かに消えていた。
    """
    p = tmp_path / "q.tar.gz"
    _make_tar(p, {"08/bib.tsv": (
        'isn\ttitle\tpage\n'
        '1\t"Nature" 誌の記事\t10\n'
        '2\t通常の書名\t20\n'
        '3\t引用符が片方だけ "\t30\n'
        '4\t次の行も無事か\t40\n'
    )})
    with tr.open_member(p, "08/bib.tsv") as fh:
        rows = list(tr.iter_rows(fh))
    assert len(rows) == 4, f"行が消えている: {rows}"
    assert rows[0]["title"] == '"Nature" 誌の記事'
    assert rows[2]["title"] == '引用符が片方だけ "'
    assert rows[3]["page"] == "40"


def test_short_rows_are_padded_not_dropped(tmp_path: Path):
    """列が欠けた行も捨てない。捨てると件数が静かに減る。"""
    p = tmp_path / "s.tar.gz"
    _make_tar(p, {"x/s.tsv": "a\tb\tc\n1\t2\t3\n4\t5\n"})
    with tr.open_member(p, "x/s.tsv") as fh:
        rows = list(tr.iter_rows(fh))
    assert len(rows) == 2
    assert rows[1] == {"a": "4", "b": "5", "c": ""}


def test_extract_to_staging_writes_and_skips_on_rerun(archive: Path, tmp_path: Path):
    staging = tmp_path / "staging"
    first = tr.extract_to_staging(archive, ["01/a.tsv"], staging)
    assert [p.name for p in first] == ["a.tsv"]
    assert (staging / "01/a.tsv").read_text(encoding="utf-8").startswith("law_cd")

    # 2回目は同じサイズのものがあるので何もしない（再展開は時間の無駄）
    second = tr.extract_to_staging(archive, ["01/a.tsv"], staging)
    assert second == []

    forced = tr.extract_to_staging(archive, ["01/a.tsv"], staging, overwrite=True)
    assert len(forced) == 1


def test_extract_to_staging_does_not_leave_partial_files_as_done(archive: Path, tmp_path: Path):
    """中断で切れたファイルを「取込済み」と誤認しないこと。

    サイズ不一致のものは未完了として書き直す。`.part` で書いてから rename
    しているので、中断時に残るのは `.part` 側になる。
    """
    staging = tmp_path / "staging"
    out = staging / "01/a.tsv"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("途中で切れた", encoding="utf-8")

    written = tr.extract_to_staging(archive, ["01/a.tsv"], staging)
    assert len(written) == 1, "サイズ不一致なのにスキップされた"
    assert out.read_text(encoding="utf-8").startswith("law_cd")
    assert not list(staging.rglob("*.part")), ".part が残っている"


def test_list_archives_finds_nested_tarballs(tmp_path: Path):
    nested = tmp_path / "【出願マスタ】" / "Daily_Update"
    nested.mkdir(parents=True)
    _make_tar(nested / "03.tar.gz", {"03/x.tsv": "a\n1\n"})
    _make_tar(tmp_path / "01.tar.gz", {"01/y.tsv": "a\n1\n"})
    found = [p.name for p in tr.list_archives(tmp_path)]
    assert sorted(found) == ["01.tar.gz", "03.tar.gz"]
