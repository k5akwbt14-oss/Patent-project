"""CLI の使用感: 想定内のエラーで落ちない（トレースバックを見せない）こと。

順番違い・IDのtypo は「使っていれば必ず起きる」ので、例外ではなく案内で返す。
"""
from __future__ import annotations

import pytest

from patentpipe.cli import main


def test_unknown_field_returns_1_with_suggestion(capsys):
    code = main(["analyze", "--field", "secondaryBattery"])
    out = capsys.readouterr().out
    assert code == 1
    assert "未定義の分野" in out
    assert "secondary_battery" in out       # 近い候補を出す
    assert "Traceback" not in out


def test_unknown_metric_returns_1_with_suggestion(capsys):
    code = main(["analyze", "--metrics", "portfolio_x"])
    out = capsys.readouterr().out
    assert code == 1
    assert "未登録の指標" in out
    assert "portfolio" in out
    assert "Traceback" not in out


def test_debug_flag_reraises():
    """切り分け用に、--debug なら従来どおり例外を投げる。"""
    with pytest.raises(LookupError):
        main(["analyze", "--field", "secondaryBattery", "--debug"])


def test_help_lists_every_command(capsys):
    """--help だけで各コマンドが何をするか分かること（一覧の羅列で終わらせない）。"""
    with pytest.raises(SystemExit):
        main(["--help"])
    out = capsys.readouterr().out
    for name in ("extract", "tag", "analyze", "viz", "doctor", "audit", "list-fields"):
        assert name in out
    assert "はじめての人はこれだけ" in out
