"""ISO内のメタファイル（DTD・宣言・カタログ）をSSDへ退避する（P0）。

**HDDを保管した後では二度と取れない情報**なので、片付ける前に必ず通すこと。

退避するもの:
- `.dtd` / `.dcl` ... スキーマの一次情報。特許庁は仕様書をHDDに同梱していないので、
  タグの正体を確かめられる資料はこれしかない。SGML期／XML期の2プロファイル設計の根拠になる
- `.ctg` ......... 各データディレクトリ同梱のカタログ。全件変換(P4)の**受入テストの基準**。
  「目視で妥当そう」ではなく、このカタログの件数と機械的に突合して合否を出す
- ルート直下のファイル ... 7本のイメージがルートに .xml を持つ（中身未確認）。取りこぼさない

## 重複排除
DTD/DCLはイメージ間でほぼ同一（1本あたり十数MB×1,135本＝十数GB）。
内容ハッシュで `_shared/` に1つだけ置き、どのイメージがどれを使っていたかは台帳に残す。
`.ctg` はイメージ固有なのでそのまま並べる。

## 再開可能
台帳(`manifest.csv`)を1イメージごとに追記フラッシュする。電源が落ちても、
次回は済んだイメージを飛ばして続きから走る。
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from patentpipe.iso_reader import IsoImage, iter_images  # noqa: E402

ROOT = Path(r"D:\【整理標準化データ】\【特許整理標準化XML・SGMLデータ】\整理標準化データ特2002-2019")
DEST = Path(r"E:\patent-master\raw\iso_meta")

# 退避対象の拡張子。これ以外でもルート直下（master が None）のものは全部取る。
META_EXTS = {"ctg", "dtd", "dcl"}

FIELDS = ["iso_name", "folder_year", "member_path", "ext", "size", "sha256", "stored_rel"]


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _load_done(manifest: Path) -> set[str]:
    """台帳に載っているイメージ名（＝退避済み）。"""
    if not manifest.exists():
        return set()
    with manifest.open(encoding="utf-8", newline="") as fh:
        return {r["iso_name"] for r in csv.DictReader(fh)}


def extract_one(iso_path: Path, dest: Path) -> list[dict]:
    """1イメージからメタを抜き、SSDへ書く。戻り値は台帳行。"""
    rows: list[dict] = []
    with IsoImage(iso_path) as iso:
        targets = [m for m in iso.backend.members() if m.ext in META_EXTS or m.master is None]
        for mem in sorted(targets, key=lambda m: m.path):
            with iso.open_member(mem) as fh:
                data = fh.read()
            digest = _sha256(data)

            if mem.ext == "ctg":
                # イメージ固有。イメージ名のフォルダに構造ごと並べる
                rel = Path("ctg") / iso_path.parent.name / iso_path.stem / mem.path.lstrip("/")
            elif mem.ext in ("dtd", "dcl"):
                # スキーマ資料。イメージ間でほぼ同一なので内容が同じなら1つだけ置く
                rel = Path("_shared") / f"{digest[:16]}.{mem.ext}"
            else:
                # ルート直下のデータ本体。2005-2006の遡及一括BIN 7本が、IPC第8版への
                # 再分類データ7.24GBを /patent/<master>/ の**外**（ISOルート）に置いている。
                # メタと混ぜると「DTD置き場に7GBのデータ」になって後で分からなくなる
                rel = Path("root_data") / iso_path.stem / mem.path.lstrip("/")

            out = dest / rel
            if not out.exists():
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_bytes(data)

            rows.append({
                "iso_name": iso_path.name,
                "folder_year": iso_path.parent.name,
                "member_path": mem.path,
                "ext": mem.ext,
                "size": len(data),
                "sha256": digest,
                "stored_rel": rel.as_posix(),
            })
    return rows


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0, help="先頭N本だけ（0=全件）")
    ap.add_argument("--dest", default=str(DEST))
    args = ap.parse_args()

    dest = Path(args.dest)
    dest.mkdir(parents=True, exist_ok=True)
    manifest = dest / "manifest.csv"
    fail_out = dest / "failed.csv"

    isos = list(iter_images(ROOT))  # .ISO と .BIN の両方
    if args.limit:
        isos = isos[: args.limit]

    done = _load_done(manifest)
    todo = [p for p in isos if p.name not in done]
    print(f"images={len(isos):,}  done={len(done):,}  todo={len(todo):,}", flush=True)
    if not todo:
        print("退避済み。やることなし")
        return 0

    new = not manifest.exists()
    t0 = time.time()
    failed: list[tuple[str, str]] = []
    total_bytes = 0
    with manifest.open("a", encoding="utf-8", newline="") as mf:
        w = csv.DictWriter(mf, fieldnames=FIELDS)
        if new:
            w.writeheader()
        for i, p in enumerate(todo, 1):
            try:
                rows = extract_one(p, dest)
                w.writerows(rows)
                mf.flush()  # 電源断に備えて1本ごとに確定させる
                total_bytes += sum(r["size"] for r in rows)
            except Exception as e:  # noqa: BLE001 - 1本壊れていても全体を止めない
                failed.append((p.name, repr(e)))
            if i % 25 == 0 or i == len(todo):
                el = time.time() - t0
                eta = el / i * (len(todo) - i)
                print(f"  {i:,}/{len(todo):,}  {total_bytes / 1e9:.2f}GB  "
                      f"{el:,.0f}s elapsed  ETA {eta:,.0f}s", flush=True)

    with fail_out.open("w", encoding="utf-8", newline="") as fh:
        w2 = csv.DictWriter(fh, fieldnames=["iso_name", "error"])
        w2.writeheader()
        for name, err in failed:
            w2.writerow({"iso_name": name, "error": err})

    print(f"\n抽出バイト数(重複排除前) {total_bytes / 1e9:.2f}GB → {dest}")
    if failed:
        print(f"★読めなかった {len(failed)} 本 → {fail_out}")
        for name, err in failed[:20]:
            print(f"  {name}: {err}")
    else:
        print("読めなかったイメージ: なし")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
