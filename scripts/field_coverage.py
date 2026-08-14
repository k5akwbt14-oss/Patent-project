"""実レコードの項目のうち、いま何割を取り出せているかを測る。

## なぜ測るか
整理標準化データは**取り出さなかった項目を後から取れない**（＝再変換が要る。実測28時間）。
HDDは保管するので取り直せはするが、安くはない。
「どれだけ捨てているか」を数字で把握してから、拾う範囲を決める。

観測した項目パス（`probe_seiri_structure.py` の結果）と、
`field_map.yaml` が実際にマッピングしているパスを突き合わせる。

出力: `data/inventory/field_coverage_<master>_<fmt>.txt`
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

from patentpipe.config import load_field_map  # noqa: E402
from patentpipe.iso_reader import IsoImage  # noqa: E402
from patentpipe.parsers.seiri_iso import wrap_records  # noqa: E402

JP = "http://www.jpo.go.jp"
INVENTORY = Path(__file__).resolve().parents[1] / "data" / "inventory" / "iso_contents.csv"
OUTDIR = Path(__file__).resolve().parents[1] / "data" / "inventory"


def qual(e) -> str:
    q = etree.QName(e)
    return f"jp:{q.localname}" if q.namespace == JP else q.localname


def mapped_paths(fm: dict, master: str, profile: str) -> set[str]:
    """field_map がそのプロファイルで触っているパスを集める。"""
    pcfg = (fm["seiri_hyojunka"]["masters"].get(master) or {}).get("profiles", {}).get(profile)
    if not pcfg:
        return set()
    base = pcfg.get("base", ".")
    prefix = "" if base in (".", "") else base + "/"
    out: set[str] = set()

    def norm(p: str) -> str:
        p = p.replace("/text()", "")
        # 述語は比較用に落とす（[@lang='ja'] の有無で別物にしない）
        while "[" in p:
            i, j = p.index("["), p.index("]")
            p = p[:i] + p[j + 1:]
        return prefix + p.strip("/")

    for path in pcfg.get("fields", {}).values():
        out.add(norm(path))
    for key in ("applicants", "agents", "inventors", "priorities"):
        spec = pcfg.get(key)
        if not spec:
            continue
        cont = spec["container"]
        for sub in ("name", "id", "country", "number", "date"):
            if sub in spec:
                out.add(norm(f"{cont}/{spec[sub]}"))
    ipc = pcfg.get("ipc")
    if ipc:
        for c in ipc.get("containers", []):
            for part in ipc["parts"]:
                out.add(norm(f"{c['path']}/{part}"))
            out.add(norm(f"{c['path']}/{ipc['primary_flag']}"))
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--master", default="appm")
    ap.add_argument("--fmt", default="SGML", choices=["SGML", "XML"])
    ap.add_argument("--records", type=int, default=300)
    args = ap.parse_args()

    with INVENTORY.open(encoding="utf-8") as fh:
        iso = next(r["iso_path"] for r in csv.DictReader(fh)
                   if r["master"] == args.master and r["label_fmt"] == args.fmt)
    with IsoImage(iso) as img:
        mem = sorted([m for m in img.members(master=args.master)
                      if m.ext in ("sgm", "xml")], key=lambda m: m.path)[0]
        with img.open_member(mem) as fh:
            raw = fh.read()

    root = etree.parse(io.BytesIO(wrap_records(raw)),
                       etree.XMLParser(recover=True, huge_tree=True)).getroot()

    # 値を持つ末端パスだけを数える（中間ノードは取り出す対象ではない）
    present: Counter = Counter()
    for rec in list(root)[: args.records]:
        for e in rec.iter():
            if e is rec or len(e):        # 子がある = 中間ノード
                continue
            if not (e.text or "").strip():
                continue
            parts = []
            cur = e
            while cur is not None and cur is not rec:
                parts.append(qual(cur))
                cur = cur.getparent()
            present["/".join(reversed(parts))] += 1

    profile = {"SGML": "sgml", "XML": "xml"}[args.fmt]
    mapped = mapped_paths(load_field_map(), args.master, profile)
    n = min(len(list(root)), args.records)

    covered = {p for p in present if p in mapped}
    missing = {p: c for p, c in present.items() if p not in mapped}

    lines = [
        f"# {args.master} / {args.fmt}  {Path(iso).name}  {n}レコード",
        f"# 値のある項目パス: {len(present)}  マッピング済み: {len(covered)}"
        f"  未マッピング: {len(missing)}",
        f"# 取得率（項目数ベース）: {len(covered) / len(present):.1%}",
        "",
        "## 取れていない項目（出現頻度の高い順）",
    ]
    for p, c in sorted(missing.items(), key=lambda kv: -kv[1]):
        lines.append(f"  {c / n:6.2f}/件  {p}")
    lines += ["", "## 取れている項目"]
    for p in sorted(covered):
        lines.append(f"  {present[p] / n:6.2f}/件  {p}")

    out = OUTDIR / f"field_coverage_{args.master}_{args.fmt}.txt"
    out.write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines[:4]))
    print(f"\n上位の未取得項目:")
    for p, c in sorted(missing.items(), key=lambda kv: -kv[1])[:15]:
        print(f"  {c / n:6.2f}/件  {p}")
    print(f"\n→ {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
