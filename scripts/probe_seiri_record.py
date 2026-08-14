"""XML期のレコードを1件まるごと開いて、番号系の並びを目で確認する（P1の詰め）。

XML期は公開・登録・公告・公表が **`publication-reference` という同じ要素名**に混在し、
`jp:kind-of-jp` 属性でしか区別できない。値の分布は
`probe_seiri_values.py` で A/B9/T/B/NA/S と分かったが、
**どれを `registration_number` に採るか**はレコード単位の並びを見ないと決められない。

（SGML期は `registration-info/registration-number` と要素名が分かれているので迷う余地がない）
"""
from __future__ import annotations

import argparse
import csv
import io
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from lxml import etree  # noqa: E402

from patentpipe.iso_reader import IsoImage  # noqa: E402

INVENTORY = Path(__file__).resolve().parents[1] / "data" / "inventory" / "iso_contents.csv"
OUT = Path(__file__).resolve().parents[1] / "data" / "inventory" / "seiri_record_sample.txt"

# 番号系として並べて見たい要素
NUM_PARENTS = ("application-reference", "publication-reference", "printed-with-grant",
               "registration-info", "patent-info")


def local(e) -> str:
    return etree.QName(e).localname


def attrs_of(e) -> dict[str, str]:
    return {(etree.QName(a).localname if "}" in a else a): v for a, v in e.attrib.items()}


def child_text(e, name: str) -> str:
    for c in e.iter():
        if local(c) == name:
            return (c.text or "").strip()
    return ""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--records", type=int, default=8)
    ap.add_argument("--kind", help="この kind-of-jp を含むレコードだけ見る（例: B9）")
    ap.add_argument("--exact", type=int, help="publication-reference がちょうどN個のレコードだけ")
    args = ap.parse_args()

    iso = None
    with INVENTORY.open(encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            if r["label_fmt"] == "XML" and r["master"] == "appm":
                iso = r["iso_path"]
                break

    with IsoImage(iso) as img:
        data = [m for m in img.members(master="appm") if m.ext == "xml"]
        with img.open_member(sorted(data, key=lambda m: m.path)[0]) as fh:
            raw = fh.read()

    wrapped = (b'<?xml version="1.0" encoding="EUC-JP"?>\n<probe-root xmlns:jp="urn:jp">\n'
               + raw + b"\n</probe-root>\n")
    root = etree.parse(io.BytesIO(wrapped),
                       etree.XMLParser(recover=True, huge_tree=True)).getroot()

    lines = [f"# XML期 appm  {Path(iso).name}", ""]
    shown = 0
    for rec in root:
        # 番号が2つ以上あるレコードを優先して見る（1つだけだと並びが分からない）
        prs = [e for e in rec.iter() if local(e) == "publication-reference"]
        kinds = {attrs_of(e).get("kind-of-jp", "") for e in prs}
        if args.exact is not None:
            if len(prs) != args.exact:
                continue
        elif len(prs) < 2:
            continue
        if args.kind and args.kind not in kinds:
            continue
        shown += 1
        if shown > args.records:
            break
        lines.append(f"--- レコード {shown} ---")
        for e in rec.iter():
            nm = local(e)
            if nm not in NUM_PARENTS:
                continue
            a = attrs_of(e)
            kind = a.get("kind-of-jp") or a.get("appl-type") or ""
            lines.append(
                f"  {nm:<22} kind={kind:<4} doc-number={child_text(e, 'doc-number'):<14}"
                f" date={child_text(e, 'date'):<9} kind-code={child_text(e, 'kind')}"
            )
        title = ""
        for e in rec.iter():
            if local(e) == "invention-title":
                title = (e.text or "").strip()
                break
        lines.append(f"  invention-title: {title[:50]}")
        lines.append("")

    OUT.write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))
    print(f"→ {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
