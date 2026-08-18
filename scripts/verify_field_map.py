"""field_map.yaml の2プロファイルを実データに当てて検証する（P1の受入テスト）。

設定を書いただけでは「XPathが1件も当たっていない」状態に気づけない。
**実際のISOからレコードを読み、項目ごとの充足率を出す。**

充足率の読み方（この標本の実測に基づく期待値）:
- `application_number` / `application_date` ... 100%でないとおかしい（キー項目）
- `registration_number` ................. 5〜8割。未登録の出願があるので100%にはならない
- `applicants[].id`（識別番号）........... SGML期 約5割 / XML期 約7割。
  制度以前の古い出願には付いていない
- `ipc_codes` ........................... 収録箇所によっては空。0%なら XPath を疑う

出力: `data/inventory/field_map_check_<profile>.txt`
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

INVENTORY = Path(__file__).resolve().parents[1] / "data" / "inventory" / "iso_contents.csv"
OUTDIR = Path(__file__).resolve().parents[1] / "data" / "inventory"

PROFILE_FMT = {"sgml": "SGML", "xml": "XML"}


def pick_image(fmt: str, master: str) -> str | None:
    with INVENTORY.open(encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            if r["label_fmt"] == fmt and r["master"] == master:
                return r["iso_path"]
    return None


def load_root(iso_path: str, master: str, ns_prefix: str, ns_uri: str):
    with IsoImage(iso_path) as iso:
        data = [m for m in iso.members(master=master) if m.ext in ("sgm", "xml")]
        member = sorted(data, key=lambda m: m.path)[0]
        with iso.open_member(member) as fh:
            raw = fh.read()
    # XML期はレコード側が自分で xmlns:jp を宣言するので、包む側の宣言は
    # SGML期（宣言なし）でXPathの接頭辞を解決するためのもの
    wrapped = (f'<?xml version="1.0" encoding="EUC-JP"?>\n'
               f'<seiri-root xmlns:{ns_prefix}="{ns_uri}">\n').encode("ascii") + raw + b"\n</seiri-root>\n"
    return etree.parse(io.BytesIO(wrapped),
                       etree.XMLParser(recover=True, huge_tree=True)).getroot(), member.path


def xp(node, path: str, ns: dict[str, str]) -> list[str]:
    try:
        res = node.xpath(path, namespaces=ns)
    except etree.XPathEvalError as e:
        raise SystemExit(f"XPathが不正: {path}  ({e})")
    return [str(r).strip() for r in res if str(r).strip()]


def build_ipc(rec_base, cfg: dict, ns: dict[str, str], profile: str) -> list[tuple[str, bool]]:
    """分解された要素を連結してIPCコードにする。戻り値は (コード, 筆頭か)。"""
    out: list[tuple[str, bool]] = []
    for cont in cfg["containers"]:
        for ipc_el in rec_base.xpath(cont["path"], namespaces=ns):
            pieces: list[str] = []
            for part in cfg["parts"]:
                vals = xp(ipc_el, f"{part}/text()", ns)
                pieces.append(vals[0] if vals else "")
            code = "".join(pieces)
            if not code:
                continue
            flag = xp(ipc_el, f"{cfg['primary_flag']}/text()", ns)
            out.append((code, bool(flag) and flag[0] == cfg["primary_value"]))
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--master", default="appm")
    ap.add_argument("--limit", type=int, default=300)
    ap.add_argument("--show", type=int, default=3, help="値を表示するレコード数")
    args = ap.parse_args()

    fm = load_field_map()["seiri_hyojunka"]
    ns = fm["namespaces"]
    ns_prefix, ns_uri = next(iter(ns.items()))

    mcfg = fm["masters"].get(args.master)
    if not mcfg:
        print(f"field_map に未定義のマスタ: {args.master}"
              f"（定義済み: {', '.join(sorted(fm['masters']))}）")
        return 2

    rc = 0
    for profile, pcfg in mcfg["profiles"].items():
        fmt = PROFILE_FMT[profile]
        iso = pick_image(fmt, args.master)
        if not iso:
            print(f"[{profile}] 該当イメージなし")
            continue
        root, member = load_root(iso, args.master, ns_prefix, ns_uri)

        filled: Counter = Counter()
        multi: Counter = Counter()
        appl_ids = Counter()
        n = 0
        shown: list[str] = []

        for rec in root:
            if etree.QName(rec).localname != pcfg["record_tag"]:
                continue
            n += 1
            if n > args.limit:
                break
            base = rec if pcfg["base"] == "." else (rec.xpath(pcfg["base"], namespaces=ns) or [None])[0]
            if base is None:
                continue

            row: dict[str, object] = {}
            for canon, path in pcfg["fields"].items():
                vals = xp(base, path, ns)
                if vals:
                    filled[canon] += 1
                    if len(vals) > 1:
                        multi[canon] += 1
                row[canon] = vals[0] if vals else None

            apps = []
            aspec = pcfg.get("applicants")
            if aspec:
                for ab in base.xpath(aspec["container"], namespaces=ns):
                    nm = xp(ab, aspec["name"], ns)
                    idv = xp(ab, aspec["id"], ns) if "id" in aspec else []
                    if nm:
                        apps.append((nm[0], idv[0] if idv else ""))
                        appl_ids["あり" if idv else "なし"] += 1
            if apps:
                filled["applicants"] += 1
            row["applicants"] = apps

            ipcs = build_ipc(base, pcfg["ipc"], ns, profile) if "ipc" in pcfg else []
            if ipcs:
                filled["ipc_codes"] += 1
            row["ipc_codes"] = ipcs

            if len(shown) < args.show:
                lines = [f"  レコード {n}"]
                for k, v in row.items():
                    if k in ("applicants", "ipc_codes"):
                        continue
                    lines.append(f"    {k:<24} {v}")
                lines.append(f"    {'applicants':<24} {apps}")
                lines.append(f"    {'ipc_codes':<24} {ipcs[:6]}")
                shown.append("\n".join(lines))

        total = min(n, args.limit)
        out_lines = [
            f"# profile={profile}  master={args.master}",
            f"# image : {Path(iso).name}",
            f"# member: {member}",
            f"# レコード数: {total}",
            "",
            "## 項目ごとの充足率",
        ]
        keys = list(pcfg["fields"].keys()) + ["applicants", "ipc_codes"]
        for k in keys:
            c = filled.get(k, 0)
            mark = "  ★0件" if c == 0 else ""
            extra = f"  (複数値あり {multi[k]}件)" if multi.get(k) else ""
            out_lines.append(f"  {k:<26} {c:>5}/{total}  {c / total:6.1%}{extra}{mark}")
            if c == 0:
                rc = 1
        tot_id = sum(appl_ids.values())
        if tot_id:
            out_lines += ["", "## 出願人の識別番号 保持率",
                          *[f"  {k}: {v:,} 者 ({v / tot_id:.1%})" for k, v in appl_ids.most_common()]]
        out_lines += ["", "## 抽出例", *shown]

        out = OUTDIR / f"field_map_check_{profile}.txt"
        out.write_text("\n".join(out_lines), encoding="utf-8")
        print("\n".join(out_lines))
        print(f"→ {out}\n")

    if rc:
        print("★ 充足率0%の項目がある。XPathを見直すこと")
    return rc


if __name__ == "__main__":
    sys.exit(main())
