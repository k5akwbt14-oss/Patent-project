"""申請人マスタと四法の出願人を突き合わせて、名寄せの土台を実測する（P5の下調べ）。

## なぜ測るか
「会社名の網羅性を上げるには商標・意匠のデータも要るのでは？」という問いに、
推測ではなく数字で答えるため。確認したいのは次の2点。

1. 申請人登録マスタ(03)は**四法共通の1本**か（法別に分かれていないか）
2. マスタ1,544,185件のうち、実際に特許を出している申請人はどれくらいか
   → 会社名サジェストを「マスタ全件」から作ると、**特許ゼロの会社が大量に候補に出て
     選んでもグラフが空になる**。その規模を先に知っておく

## 四法コード（実データで確認済み）
`yonpo_code`: 1=特許 / 2=実用新案 / 3=意匠 / 4=商標
02.tar.gz は `jiken_c_t_*`(商標) と `jiken_c_d_*`(意匠) で、**意匠・商標の案件データ**。
`docs/MASTER_PLAN.md` の「02＝出願人・代理人」は誤り。

tarはシーケンシャルに1回だけ舐める（gzはシークできないので飛ばし読みが効かない）。
"""
from __future__ import annotations

import json
import sys
import tarfile
import time
from pathlib import Path

RAW = Path(r"E:\patent-master\raw\standard_data\【出願マスタ・出願マスタ（20260228版）】\Daily_Update_To_20260228")
OUT = Path(__file__).resolve().parents[1] / "data" / "inventory" / "applicant_probe.json"

LAW = {"1": "特許", "2": "実用新案", "3": "意匠", "4": "商標"}

# 出願人・代理人テーブル（意匠・商標）。列: yonpo_code, shutugan_no, 識別(1)/代理人(2), コード…
APPLICANT_FILES = [
    "02/upd_jiken_c_d_shutugannindairinin.tsv",
    "02/upd_jiken_c_t_shutugannindairinin.tsv",
]
COL_YONPO, COL_KIND, COL_CODE = 0, 2, 3


def _lines(fh):
    """TSVを1行ずつ（先頭のヘッダは捨てる）。"""
    fh.readline()
    for raw in fh:
        yield raw.decode("utf-8", "replace").rstrip("\r\n").split("\t")


def read_master() -> dict[str, str]:
    """申請人登録マスタ → {識別番号: 名称}。"""
    path = RAW / "03.tar.gz"
    out: dict[str, str] = {}
    with tarfile.open(path, "r:gz") as t:
        fh = t.extractfile("03/upd_appl_reg_info.tsv")
        for c in _lines(fh):
            if len(c) > 2 and c[1]:
                out[c[1]] = c[2]
    return out


def read_design_trademark_applicants() -> dict[str, set[str]]:
    """意匠・商標の出願人識別番号を四法別に集める。"""
    path = RAW / "02.tar.gz"
    found: dict[str, set[str]] = {}
    wanted = set(APPLICANT_FILES)
    t0 = time.time()
    with tarfile.open(path, "r|gz") as t:  # ストリーム読み（1回通し）
        for member in t:
            if member.name not in wanted:
                continue
            fh = t.extractfile(member)
            n = 0
            for c in _lines(fh):
                n += 1
                # 種別1＝出願人（2は代理人なので除く）。コード空欄は識別番号未付与
                if len(c) > COL_CODE and c[COL_KIND] == "1" and c[COL_CODE].strip():
                    found.setdefault(LAW.get(c[COL_YONPO], c[COL_YONPO]), set()).add(c[COL_CODE])
            print(f"  {member.name}: {n:,} 行  {time.time() - t0:,.0f}s", flush=True)
    return found


def main() -> int:
    if not RAW.exists():
        print(f"SSDが見つからない: {RAW}")
        return 2

    print("申請人登録マスタ(03)を読み込み中...", flush=True)
    master = read_master()
    print(f"  申請人 {len(master):,} 件", flush=True)

    print("意匠・商標の出願人(02)を集計中...", flush=True)
    by_law = read_design_trademark_applicants()

    union: set[str] = set()
    result = {"master_total": len(master), "by_law": {}}
    for law, codes in sorted(by_law.items()):
        union |= codes
        in_master = sum(1 for c in codes if c in master)
        result["by_law"][law] = {"applicants": len(codes), "in_master": in_master}
        print(f"  {law}: 出願人 {len(codes):,} 者（うちマスタに載る {in_master:,} 者）")

    result["design_trademark_union"] = len(union)
    result["share_of_master"] = round(len(union) / len(master), 4)
    print(f"\n意匠・商標だけで マスタ {len(master):,} 件のうち "
          f"{len(union):,} 者（{len(union) / len(master):.1%}）を占める")

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"→ {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
