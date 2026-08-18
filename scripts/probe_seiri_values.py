"""整理標準化データの「区別に使う属性」の値分布を数える（P1の詰め）。

構造観測(`probe_seiri_structure.py`)で、XML期には素直に読むと壊れる箇所が2つ見つかった。
どちらも**値の分布を見ないとマッピングを決められない**ので、ここで数える。

1. `publication-reference` が 1.57件/レコード出る。
   公開・登録・公告が**同じ要素名に混在**していて、`@kind-of-jp` で区別する。
   先頭を取るだけの実装だと、レコードによって公開番号だったり登録番号だったりする
2. `addressbook@lang` に ja / en がある。
   両方拾うと**出願人が二重に数えられる**（＝共同出願者数が水増しされる）

SGML期は要素名が分かれている（`unexamined-publication-info` / `registration-info`）ので
この問題は起きない。**2プロファイルが必要な理由そのもの。**

出力は標準出力（`data/inventory/seiri_values.txt` にも保存）。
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
OUT = Path(__file__).resolve().parents[1] / "data" / "inventory" / "seiri_values.txt"


def pick_image(fmt: str, master: str) -> str | None:
    with INVENTORY.open(encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            if r["label_fmt"] == fmt and r["master"] == master:
                return r["iso_path"]
    return None


def load_records(iso_path: str, master: str, limit: int):
    with IsoImage(iso_path) as iso:
        data = [m for m in iso.members(master=master) if m.ext in ("sgm", "xml")]
        member = sorted(data, key=lambda m: m.path)[0]
        with iso.open_member(member) as fh:
            raw = fh.read()
    wrapped = (b'<?xml version="1.0" encoding="EUC-JP"?>\n<probe-root xmlns:jp="urn:jp">\n'
               + raw + b"\n</probe-root>\n")
    tree = etree.parse(io.BytesIO(wrapped), etree.XMLParser(recover=True, huge_tree=True))
    root = tree.getroot()
    recs = list(root)[:limit]
    return recs


def local(elem) -> str:
    return etree.QName(elem).localname


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=500)
    args = ap.parse_args()

    lines: list[str] = []

    def emit(s: str = "") -> None:
        print(s, flush=True)
        lines.append(s)

    # ---- XML期: publication-reference の @kind-of-jp -----------------------
    iso = pick_image("XML", "appm")
    recs = load_records(iso, "appm", args.limit)
    emit(f"# XML期 appm  {Path(iso).name}  {len(recs)}レコード")
    emit()
    kinds: Counter = Counter()
    per_rec: Counter = Counter()
    samples: dict[str, tuple[str, str]] = {}
    for rec in recs:
        n = 0
        for pr in rec.iter():
            if local(pr) != "publication-reference":
                continue
            n += 1
            # 属性名は `jp:kind-of-jp` のように接頭辞付きで来る。原本に xmlns 宣言が
            # 無いので、こちらで束ねた URI が前に付く。localname で引き直すこと
            attrs = {(etree.QName(a).localname if "}" in a else a): v
                     for a, v in pr.attrib.items()}
            k = attrs.get("kind-of-jp") or f"(属性なし:{sorted(attrs) or '無'})"
            kinds[k] += 1
            if k not in samples:
                num = date = ""
                for e in pr.iter():
                    if local(e) == "doc-number" and not num:
                        num = (e.text or "").strip()
                    if local(e) == "date" and not date:
                        date = (e.text or "").strip()
                samples[k] = (num, date)
        per_rec[n] += 1
    emit("## publication-reference@kind-of-jp の分布")
    for k, c in kinds.most_common():
        num, date = samples.get(k, ("", ""))
        emit(f"  {k:<12} {c:>6} 件   例: doc-number={num} date={date}")
    emit()
    emit("## 1レコードあたりの publication-reference 個数")
    for n, c in sorted(per_rec.items()):
        emit(f"  {n} 個: {c:>5} レコード")
    emit()

    # ---- XML期: addressbook@lang ------------------------------------------
    langs: Counter = Counter()
    appl_per_rec: Counter = Counter()
    appl_ja_per_rec: Counter = Counter()
    with_id = Counter()
    for rec in recs:
        n_all = n_ja = 0
        for ap_el in rec.iter():
            if local(ap_el) != "applicant":
                continue
            for ab in ap_el.iter():
                if local(ab) != "addressbook":
                    continue
                lg = ab.get("lang") or "(なし)"
                langs[lg] += 1
                n_all += 1
                if lg == "ja":
                    n_ja += 1
                    has = any(local(e) == "registered-number" and (e.text or "").strip()
                              for e in ab.iter())
                    with_id["あり" if has else "なし"] += 1
        appl_per_rec[n_all] += 1
        appl_ja_per_rec[n_ja] += 1
    emit("## applicant/addressbook@lang の分布")
    for lg, c in langs.most_common():
        emit(f"  {lg:<8} {c:>6} 件")
    total_all = sum(n * c for n, c in appl_per_rec.items())
    total_ja = sum(n * c for n, c in appl_ja_per_rec.items())
    emit(f"  → 全部拾うと出願人 {total_all:,} 者、lang=ja だけなら {total_ja:,} 者"
         f"（{total_all / total_ja:.2f}倍の水増し）" if total_ja else "")
    emit()
    emit("## lang=ja の出願人のうち registered-number(識別番号) を持つ割合")
    tot = sum(with_id.values())
    for k, c in with_id.most_common():
        emit(f"  {k}: {c:,} 者 ({c / tot:.1%})")
    emit()

    # ---- SGML期: 対応する要素は分かれているか -----------------------------
    iso_s = pick_image("SGML", "appm")
    recs_s = load_records(iso_s, "appm", args.limit)
    emit(f"# SGML期 appm  {Path(iso_s).name}  {len(recs_s)}レコード")
    emit()
    tags: Counter = Counter()
    for rec in recs_s:
        for e in rec.iter():
            nm = local(e)
            if nm in ("unexamined-publication-number", "examined-publication-number",
                      "registration-number", "translation-publication-number",
                      "application-number", "identification-number"):
                tags[nm] += 1
    emit("## SGML期は番号の種類ごとに要素名が別（＝属性での判別が不要）")
    for k, c in tags.most_common():
        emit(f"  {k:<34} {c:>6} 件 ({c / len(recs_s):.2f}/レコード)")

    OUT.write_text("\n".join(lines), encoding="utf-8")
    print(f"\n→ {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
