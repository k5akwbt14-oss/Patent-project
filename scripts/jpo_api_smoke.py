"""特許庁 特許情報取得API の疎通確認。

    python scripts/jpo_api_smoke.py [出願番号]

日次上限を無駄に消費しないよう、既定では上限の緩い
app_progress_simple（800回/日）だけを1回叩く。
--all を付けると上限の厳しいエンドポイントも含めて確認する。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from patentpipe.jpo_api import JpoApiClient, JpoApiError  # noqa: E402

DEFAULT_APP_NO = "2020000001"


def show(label: str, res) -> None:
    mark = "OK " if (res.ok or res.not_found) else "NG "
    print("%s %-24s status=%s remain=%s %s" % (mark, label, res.status_code, res.remain, res.error_message))


def main() -> int:
    app_no = sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("-") else DEFAULT_APP_NO
    check_all = "--all" in sys.argv
    try:
        c = JpoApiClient()
    except JpoApiError as e:
        print("設定エラー:", e)
        return 1

    try:
        print("トークン取得 ...", "OK (len=%d)" % len(c.token))
        res = c.app_progress_simple(app_no)
        show("app_progress_simple", res)
        if res.ok:
            d = res.data
            names = [a.get("name", "") for a in d.get("applicantAttorney", [])]
            print("   出願番号 :", d.get("applicationNumber"))
            print("   発明の名称:", d.get("inventionTitle"))
            print("   出願人   :", " / ".join(names))
            print("   出願日   :", d.get("filingDate"), " 登録日:", d.get("registrationDate") or "(未登録)")

        if check_all:
            show("app_progress", c.app_progress(app_no))
            show("divisional_app_info", c.divisional_app_info(app_no))
            show("priority_right_app_info", c.priority_right_app_info(app_no))
    except JpoApiError as e:
        print("APIエラー:", e)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
