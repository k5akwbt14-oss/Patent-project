"""整理標準化データのISOイメージをマウントせず中身を覗く（P0/P2の下調べ）。

使い方:
    python scripts/iso_peek.py <ISOパス> [--extract <ISO内パス>] [--max 40]

ISOは1本2.4GB・全1,135本でHDD上にしかないため、常にストリームで開き、
必要なエントリだけを読む。ここで得た構造が P2 のISO直読みリーダーの仕様になる。
"""
from __future__ import annotations

import argparse
import io
import sys

import pycdlib


def detect_facade(iso: pycdlib.PyCdlib) -> tuple[str, object]:
    """このISOで使える名前空間（Joliet / Rock Ridge / 素のISO9660）を選ぶ。"""
    if iso.has_joliet():
        return "joliet", iso.get_joliet_facade()
    if iso.has_rock_ridge():
        return "rockridge", iso.get_rock_ridge_facade()
    if iso.has_udf():
        return "udf", iso.get_udf_facade()
    return "iso9660", iso.get_iso9660_facade()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("iso")
    ap.add_argument("--extract", default=None, help="ISO内のこのパスを標準出力へ（先頭のみ）")
    ap.add_argument("--head", type=int, default=3000, help="--extract 時に表示するバイト数")
    ap.add_argument("--max", type=int, default=40, help="一覧表示する最大エントリ数")
    args = ap.parse_args()

    iso = pycdlib.PyCdlib()
    iso.open(args.iso)
    try:
        kind, facade = detect_facade(iso)
        print(f"# namespace: {kind}")
        print(f"# volume   : {iso.pvd.volume_identifier.decode('ascii', 'replace').strip()}")

        if args.extract:
            buf = io.BytesIO()
            facade.get_file_from_iso_fp(buf, args.extract)
            data = buf.getvalue()
            print(f"# size: {len(data):,} bytes")
            for enc in ("utf-8", "cp932", "euc-jp"):
                try:
                    print(f"# decoded as {enc}")
                    print(data[: args.head].decode(enc))
                    break
                except UnicodeDecodeError:
                    continue
            else:
                print(data[:200])
            return 0

        shown = 0
        total_files = 0
        total_bytes = 0
        for dirname, _dirlist, filelist in facade.walk("/"):
            for f in filelist:
                total_files += 1
                path = f"{dirname.rstrip('/')}/{f}"
                try:
                    rec = facade.get_record(path)
                    size = rec.get_data_length()
                except Exception:  # noqa: BLE001 - 一覧表示なので落とさない
                    size = -1
                total_bytes += max(size, 0)
                if shown < args.max:
                    print(f"{size:>14,}  {path}")
                    shown += 1
        print(f"# --- files={total_files:,}  bytes={total_bytes:,} ({total_bytes/1024**3:.2f} GB) ---")
    finally:
        iso.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
