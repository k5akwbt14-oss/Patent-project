"""XML期のレコードで、どの要素が名前空間に属しているかを確認する。

`field_map.yaml` のXML側プロファイルが**全項目0%**になったので、その原因を特定する。
構造観測(`probe_seiri_structure.py`)は localname だけを見ていたため、
接頭辞の有無が見えていなかった。
"""
from __future__ import annotations

import csv
import io
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from lxml import etree  # noqa: E402

from patentpipe.iso_reader import IsoImage  # noqa: E402

INVENTORY = Path(__file__).resolve().parents[1] / "data" / "inventory" / "iso_contents.csv"


def main() -> int:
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

    print("=== 原本の先頭300バイト（生） ===")
    print(raw[:300].decode("euc-jp", "replace"))
    print()

    wrapped = (b'<?xml version="1.0" encoding="EUC-JP"?>\n<r xmlns:jp="urn:jpo:seiri">\n'
               + raw + b"\n</r>\n")
    root = etree.parse(io.BytesIO(wrapped),
                       etree.XMLParser(recover=True, huge_tree=True)).getroot()

    rec = root[0]
    print(f"=== レコード要素: {rec.tag!r}")
    print()
    ns_count: Counter = Counter()
    for e in rec.iter():
        uri = etree.QName(e).namespace or "(名前空間なし)"
        ns_count[uri] += 1
    print("=== レコード内の要素が属する名前空間 ===")
    for uri, c in ns_count.most_common():
        print(f"  {uri}: {c} 要素")
    print()
    print("=== 直下の子要素（先頭10件）の生タグ ===")
    for child in list(rec)[:10]:
        print(f"  {child.tag!r}")
    print()

    # XPathをそのまま書けるよう、接頭辞つきの完全パスを出す
    JP = "http://www.jpo.go.jp"

    def qual(e) -> str:
        q = etree.QName(e)
        return f"jp:{q.localname}" if q.namespace == JP else q.localname

    def full_path(e) -> str:
        parts = []
        cur = e
        while cur is not None and cur is not rec:
            parts.append(qual(cur))
            cur = cur.getparent()
        return "/".join(reversed(parts))

    WANT = ("doc-number", "date", "invention-title", "name", "registered-number",
            "number-of-claim-in-application", "number-of-claim-in-registration",
            "addressbook", "publication-reference", "application-reference",
            "IPC-section", "IPC-classification")
    seen: dict[str, str] = {}
    for e in rec.iter():
        ln = etree.QName(e).localname
        if ln not in WANT:
            continue
        p = full_path(e)
        if p not in seen:
            seen[p] = (e.text or "").strip()[:40]
    print("=== XPathに使う完全パス（接頭辞つき） ===")
    for p, v in sorted(seen.items()):
        print(f"  {p}")
        if v:
            print(f"      例: {v}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
