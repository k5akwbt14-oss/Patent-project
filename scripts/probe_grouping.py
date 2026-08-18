"""「分野をどう切るか」を実データで比べる（設計判断のための観測）。

ユーザーの指摘: **企業の技術開発は新製品開発が目的なので、製品群で分けた方がよいのでは。**
そのとおりで、IPCは「発明が何であるか（技術）」の分類であって
「何のための製品か」の分類ではない。ただし手元にあるデータで
製品群をどう作るかは自明でないので、候補を4つ並べて実物を見る。

  A. IPCサブクラス（4桁 H01M）      … いま実装しているもの
  B. IPCメイングループ（H01M10）    … 1段細かい。製品に近づくか？
  C. Fタームテーマコード（5H029）   … 用途・目的の観点で作られた分類
  D. 発明の名称の頻出語             … 製品名そのもの。辞書も外部データも要らない

    set PATENTPIPE_SETTINGS=config\\settings.real.yaml
    python scripts/probe_grouping.py --build "日東電工"   # フレームを作って保存
    python scripts/probe_grouping.py                      # 保存済みで比較（速い）
"""
from __future__ import annotations

import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import polars as pl  # noqa: E402

from patentpipe.config import Settings  # noqa: E402

CACHE = Path("output/_frame_cache.parquet")
DEFAULT = ["[富士フイルム] 富士フイルム -ビジネスイノベーション", "[日東電工] 日東電工",
           "[住友化学] =住友化学", "[東レ] 東レ -エンジニアリング", "[三井化学] 三井化学"]


def build(lines: list[str]) -> pl.DataFrame:
    from patentpipe import views, webapp

    st = Settings.load()
    webapp._STATE.update(webapp._load())
    series = [s for s in webapp.resolve(lines, suggest=False) if s.names]
    frame = views.build_company_frame_for_names(
        st, [(n, s.sid) for s in series for n in s.names],
        {s.sid: s.label for s in series})
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    frame.write_parquet(CACHE)
    print(f"フレーム {frame.height:,} 行 -> {CACHE}")
    return frame


# --- D: 発明の名称から製品語を採る -----------------------------------------
# 形態素解析器は入れない（依存を増やさない方針）。日本語の特許タイトルは
# 「〜の製造方法」「〜装置」のように**型が決まっている**ので、
# 末尾側の名詞句を素朴に切り出すだけでかなり効く。

# 単独では製品を指さない語尾。これで終わる部分は1つ手前まで戻して見る
_GENERIC_TAIL = [
    "の製造方法", "の製造装置", "の製造", "の形成方法", "の生産方法",
    "およびその製造方法", "及びその製造方法", "とその製造方法",
    "の使用方法", "の製法", "の作製方法",
]
# これ単独では広すぎる語（もう1語前と結合して初めて意味を持つ）
_TOO_BROAD = {
    "装置", "方法", "システム", "製造方法", "組成物", "материал", "材料", "部材",
    "構造", "素子", "装置および方法", "製品", "物品", "その製造方法", "製造",
    "処理方法", "製造装置", "用組成物", "および", "その", "ならびに",
}
_SPLIT = re.compile(r"[、,／/]|および|及び|並びに|ならびに|\s+")


def product_terms(title: str) -> list[str]:
    """1つの発明の名称 → 製品語の候補（0〜2個）。"""
    if not title:
        return []
    t = title.strip()
    for tail in _GENERIC_TAIL:            # 「〜の製造方法」は製品名＋作り方
        if t.endswith(tail):
            t = t[: -len(tail)]
            break
    out: list[str] = []
    for part in _SPLIT.split(t):
        part = part.strip("　 ・()（）「」")
        if not part or len(part) < 3:
            continue
        if part in _TOO_BROAD:
            continue
        # 末尾から最大12文字を製品語とみなす（長い修飾はいったん捨てる）
        out.append(part[-12:] if len(part) > 12 else part)
    return out[:2]


def head_ngrams(terms: list[str], n_min: int = 3, n_max: int = 8) -> Counter:
    """製品語の**末尾n-gram**を数える。「非水電解液二次電池」→「二次電池」を拾うため。"""
    c: Counter = Counter()
    for t in terms:
        seen = set()
        for n in range(n_min, min(n_max, len(t)) + 1):
            g = t[-n:]
            if g in _TOO_BROAD or g in seen:
                continue
            seen.add(g)
            c[g] += 1
    return c


def show(name: str, counts: list[tuple[str, int, str]], total: int) -> None:
    print(f"\n=== {name} ===")
    for code, n, ex in counts[:15]:
        print(f"  {n:>7,} ({n / total:5.1%})  {code:<12} {ex[:58]}")


def main(argv: list[str]) -> int:
    if "--build" in argv:
        lines = [a for a in argv if not a.startswith("--")] or DEFAULT
        frame = build(lines)
    elif CACHE.exists():
        frame = pl.read_parquet(CACHE)
        print(f"フレーム {frame.height:,} 行（キャッシュ）")
    else:
        raise SystemExit("先に --build してください")

    total = frame.height

    def examples(df: pl.DataFrame, key: str) -> dict[str, str]:
        top = (df.drop_nulls("invention_title")
                 .group_by([key, "invention_title"]).len()
                 .sort("len", descending=True).group_by(key)
                 .agg(pl.col("invention_title").head(3).alias("ex")))
        return {r[key]: " ／ ".join(r["ex"]) for r in top.iter_rows(named=True)}

    # A. IPCサブクラス
    a = frame.with_columns(
        pl.coalesce(pl.col("ipc_primary"), pl.col("ipc_codes").list.first())
        .str.replace_all(r"\s", "").str.slice(0, 4).alias("k")).drop_nulls("k")
    ex = examples(a, "k")
    show("A. IPCサブクラス（4桁）",
         [(r["k"], r["len"], ex.get(r["k"], ""))
          for r in a.group_by("k").len().sort("len", descending=True).iter_rows(named=True)],
         total)

    # B. IPCメイングループ
    b = frame.with_columns(
        pl.coalesce(pl.col("ipc_primary"), pl.col("ipc_codes").list.first())
        .str.replace_all(r"\s", "").str.extract(r"^([A-Z]\d{2}[A-Z]\d+)").alias("k")
    ).drop_nulls("k")
    ex = examples(b, "k")
    show("B. IPCメイングループ",
         [(r["k"], r["len"], ex.get(r["k"], ""))
          for r in b.group_by("k").len().sort("len", descending=True).iter_rows(named=True)],
         total)

    # C. Fタームテーマコード（5桁）
    c = (frame.explode("fterm_codes").drop_nulls("fterm_codes")
              .with_columns(pl.col("fterm_codes").str.slice(0, 5).alias("k")))
    ex = examples(c, "k")
    show("C. Fタームテーマコード",
         [(r["k"], r["len"], ex.get(r["k"], ""))
          for r in c.group_by("k").len().sort("len", descending=True).iter_rows(named=True)],
         total)
    cov = frame.filter(pl.col("fterm_codes").list.len() > 0).height
    print(f"  ※Fタームが付いている出願 {cov:,} / {total:,} ({cov / total:.1%})")

    # D. 発明の名称の製品語
    titles = frame.get_column("invention_title").drop_nulls().to_list()
    terms: list[str] = []
    for t in titles:
        terms += product_terms(t)
    grams = head_ngrams(terms)
    print(f"\n=== D. 発明の名称の頻出語（{len(titles):,}件の名称から） ===")
    # 部分文字列で包含関係にあるものは長い方を優先して潰す
    picked: list[tuple[str, int]] = []
    for g, n in grams.most_common(400):
        if any(g in p and n <= c * 1.15 for p, c in picked):
            continue
        picked.append((g, n))
        if len(picked) >= 20:
            break
    for g, n in picked:
        print(f"  {n:>7,} ({n / total:5.1%})  {g}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
