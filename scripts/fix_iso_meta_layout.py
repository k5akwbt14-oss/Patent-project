"""iso_meta の置き場を直す一度きりの移行（2026-08-14）。

## 何が起きていたか
`iso_extract_meta.py` の初版は「ルート直下のファイル」をDTDと同じ `_shared/` に
内容ハッシュ名で置いていた。ところが実際に走らせたら、**2005-2006の遡及一括BIN 7本が
データ本体7.24GBをISOルートに置いていた**（IPC第8版への再分類データ）。
結果、`_shared/` が「DTD 0.06GB ＋ 正体不明の7.24GB」という状態になった。

ハッシュ名では中身が分からず、どのイメージ由来かも辿れない。**この移行で
`root_data/<イメージ名>/<元のパス>` に置き直し、台帳の `stored_rel` も書き換える。**

## なぜ設計上これが重要か（P4への申し送り）
整理標準化データのパーサは `/patent/<master>/contents/dataNNNN/` を歩く前提で書くのが自然だが、
**この7本はその外にデータがある。** パス規約だけで拾うと7.24GBを黙って取りこぼす。
"""
from __future__ import annotations

import csv
import shutil
import sys
from pathlib import Path

DEST = Path(r"E:\patent-master\raw\iso_meta")
MANIFEST = DEST / "manifest.csv"
FIELDS = ["iso_name", "folder_year", "member_path", "ext", "size", "sha256", "stored_rel"]


def main() -> int:
    if not MANIFEST.exists():
        print(f"台帳が無い: {MANIFEST}")
        return 2

    with MANIFEST.open(encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))

    moved = skipped = 0
    for r in rows:
        old_rel = r["stored_rel"]
        # 移すのは _shared/ に入っている DTD・宣言**以外**（＝ルート直下のデータ本体）
        if not old_rel.startswith("_shared/") or r["ext"] in ("dtd", "dcl"):
            continue
        stem = Path(r["iso_name"]).stem
        new_rel = f"root_data/{stem}/{r['member_path'].lstrip('/')}"
        src, dst = DEST / Path(old_rel), DEST / Path(new_rel)
        if dst.exists():
            skipped += 1
        elif src.exists():
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dst))
            moved += 1
        else:
            print(f"  ★見当たらない: {old_rel}")
            continue
        r["stored_rel"] = new_rel

    tmp = MANIFEST.with_suffix(".csv.tmp")
    with tmp.open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)
    tmp.replace(MANIFEST)

    print(f"移動 {moved:,} 件 / 既に移動済み {skipped:,} 件")
    print(f"台帳を書き換えた: {MANIFEST}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
