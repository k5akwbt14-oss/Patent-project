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


def _extras_paths(iso: str, master: str, profile: str, limit: int) -> set[str]:
    """パーサを実際に走らせ、extras・経過情報・IPC等で拾えたパスを集める。

    設定を読むだけでは「丸ごと拾う」経路が見えないので、実物で確かめる。
    """
    from patentpipe.parsers.seiri_iso import SeiriIsoParser

    fm = load_field_map()
    parser = SeiriIsoParser(fm)
    pcfg = fm["seiri_hyojunka"]["masters"][master]["profiles"][profile]

    base = pcfg.get("base", ".")
    bprefix = "" if base in (".", "") else base + "/"

    def _strip(path: str) -> str:
        while "[" in path:
            i, j = path.index("["), path.index("]")
            path = path[:i] + path[j + 1:]
        return path.replace("/text()", "").strip("/")

    # 経過情報・出願人などは「コンテナ配下を丸ごと」拾う。
    # 照合は コンテナのパス + 実際に拾えた要素名 で行う
    event_conts = [bprefix + _strip(e["container"]) for e in pcfg.get("events", [])]
    people_conts = [_strip(pcfg[k]["container"])
                    for k in ("applicants", "agents", "inventors") if k in pcfg]
    ipc_conts = [bprefix + _strip(c["path"])
                 for c in (pcfg.get("ipc") or {}).get("containers", [])]

    parser_ = parser
    got: set[str] = set()
    for rec in parser_.iter_records(iso, master, limit=limit):
        got |= {bprefix + k for k in rec.extras} | set(rec.extras)
        for ev in rec.events:
            for k in (ev.get("attributes") or {}):
                for cont in event_conts:
                    # パーサは localname で持つが、XML期の実パスには jp: が付く
                    got.add(f"{cont}/{k}")
                    got.add(f"{cont}/jp:{k}")
        for person_key, rows in (("applicants", rec.applicants),
                                 ("agents", rec.agents),
                                 ("inventors", rec.inventors)):
            spec = pcfg.get(person_key)
            if not spec or not rows:
                continue
            cont = bprefix + _strip(spec["container"])
            for sub in ("name", "id", "address"):
                if sub in spec:
                    got.add(f"{cont}/{_strip(spec[sub])}")
            # コンテナ配下を丸ごと拾っているので、実際に拾えた要素名で照合する
            for r in rows:
                for k in r:
                    if k.startswith("attr:^"):
                        # 親側の要素。コンテナの1つ上に付く
                        up = cont.rsplit("/", 1)[0]
                        got.add(f"{up}/{k[6:]}")
                    elif k.startswith("attr:"):
                        got.add(f"{cont}/{k[5:]}")
                        got.add(f"{cont}/jp:{k[5:]}")
        for pt in rec.parties:
            for spec in pcfg.get("parties", []):
                if spec["role"] != pt.get("role"):
                    continue
                cont = bprefix + _strip(spec["container"])
                for k in pt:
                    if k.startswith("attr:^"):
                        got.add(f"{cont.rsplit('/', 1)[0]}/{k[6:]}")
                    elif k.startswith("attr:"):
                        got.add(f"{cont}/{k[5:]}")
                got |= {f"{cont}/name", f"{cont}/address",
                        f"{cont}/identification-number"}
        # 引用（起案→文献の2段構造）と Fターム（テーマ+ターム連結）も
        # 専用処理で拾っているので、コンテナ配下を取得済みとみなす
        cspec = pcfg.get("citations")
        if cspec and rec.citations:
            cc = bprefix + _strip(cspec["container"])
            for sub in ("citation_type", "drafted_date", "document"):
                if sub in cspec:
                    got.add(f"{cc}/{_strip(cspec[sub])}")
        fspec = pcfg.get("fterm")
        if fspec and rec.fterms:
            fc = bprefix + _strip(fspec["container"])
            for sub in ("theme", "term"):
                if sub in fspec:
                    got.add(f"{fc}/{_strip(fspec[sub])}")
            for extra in ("F-term-additional-code", "jp:F-term-additional-code"):
                got.add(f"{fc}/{extra}")
        for cont in ipc_conts:
            for part in (pcfg.get("ipc") or {}).get("parts", []):
                got.add(f"{cont}/{_strip(part)}")
            for extra in ("IPC-version", "version-number", "IPC-identification-code",
                          "IPC-identification-sub-code", "IPC-left-mark",
                          "IPC-right-mark", "IPC-classification"):
                got.add(f"{cont}/{extra}")
                got.add(f"{cont}/jp:{extra}")
    return got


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

    # ★extras（明示マッピング以外を丸ごと拾う仕組み）で取れているものも「取得済み」。
    #   実際にパーサを走らせて、どのパスが拾えたかを突き合わせる
    via_extras = _extras_paths(iso, args.master, profile, args.records)
    covered = {p for p in present if p in mapped or p in via_extras}
    missing = {p: c for p, c in present.items() if p not in covered}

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
