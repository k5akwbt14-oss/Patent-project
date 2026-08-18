"""2018年以降の技術分類（検索IPC・Fターム・送付済IPC）の穴埋め。独立起動して使う。

    set PATENTPIPE_SETTINGS=config\\settings.real.yaml
    python scripts/run_classifications_backfill.py trial   # 06だけ → 1パーティション(2021)を試す
    python scripts/run_classifications_backfill.py full    # 06の残り + 07全量 + 後片付け

## ★trial → full の2段にしている理由
書き込み先はマスター本体（`E:/patent-master/master/classifications`）で、
数日かけて作ったパーティション群に**新ファイルを足す**方式。既存ファイルは
読むだけとはいえ、最初の書き込みは必ず1パーティションで止めて中身を確かめる。
06（0.4GB）が全経路（解凍→変換→一意化→anti-join→追記）を最短で通るので試金石にする。

`full` は 06 の断片を再利用して残りの年を書き、07（解凍28GB・数時間）を通し、
最後に staging/_std06・_std07 の中間物を消す（28GB級を残さない）。
"""
from __future__ import annotations

import shutil
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from patentpipe import build_standard as bs  # noqa: E402
from patentpipe.build_master import load_manifest, save_manifest, _now  # noqa: E402
from patentpipe.config import Settings  # noqa: E402

TRIAL_YEAR = "2021"


def _record(settings: Settings, target: str, rows: int, seconds: float) -> None:
    manifest = load_manifest(settings)
    manifest.setdefault("standard", {})
    manifest["standard"][target] = {
        "rows": rows, "at": _now(), "seconds": round(seconds, 1),
        "snapshot": bs.SNAPSHOT_DATE,
    }
    save_manifest(settings, manifest)


def main() -> int:
    phase = sys.argv[1] if len(sys.argv) > 1 else "trial"
    settings = Settings.load()
    print(f"出力先: {settings.ssd_work}  phase={phase}", flush=True)
    t0 = time.time()

    if phase == "trial":
        # 06 を通し、マスターへの書き込みは year=2021 の1パーティションだけ
        n = bs.build_dispatched_ipc(settings, years={TRIAL_YEAR})
        print(f"trial 完了: 06 → year={TRIAL_YEAR} に {n:,} 行 / "
              f"{(time.time() - t0) / 60:,.1f}分", flush=True)
        return 0

    if phase == "full":
        # 06 の残り（断片は trial のものを再利用。2021も冪等に書き直す）
        t1 = time.time()
        n06 = bs.build_dispatched_ipc(settings, reuse_staged=True)
        _record(settings, "dispatched_ipc", n06, time.time() - t1)
        print(f"--- 06 完了: {n06:,} 行 / {(time.time() - t1) / 60:,.1f}分\n", flush=True)

        # 07（支配的。解凍28GB＋isn結合で数時間）
        t1 = time.time()
        n07 = bs.build_search_classifications(settings)
        _record(settings, "search_classifications", n07, time.time() - t1)
        print(f"--- 07 完了: {n07:,} 行 / {(time.time() - t1) / 60:,.1f}分\n", flush=True)

        # 中間物の後片付け（数GB×2。残すと次の全件処理の置き場が無くなる）
        for tag in ("06", "07"):
            shutil.rmtree(bs._cls_root(settings, tag), ignore_errors=True)
        print(f"完了: 06={n06:,} / 07={n07:,} 行 / 合計 {(time.time() - t0) / 60:,.1f}分",
              flush=True)
        return 0

    print(f"不明な phase: {phase}（trial | full）", flush=True)
    return 2


if __name__ == "__main__":
    sys.exit(main())
