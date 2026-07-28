"""合成HDDサンプルデータ生成。

実データ(HDD)到着前に、パイプライン全体を通しで動かすためのダミーデータを作る。
- 特許情報標準データ（想定TSVテーブル群: 出願情報/出願人情報/分類情報）
    data/sample/hdd_raw/standard_data/<更新日>/ に application/applicant/classification.tsv
    複数の更新日フォルダに分割 → extract のチャンク処理を実際に走らせる。
- 整理標準化データ（SGML/XML の小サンプル）
    data/sample/hdd_raw/seiri_hyojunka/*.xml

5社（住友化学/日東電工/東レ/富士フイルム/三井化学）＋ノイズ他社を含め、
2011〜2025年の範囲でランダム生成する。社名は表記ゆれ（旧名/英字/法人格）を混ぜる。
リードタイム指標が意味を持つよう、企業ごとに出願→公開の月数を変える。
"""
from __future__ import annotations

import csv
import random
import shutil
from datetime import date, timedelta
from pathlib import Path
from xml.sax.saxutils import escape

# リポジトリルート（このファイルは scripts/ 直下）
ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "sample" / "hdd_raw"

SEED = 20260724
random.seed(SEED)

# 会社ごとの (出願人名の表記ゆれ候補, 公開までの平均月数) 。
# 月数が小さいほど「本気度が高い」設定（lead_time 指標の検証用に差を付ける）。
COMPANIES = {
    "住友化学": (["住友化学株式会社", "住友化学", "Sumitomo Chemical Co., Ltd."], 16),
    "日東電工": (["日東電工株式会社", "Nitto Denko Corporation", "ニットー"], 12),
    "東レ": (["東レ株式会社", "東洋レーヨン", "Toray Industries"], 20),
    "富士フイルム": (["富士フイルム株式会社", "富士写真フイルム", "FUJIFILM"], 14),
    "三井化学": (["三井化学株式会社", "Mitsui Chemicals, Inc."], 18),
}

# マッチしてはいけないノイズ他社
NOISE = ["日立製作所", "パナソニック株式会社", "Sony Corporation", "株式会社デンソー", "旭化成株式会社"]

# 分類コード候補（IPCサブクラス4桁 / FIは4桁+展開）
IPC_POOL = ["G02B", "H01L", "C08J", "C08L", "G02F", "H01M", "C09J", "B32B", "G06F", "H04N"]
FI_POOL = ["G02B5/30", "H01L51/50", "C08J5/18", "C08L23/00", "G02F1/13", "H01M4/00", "C09J7/00"]

# 発明者プール（個人依存度=キーパーソン指標の検証用）。会社ごとに「エース発明者」を数名置き、
# 高確率で登場させて集中度に差を付ける。※発明者名は内部処理限定・公開Webでは実名を出さない方針。
_ACE_INVENTORS = {
    "住友化学": ["田中一郎", "鈴木花子"],
    "日東電工": ["佐藤太郎"],  # 1名依存＝高リスクを演出
    "東レ": ["高橋健", "伊藤誠", "渡辺洋"],
    "富士フイルム": ["山本翔", "中村隆"],
    "三井化学": ["小林明", "加藤清"],
}
_GENERIC_INVENTORS = [f"発明者{n:03d}" for n in range(60)]

# --- Fターム（課題×解決手段マップの素材）----------------------------------
# 実データの形式: <テーマ5桁><観点2字><数字2桁> 例 5H050AA12
#   観点(AA/BB…)の意味はテーマごとにPMGSで定義される。ここでは合成データなので
#   AA=課題 / BB=解決手段 と決め打ちし、config/problem_solution.yaml と対応させる。
_FTERM_THEME = {          # IPCサブクラス → テーマコード（合成データ用の対応）
    "H01M": "5H050", "G02B": "2H049", "G02F": "2H090", "H01L": "5F110",
    "C08J": "4F071", "C08L": "4J002", "C09J": "4J040", "B32B": "4F100",
    "G06F": "5B011", "H04N": "5C122",
}
_DEFAULT_THEME = "5H050"

# 課題(AA)と解決手段(BB)の候補。番号は config/problem_solution.yaml のラベルと対応。
_PROBLEMS = ["AA01", "AA02", "AA03", "AA04", "AA05", "AA06", "AA07", "AA08"]
_SOLUTIONS = ["BB01", "BB02", "BB03", "BB04", "BB05", "BB06", "BB07", "BB08"]

# 課題ごとに「取られやすい解決手段」を重く。一様乱数だとマップが真っ平らになり、
# バブルマトリクスの見た目（＝濃淡の読みやすさ）を検証できないため。
_SOLUTION_BIAS = {
    "AA01": ["BB01", "BB01", "BB02", "BB03"],          # エネルギー密度↑ ← 材料組成
    "AA02": ["BB01", "BB04", "BB04", "BB03"],          # 耐久性↑ ← 表面処理
    "AA03": ["BB06", "BB07", "BB07", "BB02"],          # 安全性↑ ← 制御
    "AA04": ["BB05", "BB05", "BB01", "BB06"],          # コスト↓ ← 製造プロセス
    "AA05": ["BB05", "BB06", "BB08"],                  # 生産性↑ ← 装置/検査
    "AA06": ["BB01", "BB02", "BB05"],
    "AA07": ["BB03", "BB03", "BB04"],                  # 薄型化 ← 層構成
    "AA08": ["BB03", "BB04", "BB01"],                  # 光学特性 ← 層構成/表面
}

# 会社ごとの課題の偏り（競合比較の記事で差が出るように）。
_COMPANY_PROBLEM_BIAS = {
    "住友化学": ["AA01", "AA04", "AA06"],
    "日東電工": ["AA07", "AA08", "AA03"],
    "東レ": ["AA02", "AA07", "AA04"],
    "富士フイルム": ["AA08", "AA03", "AA05"],
    "三井化学": ["AA04", "AA06", "AA01"],
}


def _pick_fterms(comp: str | None, ipcs: list[str]) -> list[str]:
    """1出願に 課題1〜2 × 解決手段1〜2 のFタームを付ける（実データも複数付与）。"""
    theme = _FTERM_THEME.get(ipcs[0] if ipcs else "", _DEFAULT_THEME)
    pool = _PROBLEMS + _COMPANY_PROBLEM_BIAS.get(comp or "", [])
    problems = list({random.choice(pool) for _ in range(random.randint(1, 2))})
    solutions: set[str] = set()
    for p in problems:
        solutions.add(random.choice(_SOLUTION_BIAS.get(p, _SOLUTIONS)))
        if random.random() < 0.3:
            solutions.add(random.choice(_SOLUTIONS))
    return [f"{theme}{code}" for code in problems + sorted(solutions)]


def _pick_inventors(comp: str) -> list[str]:
    """会社の発明者を1〜3名選ぶ。エースを高確率で含め、集中度に差を付ける。"""
    aces = _ACE_INVENTORS.get(comp, [])
    invs: list[str] = []
    if aces and random.random() < 0.6:
        invs.append(random.choice(aces))
    while len(invs) < random.randint(1, 3):
        cand = random.choice(_GENERIC_INVENTORS + aces)
        if cand not in invs:
            invs.append(cand)
    return invs

YEAR_START, YEAR_END = 2011, 2025


def _rand_date(year: int) -> date:
    start = date(year, 1, 1)
    return start + timedelta(days=random.randint(0, 364))


def _add_months(d: date, months: int) -> date:
    m = d.month - 1 + months
    y = d.year + m // 12
    mo = m % 12 + 1
    day = min(d.day, 28)
    return date(y, mo, day)


def _gen_records(n: int) -> list[dict]:
    """1出願=1レコードの基本データを生成。"""
    recs = []
    names = list(COMPANIES.keys())
    for i in range(n):
        # 8割は対象5社、2割はノイズ他社
        applicants = []
        primary_comp = None
        if random.random() < 0.8:
            comp = random.choice(names)
            primary_comp = comp
            variants, avg_months = COMPANIES[comp]
            applicants.append(random.choice(variants))
            # 15%は共同出願（別の対象社を第2出願人に）→ 各社フルカウント/共同比率の検証用
            if random.random() < 0.15:
                other = random.choice([n for n in names if n != comp])
                applicants.append(random.choice(COMPANIES[other][0]))
        else:
            applicants.append(random.choice(NOISE))
            avg_months = random.randint(10, 30)

        # 発明者（対象社なら会社別プールから、ノイズ社なら汎用から）
        if primary_comp:
            inventors = _pick_inventors(primary_comp)
        else:
            inventors = random.sample(_GENERIC_INVENTORS, k=random.randint(1, 3))

        year = random.randint(YEAR_START, YEAR_END)
        app_d = _rand_date(year)
        # 公開: 平均月数 ± ばらつき
        months = max(2, int(random.gauss(avg_months, 3)))
        pub_d = _add_months(app_d, months)

        app_num = f"JP{year}-{100000 + i:06d}"
        pub_num = f"JP{pub_d.year}-A{200000 + i:06d}"

        # 6割は登録あり
        if random.random() < 0.6:
            reg_d = _add_months(pub_d, random.randint(6, 30))
            reg_num = f"JP{reg_d.year}-B{300000 + i:06d}"
            reg_ds = reg_d.strftime("%Y-%m-%d")
        else:
            reg_num, reg_ds = "", ""

        # 分類: 1〜3個。筆頭は H01M/G02B に寄せる（1テーマに件数が集まらないと
        # 課題×解決手段マップが1件セルだらけになり、図の検証にならないため）。
        head = random.choices(IPC_POOL, weights=[3, 2, 1, 1, 2, 6, 1, 1, 1, 1], k=1)
        rest = [c for c in random.sample(IPC_POOL, k=random.randint(0, 2)) if c != head[0]]
        ipcs = head + rest
        fis = random.sample(FI_POOL, k=random.randint(1, 2))

        recs.append(
            {
                "app_num": app_num,
                "app_date": app_d.strftime("%Y-%m-%d"),
                "pub_num": pub_num,
                "pub_date": pub_d.strftime("%Y-%m-%d"),
                "reg_num": reg_num,
                "reg_date": reg_ds,
                "title": f"サンプル発明 {i}（{'/'.join(ipcs)}）",
                "applicants": applicants,
                "inventors": inventors,
                "ipcs": ipcs,
                "fis": fis,
                "fterms": _pick_fterms(primary_comp, ipcs),
            }
        )
    return recs


def _write_standard_data(recs: list[dict], n_partitions: int = 3) -> None:
    """標準データTSVを更新日フォルダ単位で分割書き出し。"""
    base = RAW / "standard_data"
    # レコードをパーティションへ振り分け
    parts = [recs[i::n_partitions] for i in range(n_partitions)]
    for pi, part in enumerate(parts):
        upd = f"2026-07-{20 + pi:02d}"  # 更新日フォルダ
        d = base / upd
        d.mkdir(parents=True, exist_ok=True)

        # 出願情報テーブル
        with (d / "application.tsv").open("w", encoding="utf-8", newline="") as f:
            w = csv.writer(f, delimiter="\t")
            w.writerow(["app_num", "app_date", "pub_num", "pub_date", "reg_num", "reg_date", "title"])
            for r in part:
                w.writerow([r["app_num"], r["app_date"], r["pub_num"], r["pub_date"], r["reg_num"], r["reg_date"], r["title"]])

        # 出願人情報テーブル（1出願=複数行想定）
        with (d / "applicant.tsv").open("w", encoding="utf-8", newline="") as f:
            w = csv.writer(f, delimiter="\t")
            w.writerow(["app_num", "applicant_name"])
            for r in part:
                for nm in r["applicants"]:
                    w.writerow([r["app_num"], nm])

        # 分類情報テーブル（1出願=複数行想定, ipc/fiを行展開）
        with (d / "classification.tsv").open("w", encoding="utf-8", newline="") as f:
            w = csv.writer(f, delimiter="\t")
            w.writerow(["app_num", "ipc", "fi", "fterm"])
            for r in part:
                fterms = r.get("fterms", [])
                rows = max(len(r["ipcs"]), len(r["fis"]), len(fterms))
                for k in range(rows):
                    ipc = r["ipcs"][k] if k < len(r["ipcs"]) else ""
                    fi = r["fis"][k] if k < len(r["fis"]) else ""
                    ft = fterms[k] if k < len(fterms) else ""
                    w.writerow([r["app_num"], ipc, fi, ft])

        # 発明者情報テーブル（1出願=複数行）
        with (d / "inventor.tsv").open("w", encoding="utf-8", newline="") as f:
            w = csv.writer(f, delimiter="\t")
            w.writerow(["app_num", "inventor_name"])
            for r in part:
                for nm in r.get("inventors", []):
                    w.writerow([r["app_num"], nm])


def _write_seiri_hyojunka(recs: list[dict], n_files: int = 3) -> None:
    """整理標準化データ（SGML/XML）の小サンプルを書き出し。"""
    base = RAW / "seiri_hyojunka"
    base.mkdir(parents=True, exist_ok=True)
    parts = [recs[i::n_files] for i in range(n_files)]
    for fi_idx, part in enumerate(parts):
        lines = ['<?xml version="1.0" encoding="UTF-8"?>', "<patent-documents>"]
        for r in part:
            lines.append("  <patent-document>")
            lines.append(f"    <application-number>{escape(r['app_num'])}</application-number>")
            lines.append(f"    <application-date>{r['app_date']}</application-date>")
            lines.append(f"    <publication-number>{escape(r['pub_num'])}</publication-number>")
            lines.append(f"    <publication-date>{r['pub_date']}</publication-date>")
            if r["reg_num"]:
                lines.append(f"    <registration-number>{escape(r['reg_num'])}</registration-number>")
                lines.append(f"    <registration-date>{r['reg_date']}</registration-date>")
            lines.append(f"    <invention-title>{escape(r['title'])}</invention-title>")
            for nm in r["applicants"]:
                lines.append(f"    <applicant><name>{escape(nm)}</name></applicant>")
            for nm in r.get("inventors", []):
                lines.append(f"    <inventor><name>{escape(nm)}</name></inventor>")
            for ipc in r["ipcs"]:
                lines.append(f"    <classification-ipc>{ipc}</classification-ipc>")
            for fi in r["fis"]:
                lines.append(f"    <classification-fi>{escape(fi)}</classification-fi>")
            for ft in r.get("fterms", []):
                lines.append(f"    <f-term>{escape(ft)}</f-term>")
            lines.append("  </patent-document>")
        lines.append("</patent-documents>")
        (base / f"seiri_{fi_idx:02d}.xml").write_text("\n".join(lines), encoding="utf-8")


# 差分サンプルの規模（テストが参照する定数）
DIFF_NEW = 8        # 新規出願の件数
DIFF_UPDATES = 5    # 既存案件の状態変化（うち先頭2件は権利者変更＝権利移転）


def _build_diff(std_recs: list[dict]) -> tuple[list[dict], list[dict]]:
    """差分サンプルを組み立てる。

    - updates: 既存出願番号を再利用し、公開日付与・タイトル更新など状態変化を与える。
               先頭2件は出願人を別の対象社へ変更（権利移転=権利者変更のデモ）。
    - news:    新規出願（新しい出願番号）。
    upsert により updates は件数を増やさず上書き、news のみ純増するのが期待挙動。
    """
    updates = []
    for r in std_recs[:DIFF_UPDATES]:
        u = dict(r)
        u["applicants"] = list(r["applicants"])
        # 状態変化: 公開日を後ろ倒し＋タイトルに「（更新）」を付与
        ad = date.fromisoformat(r["app_date"])
        u["pub_date"] = _add_months(ad, 24).strftime("%Y-%m-%d")
        u["title"] = r["title"] + "（更新）"
        updates.append(u)
    # 権利移転: 先頭2件の出願人を東レへ変更
    for u in updates[:2]:
        u["applicants"] = ["東レ株式会社"]

    news = []
    base_i = 900000
    names = list(COMPANIES.keys())
    for k in range(DIFF_NEW):
        comp = names[k % len(names)]
        variants, avg_months = COMPANIES[comp]
        year = 2020 + (k % 6)  # 2020〜2025（対象期間内）
        app_d = _rand_date(year)
        pub_d = _add_months(app_d, avg_months)
        news.append(
            {
                "app_num": f"JP{year}-D{base_i + k:06d}",
                "app_date": app_d.strftime("%Y-%m-%d"),
                "pub_num": f"JP{pub_d.year}-A9{base_i + k:06d}",
                "pub_date": pub_d.strftime("%Y-%m-%d"),
                "reg_num": "",
                "reg_date": "",
                "title": f"差分新規発明 {k}",
                "applicants": [random.choice(variants)],
                "inventors": _pick_inventors(comp),
                "ipcs": random.sample(IPC_POOL, k=random.randint(1, 2)),
                "fis": random.sample(FI_POOL, k=1),
            }
        )
    return updates, news


def _write_diff(updates: list[dict], news: list[dict], update_date: str = "2026-08-01") -> None:
    """差分を新しい更新日フォルダとして standard_data 配下に書き出す。"""
    recs = updates + news
    d = RAW / "standard_data" / update_date
    d.mkdir(parents=True, exist_ok=True)

    with (d / "application.tsv").open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, delimiter="\t")
        w.writerow(["app_num", "app_date", "pub_num", "pub_date", "reg_num", "reg_date", "title"])
        for r in recs:
            w.writerow([r["app_num"], r["app_date"], r["pub_num"], r["pub_date"], r["reg_num"], r["reg_date"], r["title"]])

    with (d / "applicant.tsv").open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, delimiter="\t")
        w.writerow(["app_num", "applicant_name"])
        for r in recs:
            for nm in r["applicants"]:
                w.writerow([r["app_num"], nm])

    with (d / "classification.tsv").open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, delimiter="\t")
        w.writerow(["app_num", "ipc", "fi"])
        for r in recs:
            rows = max(len(r["ipcs"]), len(r["fis"]))
            for k in range(rows):
                ipc = r["ipcs"][k] if k < len(r["ipcs"]) else ""
                fi = r["fis"][k] if k < len(r["fis"]) else ""
                w.writerow([r["app_num"], ipc, fi])

    with (d / "inventor.tsv").open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, delimiter="\t")
        w.writerow(["app_num", "inventor_name"])
        for r in recs:
            for nm in r.get("inventors", []):
                w.writerow([r["app_num"], nm])


def main(n_standard: int = 3000, n_seiri: int = 60, with_diff: bool = False) -> dict:
    """サンプル生成。with_diff=True で差分サンプルも追加生成する。

    戻り値: 生成規模のメタ情報（テストが参照）。
    """
    # 決定論的に再生成（full再実行時も同一データ＝差分upsertが既存に確実に当たる）
    random.seed(SEED)
    # 前回生成物（差分フォルダ等の残骸）をクリーンにしてから作り直す
    if RAW.exists():
        shutil.rmtree(RAW)
    RAW.mkdir(parents=True, exist_ok=True)

    std_recs = _gen_records(n_standard)
    _write_standard_data(std_recs)

    # 整理標準化は過去分(2002〜2019/9)想定なので、古めのサブセットを別途生成
    old_years = _gen_records(n_seiri)
    _write_seiri_hyojunka(old_years)

    print(f"[sample] standard_data: {n_standard} 件（3更新日フォルダに分割） -> {RAW / 'standard_data'}")
    print(f"[sample] seiri_hyojunka: {n_seiri} 件（3 XMLファイル） -> {RAW / 'seiri_hyojunka'}")

    meta = {"n_standard": n_standard, "n_seiri": n_seiri, "diff_new": 0, "diff_updates": 0}

    if with_diff:
        updates, news = _build_diff(std_recs)
        _write_diff(updates, news)
        meta["diff_new"] = len(news)
        meta["diff_updates"] = len(updates)
        # 更新対象の app_num（テスト検証用）
        meta["updated_app_nums"] = [u["app_num"] for u in updates]
        print(f"[sample] diff: 新規 {len(news)} 件 + 更新 {len(updates)} 件 -> {RAW / 'standard_data' / '2026-08-01'}")

    return meta


if __name__ == "__main__":
    main()
