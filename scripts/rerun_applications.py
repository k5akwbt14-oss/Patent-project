"""案件（applications）だけを取り込み直す。

断片のファイル名に法コードが無く、実用新案が特許を上書きして
**特許1,600万件が消えた**ため、修正後に作り直すためのもの。

    set PATENTPIPE_SETTINGS=config\\settings.real.yaml
    python scripts/rerun_applications.py
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from patentpipe import build_standard as bs  # noqa: E402
from patentpipe.config import Settings  # noqa: E402


def main() -> int:
    settings = Settings.load()
    t0 = time.time()
    res = bs.build(settings, what=("applications",))
    print(f"完了: {res} / {(time.time() - t0) / 60:,.1f}分", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
