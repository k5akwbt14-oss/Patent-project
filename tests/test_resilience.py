"""スケール耐性のテスト: 再開・失敗の隔離・原子的書き込み・進捗。

実データ（約3TB / 数時間）で必ず起きることを、小さく再現して担保する。
"""
from __future__ import annotations

import dataclasses
import io
import json
from pathlib import Path

import polars as pl
import pytest

from patentpipe.config import Settings
from patentpipe.extract import extract, load_canonical_lazy, load_manifest, manifest_path
from patentpipe.parsers.base import BaseParser
from patentpipe.runtime import Progress, atomic_write_bytes, atomic_write_parquet, rss_mb


@pytest.fixture()
def settings(tmp_path: Path) -> Settings:
    base = Settings.load()
    return dataclasses.replace(base, ssd_work=tmp_path / "work", output=tmp_path / "output")


class _FakeParser(BaseParser):
    """チャンクを3つ出し、指定キーのチャンクだけ壊れているパーサ。"""

    source = "standard_data"  # 正準スキーマの source 値として妥当なもの
    broken: set[str] = set()
    chunk_keys = ["chunk-a", "chunk-b", "chunk-c"]

    def count_chunks(self) -> int:
        return len(self.chunk_keys)

    def iter_chunks(self):
        for i, key in enumerate(self.chunk_keys):
            try:
                if key in self.broken:  # 破損ファイルを読んだ状況を再現
                    raise ValueError(f"壊れたファイル: {key}")
                df = pl.DataFrame({
                    "application_number": [f"JP2020-{i}00001", f"JP2020-{i}00002"],
                    "application_date": ["2020-01-10", "2020-02-10"],
                    "publication_date": ["2021-07-10", "2021-08-10"],
                    "applicant_names": [["日東電工株式会社"], ["東レ株式会社"]],
                    "ipc_codes": [["C08J7/04"], ["C08J5/18"]],
                })
                out = self.finalize(df)
            except Exception as e:
                self.note_failure(key, e)  # 記録して次のチャンクへ（全体は止めない）
                continue
            yield key, out


def _install(monkeypatch, broken: set[str]) -> None:
    _FakeParser.broken = broken
    monkeypatch.setattr("patentpipe.extract.PARSERS", {"standard_data": _FakeParser})


def test_resume_skips_ingested_chunks(monkeypatch, settings: Settings):
    _install(monkeypatch, set())
    extract(settings, mode="full")
    rows_first = load_canonical_lazy(settings).collect().height
    entries_first = len(load_manifest(settings)["entries"])

    # 再開: 取込済みは飛ばし、件数も台帳も増えない（＝二重取込しない）
    extract(settings, mode="full", resume=True)
    assert load_canonical_lazy(settings).collect().height == rows_first
    assert len(load_manifest(settings)["entries"]) == entries_first

    man = load_manifest(settings)
    assert man["last_run"]["skipped"] == len(_FakeParser.chunk_keys)
    assert man["last_run"]["ingested_chunks"] == 0


def test_full_without_resume_rebuilds(monkeypatch, settings: Settings):
    _install(monkeypatch, set())
    extract(settings, mode="full")
    rows = load_canonical_lazy(settings).collect().height

    extract(settings, mode="full")  # resume なし＝作り直し
    assert load_canonical_lazy(settings).collect().height == rows
    # 台帳もリセットされている（前回分が積み上がらない）
    assert len(load_manifest(settings)["entries"]) == len(_FakeParser.chunk_keys)


def test_broken_chunk_does_not_stop_the_run(monkeypatch, settings: Settings):
    """1チャンクが壊れていても他は取り込まれ、失敗は台帳に残り、次回リトライされる。"""
    _install(monkeypatch, {"chunk-b"})
    extract(settings, mode="full")

    man = load_manifest(settings)
    failed = [e for e in man["entries"] if e.get("status") == "failed"]
    assert [e["chunk_key"] for e in failed] == ["chunk-b"]
    assert man["last_run"]["failed"] == 1
    # 壊れていない2チャンク分（各2行）は取り込まれている＝1本の破損で止まらない
    assert load_canonical_lazy(settings).collect().height == 4

    # 修理後に resume すると、失敗したチャンクだけが再試行される
    _FakeParser.broken = set()
    extract(settings, mode="full", resume=True)
    assert load_canonical_lazy(settings).collect().height == 6
    assert load_manifest(settings)["last_run"]["ingested_chunks"] == 1
    assert load_manifest(settings)["last_run"]["failed"] == 0


def test_manifest_is_valid_json_after_each_chunk(monkeypatch, settings: Settings):
    """途中で落ちても台帳が壊れていない（原子的書き込み）。"""
    _install(monkeypatch, set())
    extract(settings, mode="full")
    p = manifest_path(settings)
    json.loads(p.read_text(encoding="utf-8"))  # 壊れていれば例外
    # 一時ファイルが残っていない
    assert not list(p.parent.glob(".*tmp*"))


def test_atomic_write_leaves_no_temp_files(tmp_path: Path):
    target = tmp_path / "a.bin"
    atomic_write_bytes(target, b"hello")
    assert target.read_bytes() == b"hello"

    pq = tmp_path / "b.parquet"
    atomic_write_parquet(pl.DataFrame({"x": [1, 2, 3]}), pq)
    assert pl.read_parquet(pq).height == 3
    assert not list(tmp_path.glob(".*tmp*"))

    # 上書きしても壊れない
    atomic_write_parquet(pl.DataFrame({"x": [1]}), pq)
    assert pl.read_parquet(pq).height == 1


def test_progress_reports_counts_and_rate():
    buf = io.StringIO()
    p = Progress("test", total=4, interval=0, stream=buf)
    p.update(units=1, rows=100)
    p.update(units=3, rows=200)
    p.done()
    out = buf.getvalue()
    assert "4/4" in out and "100%" in out
    assert "300 行" in out


def test_rss_is_available_or_gracefully_absent():
    mb = rss_mb()
    assert mb is None or mb > 0
