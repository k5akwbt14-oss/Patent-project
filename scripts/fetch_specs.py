"""特許庁・INPITの仕様書を取得する（P0）。

**HDDには仕様書が同梱されていない**（同梱は本文の TextdataSpecification_20160418.pdf のみ）。
タグの正体・コード値の意味を確かめられる一次資料はWeb上にしかないので、
HDDを保管する前に手元へ落として固定しておく。

## 置き場
実体は `E:\\patent-master\\raw\\specs\\` に置き、**リポジトリには台帳(specs.csv)だけ**を載せる。
PDFを数百MB分Gitに入れるとクローンが重くなる一方、仕様書は再取得可能なので、
「どのURLの・どのハッシュのものを見て設計したか」が残っていれば再現できる。

フォルダ名・ファイル名は**人が開いて確認できること**を優先する。
INPIT配布のPDFは `100030125.pdf` のような通し番号名で中身が分からないため、
`01_表紙・主な変更点・概説.pdf` のように**読む順の番号＋日本語表題**を付けて保存する。

## 対象
- 整理標準化データ仕様書 SGML編 5.4 / XML編 2.2（INPIT）
  → 2002〜2019のイメージ1,135本を読むための一次資料。**2プロファイル設計の根拠**
  → XML編は正誤表が第10回まで出ている。本編だけ見ると古い定義のまま実装するので全部取る
- 特許情報標準データ仕様書 2025.3.24版（特許庁・shiyousho.zip 一括）
  → 標準データTSV（2026-02-28スナップショット）を読むための一次資料

特許庁サイトは既定のUser-Agentを403で弾くので、ブラウザのUAを名乗る。
"""
from __future__ import annotations

import csv
import hashlib
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

DEST = Path(r"E:\patent-master\raw\specs")
MANIFEST = Path(__file__).resolve().parents[1] / "docs" / "specs.csv"

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")

INPIT = "https://www.inpit.go.jp/content/{}.pdf"
JPO = "https://www.jpo.go.jp/system/laws/sesaku/data/keikajoho/document/{}"

# (フォルダ, 表題, URL)。フォルダは日本語で、読む順に番号を振る
SGML = "01_整理標準化データ仕様書_SGML編5.4"
XML_MAIN = "02_整理標準化データ仕様書_XML編2.2/本編"
XML_ERRATA = "02_整理標準化データ仕様書_XML編2.2/正誤表"
HYOJUN = "03_特許情報標準データ仕様書_2025.3.24"
CALENDAR = "04_バルクDLサイト公開カレンダー"

SPECS: list[tuple[str, str, str]] = [
    # ---- 整理標準化データ仕様書 SGML編 第5.4版 -----------------------------
    # 2002-2004年の主要マスタと、18年分の審判マスタはSGMLにしか無い
    *[(SGML, t, INPIT.format(n)) for t, n in [
        ("表紙・主な変更点", "100863207"),
        ("概説", "100863208"),
        ("第I章 データ仕様", "100863209"),
        ("第II章 データ項目一覧", "100863210"),
        ("第III章 コード表 表紙・目次・コード一覧", "100863211"),
        ("コード表(X0010)", "100863212"),
        ("コード表(A0020-A0080)", "100863213"),
        ("コード表(B0010-B0380)", "100863214"),
        ("コード表(C0010-C1630)", "100863215"),
        ("付録(新旧対応データ項目)", "100863216"),
    ]],
    # ---- 整理標準化データ仕様書 XML編 第2.2版 本編 -------------------------
    # 2004年以降の主要マスタ。本編だけ見ると古い定義のまま実装するので正誤表も必ず見ること
    *[(XML_MAIN, t, INPIT.format(n)) for t, n in [
        ("表紙・主な変更点・概説", "100030125"),
        ("第I章 データ仕様", "100030126"),
        ("第II章 データ項目一覧", "100030127"),
        ("第III章 コード表一覧", "100030128"),
        ("コード表(X0010)", "100030129"),
        ("コード表(B0010-B0390)", "100030130"),
        ("コード表(C0010-C1570)", "100030131"),
        ("付録", "100030132"),
    ]],
    # ---- 同 XML編 正誤表（第1回〜第10回）----------------------------------
    *[(XML_ERRATA, t, INPIT.format(n)) for t, n in [
        ("第1回正誤表", "100030133"),
        ("第1回正誤表 データ項目一覧", "100030134"),
        ("第1回正誤表 コード表(C0050)", "100030135"),
        ("第2回正誤表", "100030136"),
        ("第2回正誤表 コード表(C0860)", "100030137"),
        ("第3回正誤表", "100030138"),
        ("第3回正誤表 コード表(C0840)", "100030139"),
        ("第4回正誤表", "100540313"),
        ("第4回正誤表 コード表(C0250)", "100540314"),
        ("第5回正誤表", "100576226"),
        ("第5回正誤表 コード表(B0110)", "100576219"),
        ("第5回正誤表 コード表(B0300)", "100576220"),
        ("第5回正誤表 コード表(C0025)", "100576221"),
        ("第5回正誤表 コード表(C0210)", "100576222"),
        ("第6回正誤表", "100581334"),
        ("第6回正誤表 概説本文", "100581335"),
        ("第6回正誤表 第I章本文", "100581339"),
        ("第6回正誤表 コード表(C0050)", "100581245"),
        ("第7回正誤表", "100582481"),
        ("第7回正誤表 コード表(C0840)", "100582482"),
        ("第8回正誤表", "100646828"),
        ("第8回正誤表 データ項目一覧", "100646829"),
        ("第8回正誤表 コード表(B0090)", "100646830"),
        ("第8回正誤表 コード表(B0110)", "100646831"),
        ("第8回正誤表 コード表(C0860)", "100646832"),
        ("第8回正誤表 コード表(X0010)", "100646833"),
        ("第8回正誤表 奥付", "100646834"),
        ("第9回正誤表", "100776000"),
        ("第9回正誤表 コード表(B0090)", "100776001"),
        ("第9回正誤表 コード表(C0840)", "100776002"),
        ("第9回正誤表 コード表(C0860)", "100776003"),
        ("第10回正誤表", "100863100"),
        ("第10回正誤表 コード表(C0050)", "100863101"),
    ]],
    # ---- 特許情報標準データ仕様書 2025.3.24版（最新。標準データは2026-02-28版）--
    # 標準データTSVの列定義。zipを開くと第1〜5章のフォルダ構成で入っている
    (HYOJUN, "仕様書一式(zip)", JPO.format("keikajoho-20250324/shiyousho.zip")),
    (CALENDAR, "FY2026 公開年間カレンダー", JPO.format("index/fy2026_schedule.pdf")),
]

FIELDS = ["group", "title", "url", "filename", "size", "sha256", "fetched_at"]


class BlockedByWaf(OSError):
    """本文の代わりにWAFの門前払い（202＋空応答）が返ってきた。"""


def fetch(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "ja,en;q=0.9"})
    with urllib.request.urlopen(req, timeout=120) as r:  # noqa: S310 - 固定の公的サイト
        data = r.read()
        ctype = r.headers.get("Content-Type", "")
    # 特許庁(jpo.go.jp)はブラウザ以外を 202 + 空ボディ + text/html で弾く。
    # ここで弾かないと「0バイトのPDFを取得済み」として台帳に残り、後で気づけない。
    if not data or (ctype.startswith("text/html") and not url.endswith((".html", ".htm"))):
        raise BlockedByWaf(f"WAFに弾かれた（{len(data)}バイト / {ctype}）")
    return data


README_HEAD = """# 仕様書（一次資料）

`scripts/fetch_specs.py` が自動生成。**このフォルダは読むための資料置き場**で、
パイプラインは参照しない。ハッシュ付きの台帳はリポジトリの `docs/specs.csv`。

| フォルダ | 何の説明書か | いつ見るか |
|---|---|---|
| `01_整理標準化データ仕様書_SGML編5.4` | HDDのISO内 **SGML形式**（2001-2004の主要マスタ＋18年分の審判マスタ） | SGML期パーサを書くとき |
| `02_整理標準化データ仕様書_XML編2.2` | 同 **XML形式**（2004年以降の主要マスタ） | XML期パーサを書くとき。`正誤表` も必ず見る |
| `03_特許情報標準データ仕様書_2025.3.24` | SSDの `raw/standard_data` のTSVの列定義 | 標準データを読むとき。特に申請人登録マスタ＝名寄せの根幹 |
| `04_バルクDLサイト公開カレンダー` | 週次差分がいつ公開されるか | 定常更新(P8)を組むとき |

**SGML期とXML期でタグ名も階層も共通していない。** どちらの版を読んでいるか必ず確認すること。

"""


def _write_readme(rows: list[dict]) -> None:
    """フォルダを開いた人が中身を把握できるよう、目次を置く。"""
    lines = [README_HEAD, "## 収録ファイル\n"]
    current = ""
    for r in rows:
        if r["group"] != current:
            current = r["group"]
            lines.append(f"\n### {current}\n")
        lines.append(f"- `{Path(r['filename']).name}` — {r['title']}（{r['size'] / 1e6:.2f}MB）")
    lines.append(f"\n---\n取得日: {time.strftime('%Y-%m-%d')}／計 {len(rows)} 件\n")
    # BOM付き。SSD上のファイルはメモ帳で直接開かれる前提
    (DEST / "README.md").write_text("\n".join(lines), encoding="utf-8-sig")


def main() -> int:
    DEST.mkdir(parents=True, exist_ok=True)
    MANIFEST.parent.mkdir(parents=True, exist_ok=True)

    rows: list[dict] = []
    failed: list[tuple[str, str]] = []
    seq: dict[str, int] = {}  # フォルダごとの連番（読む順を保つ）
    for i, (group, title, url) in enumerate(SPECS, 1):
        gdir = DEST / group
        gdir.mkdir(parents=True, exist_ok=True)
        ext = url.rsplit(".", 1)[-1]
        seq[group] = seq.get(group, 0) + 1
        # INPITは全部 100030125.pdf のような番号名で中身が分からない。
        # 「読む順の番号＋日本語表題」に付け替えて、開かなくても見当がつくようにする
        safe = "".join(c for c in title if c not in r'\/:*?"<>|').strip()
        out = gdir / f"{seq[group]:02d}_{safe}.{ext}"

        if out.exists() and out.stat().st_size > 0:
            data = out.read_bytes()
        else:
            try:
                data = fetch(url)
            except (urllib.error.URLError, OSError) as e:
                failed.append((url, repr(e)))
                print(f"  [{i}/{len(SPECS)}] NG {title}: {e}", flush=True)
                continue
            out.write_bytes(data)
            time.sleep(0.5)  # 公的サイトに連続で叩き込まない

        rows.append({
            "group": group, "title": title, "url": url,
            "filename": out.relative_to(DEST).as_posix(),
            "size": len(data), "sha256": hashlib.sha256(data).hexdigest(),
            "fetched_at": time.strftime("%Y-%m-%d"),
        })
        print(f"  [{i}/{len(SPECS)}] {len(data) / 1e6:6.2f}MB  {title}", flush=True)

    with MANIFEST.open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)

    _write_readme(rows)

    total = sum(r["size"] for r in rows)
    print(f"\n{len(rows)}件 / {total / 1e6:.1f}MB → {DEST}")
    print(f"台帳: {MANIFEST}")
    if failed:
        print(f"★取得できなかった {len(failed)} 件:")
        for url, err in failed:
            print(f"  {url}: {err}")
        print(
            "\njpo.go.jp はブラウザ以外を弾く（202＋空応答）。curl・PowerShell・セッション"
            "クッキーのいずれでも通らないので、上記URLは**ブラウザで開いて手動保存**し、\n"
            f"  {DEST / 'hyojun_20250324'}\n"
            "へ置いてから、このスクリプトをもう一度流して台帳に載せること。"
        )
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
