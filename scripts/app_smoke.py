"""アプリを実データで通す（ブラウザなし）。HTTPを介さず内部APIを直接叩く。

    python scripts/app_smoke.py                       # 既定の3系列
    python scripts/app_smoke.py "トヨタ自動車" "id:000004260"

`webapp` の `resolve()` → `_render()` をそのまま呼ぶので、
画面で「グラフを作る」を押したときと同じ経路を通る。
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from patentpipe import webapp  # noqa: E402


def main(argv: list[str]) -> int:
    lines = argv or [
        "[富士フイルム] 富士フイルム -ビジネスイノベーション",
        "日東電工",
        "=住友化学",
    ]
    t0 = time.time()
    webapp._STATE.update(webapp._load())
    print(f"起動 {time.time() - t0:.1f}s / 出願人名 "
          f"{webapp._STATE['index'].height:,} 件 / 出願年 {webapp._STATE['years']}")

    t0 = time.time()
    series = webapp.resolve(lines)
    print(f"\n検索式の解決 {(time.time() - t0) * 1000:.0f}ms")
    for s in series:
        j = s.to_json()
        print(f"  {j['sid']} [{j['label']}] {j['reading']}"
              f" → {j['n_names']}名 / {j['n_apps']:,}件 {j['error']}")

    t0 = time.time()
    res = webapp._render(series, 2005, 2024, [])
    print(f"\n描画 {time.time() - t0:.1f}s")
    if res.get("message"):
        print("  " + res["message"])
        return 1
    print(f"  {res['rows']:,} 行 / run {res['run_id']}")
    for s in res["series"]:
        print(f"    {s['sid']} {s['label']}: {s['rows']:,} 行")
    for f in res["figures"]:
        print(f"    {f['title']}  ({f['name']})")

    t0 = time.time()
    webapp._render(series, 2015, 2024, ["applications_timeseries"])
    print(f"\n2回目（キャッシュ利用・期間と指標を変更） {time.time() - t0:.1f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
