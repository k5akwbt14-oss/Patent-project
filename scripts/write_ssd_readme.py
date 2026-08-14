"""作業用SSDの案内図を書き出す。

SSDはこのプロジェクトの**マスターデータ本体**で、フォルダを開いた人（数ヶ月後の自分を含む）が
「これは何で、消していいのか、原本はどこか」を判断できる必要がある。
実容量を実測して `E:\\patent-master\\README.md` に落とす。

計画の正は `docs/MASTER_PLAN.md`。こちらは現物の案内であって、計画書ではない。
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(r"E:\patent-master")

# (相対パス, 何が入っているか, 原本の所在／消したらどうなるか)
ENTRIES: list[tuple[str, str, str]] = [
    ("raw/standard_data", "特許情報標準データ（TSV, 2026-02-28全件）。書誌・経過・申請人・引用",
     "原本D:。商標見本 15.tar.gz は除外済み"),
    ("raw/fulltext_src", "公報高精度テキスト（本文）。2016-05〜2020-04の4年分のみ",
     "原本D:"),
    ("raw/supplement", "補完データ（国内移行PCTのFI/Fターム、拒絶理由条文コード）",
     "原本D:"),
    ("raw/iso_meta", "整理標準化ISO 1,135本から抜いたカタログ(.ctg)・DTD・宣言",
     "★HDD保管後は再取得不可。件数突合(P4受入)とスキーマ解読の基準"),
    ("raw/specs", "特許庁・INPITの仕様書（一次資料）。README.md に目次",
     "Webから再取得可（scripts/fetch_specs.py）"),
    ("master", "正規化Parquet（出願年パーティション）。**マスターの本体**",
     "P4で生成。消すと全件変換のやり直し"),
    ("index", "DuckDB。マスターへの問い合わせ口",
     "masterから再生成可"),
    ("fulltext", "本文の整形済みテキスト（zstd圧縮）",
     "raw/fulltext_src から再生成可"),
    ("staging", "変換中の一時領域",
     "変換完了後は削除してよい"),
    ("logs", "取込台帳・コピーログ・進捗",
     "消さないこと。何をいつ入れたかの記録"),
]

HEAD = """# 作業用SSD（マスターデータ）

このドライブが**分析の土台**。HDD(`D:`)は原本保管庫で、変換後は片付ける前提。
計画は `Patent-project/docs/MASTER_PLAN.md`、HDDの中身は `docs/HDD_INVENTORY.md` が正。

- `D:` … 受領HDD 4,551GB。**読むだけ／書き込まない**
- `E:` … このドライブ。マスターデータ
- `C:` … OS・リポジトリ・グラフ出力

**HDDの4,551GBを丸ごとは入れない**（SSDは954GB）。整理標準化データ1,691GBは
構造化＋圧縮（パルケ化）して数十GBに落とし、全件・全期間をここに常駐させる。

"""


def size_of(p: Path) -> tuple[int, int]:
    """(バイト数, ファイル数)。存在しなければ (0, 0)。"""
    if not p.exists():
        return 0, 0
    total = count = 0
    for f in p.rglob("*"):
        if f.is_file():
            total += f.stat().st_size
            count += 1
    return total, count


def main() -> int:
    if not ROOT.exists():
        print(f"SSDが見つからない: {ROOT}")
        return 2

    lines = [HEAD, "## フォルダ\n",
             "| 場所 | 中身 | 容量 | ファイル数 | 備考 |",
             "|---|---|---:|---:|---|"]
    grand = 0
    for rel, what, note in ENTRIES:
        b, n = size_of(ROOT / rel)
        grand += b
        size = f"{b / 1e9:.2f} GB" if b else "—（未作成）"
        lines.append(f"| `{rel}` | {what} | {size} | {n:,} | {note} |")
    lines.append(f"| **合計** | | **{grand / 1e9:.2f} GB** | | |")

    lines += [
        "\n## 確認のしかた\n",
        "- 仕様書の目次 … `raw/specs/README.md`",
        "- HDD→SSDコピーのハッシュ照合結果 … リポジトリの `data/inventory/copy_verify.csv`",
        "- ISOから抜いたメタの台帳 … `raw/iso_meta/manifest.csv`",
        "- HDD全体の目録 … リポジトリの `data/inventory/hdd_files.csv`",
        f"\n---\n更新: {time.strftime('%Y-%m-%d %H:%M')}（`scripts/write_ssd_readme.py` が自動生成）\n",
    ]

    out = ROOT / "README.md"
    # BOM付き。SSDを別PCで開いてメモ帳にダブルクリックされても化けないようにする
    out.write_text("\n".join(lines), encoding="utf-8-sig")
    print(f"{out}  （合計 {grand / 1e9:.2f}GB）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
