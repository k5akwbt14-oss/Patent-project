"""標準データの残り（申請人マスタ・案件・書誌）を取り込む。独立起動して使う。

    set PATENTPIPE_SETTINGS=config\\settings.real.yaml
    python scripts/run_standard_build.py

## ★順序に意味がある
`biblog`（377M行）は出願人の**名前**を持たない。識別番号しか無く、
名前は申請人登録マスタから引く（実測: 93〜97%がこの経路）。
だから **applicant_master を先に作っておかないと落ちる**。

実際、全件変換の前に `master/` を消したときに applicant_master も一緒に消え、
biblog が起動直後に FileNotFoundError で止まった。順序で守る。

`pmab_gr`（展開30.5GB）が支配的で2〜3時間かかる。
`build_standard` は staging に置くだけで、本体への反映は統合フェーズが行う。
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from patentpipe import build_standard as bs  # noqa: E402
from patentpipe import schema as sch  # noqa: E402
from patentpipe.config import Settings  # noqa: E402

# 依存の順。前が無いと後ろが落ちる
ORDER = ("applicant_master", "applications", "biblog")


def main() -> int:
    settings = Settings.load()
    print(f"出力先: {settings.ssd_work}", flush=True)

    targets = list(ORDER)
    am = sch.table_dir(settings.ssd_work, "applicant_master") / "data.parquet"
    if am.exists():
        print("applicant_master は既にある → 飛ばす", flush=True)
        targets.remove("applicant_master")

    t0 = time.time()
    result = {}
    for target in targets:
        t1 = time.time()
        res = bs.build(settings, what=(target,))
        result.update(res)
        print(f"--- {target} 完了 / {(time.time() - t1) / 60:,.1f}分\n", flush=True)
    print(f"完了: {result}  / 合計 {(time.time() - t0) / 60:,.1f}分", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
