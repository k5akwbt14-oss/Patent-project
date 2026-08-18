"""整理標準化データの実レコード構造を観測する（P1の土台）。

## なぜ仕様書だけで設計しないか
仕様書はあるが、**実データが仕様どおりとは限らない**。今日だけでも
「`02`＝出願人・代理人」「`.BIN`もマスタ構造」という推測が2つとも外れている。
`field_map.yaml` の2プロファイルは**実際に出てくるタグを数えて**決める。

## 観測すること
- 要素パス（ルートからの相対パス）ごとの出現数と、値の例
- SGML期／XML期で同じ情報がどのパスに来るか（＝2プロファイルの対応表）

## 読み方の注意（実測済みの癖）
- 文字コードは **EUC-JP**、XML宣言なし、ルート要素なし
- 1ファイルにレコードが約1,000個フラットに並ぶ**非整形式**。前後を包んでから読む
- SGML期は `<fundamental-article-info>`、XML期は `<jp:infdoc>` がレコード境界

出力: `data/inventory/seiri_structure_<master>_<fmt>.txt`
"""
from __future__ import annotations

import argparse
import csv
import io
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from lxml import etree  # noqa: E402

from patentpipe.iso_reader import IsoImage  # noqa: E402

INVENTORY = Path(__file__).resolve().parents[1] / "data" / "inventory" / "iso_contents.csv"
OUTDIR = Path(__file__).resolve().parents[1] / "data" / "inventory"

# レコード境界の候補（どちらが出るかは世代で違う）
RECORD_TAGS = ("infdoc", "fundamental-article-info")


def pick_image(fmt: str, master: str) -> str | None:
    with INVENTORY.open(encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            if r["label_fmt"] == fmt and r["master"] == master:
                return r["iso_path"]
    return None


def wrap(raw: bytes) -> bytes:
    """非整形式のレコード列を、1本のXML文書として読める形に包む。

    原本は書き換えない（メモリ上のコピーだけを包む）。`jp:` 接頭辞が宣言なしで
    出てくるので、ダミーの名前空間宣言も足す。
    """
    head = b'<?xml version="1.0" encoding="EUC-JP"?>\n<probe-root xmlns:jp="urn:jp">\n'
    return head + raw + b"\n</probe-root>\n"


def path_of(elem, root_tag: str) -> str:
    parts = []
    cur = elem
    while cur is not None:
        name = etree.QName(cur).localname
        if name == root_tag:
            break
        parts.append(name)
        cur = cur.getparent()
    return "/".join(reversed(parts))


def probe(iso_path: str, master: str, limit: int) -> tuple[str, Counter, dict[str, str], int]:
    with IsoImage(iso_path) as iso:
        data = [m for m in iso.members(master=master) if m.ext in ("sgm", "xml")]
        if not data:
            raise SystemExit(f"{master} のデータファイルが無い: {iso_path}")
        member = sorted(data, key=lambda m: m.path)[0]
        with iso.open_member(member) as fh:
            raw = fh.read()

    tree = etree.parse(io.BytesIO(wrap(raw)), etree.XMLParser(recover=True, huge_tree=True))
    root = tree.getroot()

    rec_tag = ""
    for child in root:
        name = etree.QName(child).localname
        if name in RECORD_TAGS or not rec_tag:
            rec_tag = name
            break

    paths: Counter = Counter()
    samples: dict[str, str] = {}
    n = 0
    for rec in root:
        if etree.QName(rec).localname != rec_tag:
            continue
        n += 1
        if n > limit:
            break
        for elem in rec.iter():
            if elem is rec:
                continue
            p = path_of(elem, rec_tag)
            paths[p] += 1
            text = (elem.text or "").strip()
            if text and p not in samples:
                samples[p] = text[:60]
            for k, v in elem.attrib.items():
                ap = f"{p}@{etree.QName(k).localname if '}' in k else k}"
                paths[ap] += 1
                if v.strip() and ap not in samples:
                    samples[ap] = v.strip()[:60]
    return rec_tag, paths, samples, min(n, limit)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--master", default="appm")
    ap.add_argument("--limit", type=int, default=200, help="観測するレコード数")
    args = ap.parse_args()

    OUTDIR.mkdir(parents=True, exist_ok=True)
    for fmt in ("SGML", "XML"):
        iso = pick_image(fmt, args.master)
        if not iso:
            print(f"{fmt}/{args.master}: 該当イメージなし")
            continue
        rec_tag, paths, samples, n = probe(iso, args.master, args.limit)
        out = OUTDIR / f"seiri_structure_{args.master}_{fmt}.txt"
        lines = [
            f"# {args.master} / {fmt}",
            f"# image: {Path(iso).name}",
            f"# record tag: <{rec_tag}>   観測レコード数: {n}",
            f"# 異なり要素パス: {len(paths)}",
            "",
        ]
        for p, c in sorted(paths.items()):
            per = c / n
            lines.append(f"{c:>7} ({per:5.2f}/件)  {p}")
            if p in samples:
                lines.append(f"{'':>7}              例: {samples[p]}")
        out.write_text("\n".join(lines), encoding="utf-8")
        print(f"{fmt}: <{rec_tag}> {n}件 / 異なりパス {len(paths)} → {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
