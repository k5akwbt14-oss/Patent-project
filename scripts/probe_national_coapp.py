"""G5(全国出願総数)と G10(共同出願の相手方構成)が描けるかを実測する観測スクリプト。

本実装はしない。数字を出して可否判定の材料を持ち帰るだけ。

    set PATENTPIPE_SETTINGS=config\\settings.real.yaml
    python scripts/probe_national_coapp.py

タスク1: applications を出願年×law_cd で数え、特許庁公表値と桁・傾向を突合する
タスク2: applicants / applicant_master で日東電工の共同出願相手を
         「単願/国内企業/大学・研究機関/海外企業/個人」に分ける手掛かりを測る

重い集計は output/_probe_national.parquet / _probe_nitto.parquet /
_probe_nitto_applicants.parquet にキャッシュして再利用する。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import polars as pl  # noqa: E402

from patentpipe.config import Settings  # noqa: E402

ST = Settings.load()
MASTER = Path(ST.ssd_work) / "master"
OUT = Path("output")
F_NATIONAL = OUT / "_probe_national.parquet"
F_NITTO = OUT / "_probe_nitto.parquet"
F_NITTO_APPL = OUT / "_probe_nitto_applicants.parquet"


def scan(table: str) -> pl.LazyFrame:
    return pl.scan_parquet(str(MASTER / table / "**" / "*.parquet"),
                           hive_partitioning=True)


def scan_master_flat(table: str) -> pl.LazyFrame:
    # applicant_master はパーティション無しの1枚
    return pl.scan_parquet(str(MASTER / table / "data.parquet"))


def hr(title: str) -> None:
    print(f"\n{'=' * 70}\n## {title}\n{'=' * 70}")


# ---------------------------------------------------------------- タスク1
def task1() -> None:
    hr("タスク1: 全国出願総数（G5 の分母候補）")

    # パーティション一覧（数値でない=年欠損のパーティションが無いか）
    parts = sorted(p.name for p in (MASTER / "applications").iterdir() if p.is_dir())
    bad_parts = [p for p in parts if not p.split("=")[-1].isdigit()]
    print(f"パーティション数: {len(parts)}  非数値パーティション: {bad_parts or 'なし'}")

    if F_NATIONAL.exists():
        by_year = pl.read_parquet(F_NATIONAL)
        print(f"（キャッシュ {F_NATIONAL} を使用）")
    else:
        by_year = (
            scan("applications")
            .group_by(["application_year", "law_cd"])
            .agg(
                pl.len().alias("n"),
                pl.col("application_date").is_null().sum().alias("null_app_date"),
            )
            .collect(engine="streaming")
            .sort(["application_year", "law_cd"])
        )
        by_year.write_parquet(F_NATIONAL)
        print(f"集計を {F_NATIONAL} に保存")

    # 年の欠損・異常値
    null_year = by_year.filter(pl.col("application_year").is_null())["n"].sum()
    weird = by_year.filter(
        (pl.col("application_year") < 1900) | (pl.col("application_year") > 2026)
    )
    print(f"application_year が null の行: {null_year or 0:,}")
    print(f"1900未満/2026超の年: {weird.height} 区分 "
          f"{weird.select(['application_year', 'law_cd', 'n']).to_dicts() if weird.height else ''}")

    # 特許(law 1)/実用新案(law 2) の年次表
    pv = (by_year.pivot(values="n", index="application_year",
                        on="law_cd", aggregate_function="sum")
          .sort("application_year"))
    cols = pv.columns
    print("\n| 出願年 | 特許(law1) | 実用新案(law2) | その他law |")
    print("|---|---|---|---|")
    for r in pv.iter_rows(named=True):
        other = {k: v for k, v in r.items()
                 if k not in ("application_year", "1", "2") and v}
        print(f"| {r['application_year']} | {r.get('1') or 0:,} | "
              f"{r.get('2') or 0:,} | {other or ''} |")

    # 公表値との突合の目安（JPO統計: 2001≒43.9万 / 2010≒34.4万 / 2020≒28.8万）
    print("\n[突合の目安] JPO公表の特許出願: 2001年≒43.9万 / 2010年≒34.4万 / 2020年≒28.8万")
    for y, ref in [(2001, 439175), (2010, 344598), (2020, 288472)]:
        row = pv.filter(pl.col("application_year") == y)
        if row.height:
            n = row["1"][0] or 0
            print(f"  {y}: master={n:,}  公表目安={ref:,}  比率={n / ref:.3f}")

    # 出願番号の重複（primary key が守られているか）と
    # PCT国内移行分（出願番号シリアル>=500000）の比率を年ごとに実測
    print("\n出願番号の重複チェック＋PCT比率（年別に単独スキャン・law_cd=1）")
    print("| 年 | rows | uniq | 重複 | date欠損 | シリアル>=500000 (PCT国内移行) |")
    print("|---|---|---|---|---|---|")
    dup_total = 0
    for p in parts:
        y = p.split("=")[-1]
        if not y.isdigit():
            continue
        d = (pl.scan_parquet(str(MASTER / "applications" / p / "*.parquet"))
             .filter(pl.col("law_cd") == "1")
             .select(
                 pl.len().alias("rows"),
                 pl.col("application_number").n_unique().alias("uniq"),
                 pl.col("application_date").is_null().sum().alias("nulldate"),
                 (pl.col("application_number").str.slice(-6).cast(pl.Int64, strict=False)
                  >= 500000).sum().alias("pct"))
             .collect())
        r = d.row(0, named=True)
        dup = r["rows"] - r["uniq"]
        dup_total += dup
        if int(y) % 5 == 0 or dup or int(y) >= 2015:
            print(f"| {y} | {r['rows']:,} | {r['uniq']:,} | {dup:,} | {r['nulldate']:,} | "
                  f"{r['pct']:,} ({r['pct'] / max(r['rows'], 1):.1%}) |")
    print(f"重複合計: {dup_total:,}")


# ---------------------------------------------------------------- タスク2
NITTO_RE = "日東電工"

UNIV_RE = (r"大学|学校法人|高等専門学校|研究所|研究機構|研究開発法人|独立行政法人|"
           r"産業技術総合|科学技術振興|理化学|技術研究組合|財団法人|社団法人|大学校")
FOREIGN_NAME_RE = (r"[A-Za-zＡ-Ｚａ-ｚ]|インコーポレ|インコーポレイ|コーポレイシヨン|コーポレーション|"
                   r"コーポレイション|カンパニー|リミテッド|リミテツド|ゲーエムベーハー|ゲゼルシャフト|"
                   r"ゲゼルシヤフト|アクチェンゲゼルシャフト|アクチエンゲゼルシヤフト|アクチボラグ|"
                   r"アクチエボラ|ソシエテ|エルエルシー|ナームローゼ|ベスローテン|ベンノートシャップ|"
                   r"コムパニー|ホールディング・ベー|ペー・エル・シー")
CORP_RE = r"株式会社|有限会社|合同会社|合名会社|合資会社|相互会社|（株）|\(株\)"
PERSON_RE = (r"^[\p{Han}\p{Hiragana}\p{Katakana}ー]{1,6}[\s　]+"
             r"[\p{Han}\p{Hiragana}\p{Katakana}ー]{1,6}$")
PREF_RE = (r"^(東京都|北海道|京都府|大阪府|青森県|岩手県|宮城県|秋田県|山形県|福島県|茨城県|"
           r"栃木県|群馬県|埼玉県|千葉県|神奈川県|新潟県|富山県|石川県|福井県|山梨県|長野県|"
           r"岐阜県|静岡県|愛知県|三重県|滋賀県|兵庫県|奈良県|和歌山県|鳥取県|島根県|岡山県|"
           r"広島県|山口県|徳島県|香川県|愛媛県|高知県|福岡県|佐賀県|長崎県|熊本県|大分県|"
           r"宮崎県|鹿児島県|沖縄県)")


def classify_expr(name_col: str, addr_domestic_col: str | None) -> pl.Expr:
    """観測用の暫定分類。優先順: 大学研究 > 海外 > 個人 > 国内企業。"""
    name = pl.col(name_col)
    univ = name.str.contains(UNIV_RE)
    corp = name.str.contains(CORP_RE)
    person = name.str.contains(PERSON_RE)
    foreign_name = name.str.contains(FOREIGN_NAME_RE) & ~corp
    if addr_domestic_col:
        ad = pl.col(addr_domestic_col)
        foreign = (ad == False) | (ad.is_null() & foreign_name)  # noqa: E712
    else:
        foreign = foreign_name
    return (pl.when(name.is_null()).then(pl.lit("名称欠損"))
              .when(univ).then(pl.lit("大学・研究機関"))
              .when(foreign).then(pl.lit("海外"))
              .when(person & ~corp).then(pl.lit("個人らしい"))
              .otherwise(pl.lit("国内企業")))


def task2() -> None:
    hr("タスク2: 共同出願の相手方分類（G10）")

    # --- スキーマ確認 ---
    ap_schema = scan("applicants").collect_schema()
    am_schema = scan_master_flat("applicant_master").collect_schema()
    print("applicants 列:", list(ap_schema.names()))
    print("applicant_master 列:", list(am_schema.names()))
    has_nat = [c for c in ap_schema.names()
               if any(k in c.lower() for k in ("nation", "country", "addr", "kind", "type"))]
    print(f"applicants に国籍/住所/種別らしき列: {has_nat or '無い'}")

    # --- 日東電工の出願キー ---
    # 別エージェント作の _probe_nitto.parquet は「会社フレーム」形式（law_cd無し・
    # 1987年以降のみ）なので依存しない。自前で applicants から名前引きして
    # _probe_nitto_keys.parquet に持ち、両者を突き合わせて差を報告する。
    F_KEYS = OUT / "_probe_nitto_keys.parquet"
    if F_KEYS.exists():
        keys = pl.read_parquet(F_KEYS)
        print(f"（キャッシュ {F_KEYS} を使用: {keys.height:,} 件）")
    else:
        keys = (scan("applicants")
                .filter(pl.col("applicant_name").str.contains(NITTO_RE)
                        | pl.col("applicant_name_norm").str.contains(NITTO_RE))
                .select(["law_cd", "application_number", "application_year"])
                .unique()
                .collect(engine="streaming"))
        keys.write_parquet(F_KEYS)
        print(f"「日東電工」を含む出願（全law）: {keys.height:,} 件 -> {F_KEYS}")
    print("law別:", keys.group_by("law_cd").len().sort("law_cd").to_dicts())
    print("出願年:", keys["application_year"].min(), "-", keys["application_year"].max())

    if F_NITTO.exists():
        fr = pl.read_parquet(F_NITTO, columns=["application_number", "application_year"])
        mine1 = keys.filter(pl.col("law_cd") == "1")
        both = mine1.join(fr.unique("application_number"),
                          on="application_number", how="inner").height
        print(f"[突合] 会社フレーム {fr['application_number'].n_unique():,} 件 vs "
              f"自前キー(特許) {mine1.height:,} 件, 共通 {both:,}")
        only_fr = fr.join(mine1, on="application_number", how="anti")
        print(f"  フレームのみ: {only_fr.height:,} / 自前のみ: {mine1.height - both:,}"
              f"（自前は子会社名・実案も含むため広い）")

    # --- その出願の全出願人行 ---
    if F_NITTO_APPL.exists():
        rows = pl.read_parquet(F_NITTO_APPL)
        print(f"（キャッシュ {F_NITTO_APPL} を使用: {rows.height:,} 行）")
    else:
        rows = (scan("applicants")
                .join(keys.lazy().select(["law_cd", "application_number"]).unique(),
                      on=["law_cd", "application_number"], how="semi")
                .collect(engine="streaming"))
        rows.write_parquet(F_NITTO_APPL)
        print(f"出願人行: {rows.height:,} -> {F_NITTO_APPL}")

    pk_dup = rows.height - rows.unique(["law_cd", "application_number", "seq"]).height
    print(f"PK重複行: {pk_dup:,}")
    rows = rows.unique(["law_cd", "application_number", "seq"])

    # 名称・IDの欠損率（年代別）— 分類可能性の土台
    print("\n名称/ID の欠損率（5年区間・特許のみ）")
    print("| 区間 | 出願人行 | name null | applicant_id null |")
    print("|---|---|---|---|")
    cov = (rows.filter(pl.col("law_cd") == "1")
           .with_columns(((pl.col("application_year") // 5) * 5).alias("bkt"))
           .group_by("bkt")
           .agg(pl.len().alias("n"),
                pl.col("applicant_name").is_null().mean().alias("name_null"),
                pl.col("applicant_id").is_null().mean().alias("id_null"))
           .sort("bkt"))
    for r in cov.iter_rows(named=True):
        print(f"| {r['bkt']}-{r['bkt'] + 4} | {r['n']:,} | {r['name_null']:.1%} | {r['id_null']:.1%} |")

    # --- 単願/共同の判定 ---
    ident = pl.coalesce(pl.col("applicant_id"),
                        pl.col("applicant_name_norm"), pl.col("applicant_name"))
    rows = rows.with_columns(
        ident.alias("ident"),
        (pl.col("applicant_name").str.contains(NITTO_RE).fill_null(False)
         | pl.col("applicant_name_norm").str.contains(NITTO_RE).fill_null(False)
         ).alias("is_nitto"))
    napp = (rows.group_by(["law_cd", "application_number"])
            .agg(pl.col("ident").n_unique().alias("n_applicants"),
                 pl.col("application_year").first().alias("application_year")))
    print("\n出願あたり出願人数の分布（特許のみ）")
    dist = (napp.filter(pl.col("law_cd") == "1").group_by("n_applicants").len()
            .sort("n_applicants"))
    total_p = dist["len"].sum()
    for r in dist.head(8).iter_rows(named=True):
        print(f"  {r['n_applicants']}名: {r['len']:,} ({r['len'] / total_p:.1%})")

    # --- 相手方（共同出願かつ日東電工以外の行）---
    co = (rows.join(napp.filter(pl.col("n_applicants") >= 2)
                    .select(["law_cd", "application_number"]),
                    on=["law_cd", "application_number"], how="semi")
          .filter(~pl.col("is_nitto")))
    print(f"\n相手方の行数: {co.height:,} / 異なり ident: {co['ident'].n_unique():,}")

    # 名称がnullの相手はIDでマスタから名称・住所を引く
    am = (scan_master_flat("applicant_master")
          .select(["applicant_id", "applicant_name", "applicant_addr",
                   "applicant_name_en", "corporate_number"])
          .rename({"applicant_name": "m_name", "applicant_addr": "m_addr",
                   "applicant_name_en": "m_name_en",
                   "corporate_number": "m_corpnum"})
          .join(co.select(pl.col("applicant_id").drop_nulls().unique()).lazy(),
                on="applicant_id", how="semi")
          .collect(engine="streaming"))
    print(f"applicant_master にヒットした相手ID: {am.height:,} / "
          f"相手の異なりID {co['applicant_id'].drop_nulls().n_unique():,}")
    print(f"  うち住所あり: {am.filter(pl.col('m_addr').is_not_null()).height:,} "
          f"/ 法人番号あり: {am.filter(pl.col('m_corpnum').is_not_null()).height:,}")

    co = (co.join(am.select(["applicant_id", "m_name", "m_addr"]),
                  on="applicant_id", how="left")
          .with_columns(
              pl.coalesce(pl.col("applicant_name"), pl.col("m_name")).alias("disp_name"),
              pl.when(pl.col("m_addr").is_null()).then(None)
                .otherwise(pl.col("m_addr").str.contains(PREF_RE)).alias("addr_domestic")))

    # --- applicant_master 全体の住所国内率（住所が国内/海外判定に使えるか）---
    addr_stats = (scan_master_flat("applicant_master")
                  .select(
                      pl.len().alias("n"),
                      pl.col("applicant_addr").is_not_null().sum().alias("addr_nn"),
                      pl.col("applicant_addr").str.contains(PREF_RE).sum().alias("addr_jp"))
                  .collect())
    r = addr_stats.row(0, named=True)
    print(f"\napplicant_master 全体: {r['n']:,} 件, 住所あり {r['addr_nn']:,} "
          f"({r['addr_nn'] / r['n']:.1%}), うち都道府県で始まる {r['addr_jp']:,}")

    # --- 識別番号 先頭桁の実測 ---
    print("\n識別番号の先頭桁 × 名称の見た目（相手方の異なりID）")
    fd = (co.filter(pl.col("applicant_id").is_not_null())
          .unique("applicant_id")
          .with_columns(pl.col("applicant_id").str.slice(0, 1).alias("d1"),
                        classify_expr("disp_name", "addr_domestic").alias("cat")))
    ct = fd.pivot(values="applicant_id", index="d1", on="cat",
                  aggregate_function="len").sort("d1")
    print(ct)

    # 既知の例で先頭桁の説を検証
    print("\n既知の名称の識別番号（applicant_master から）")
    for pat in ["日東電工", "国立大学法人大阪大学", "国立大学法人京都大学",
                "学校法人早稲田大学", "スリーエム", "ビーエーエスエフ"]:
        hit = (scan_master_flat("applicant_master")
               .filter(pl.col("applicant_name").str.contains(pat))
               .select(["applicant_id", "applicant_name", "applicant_addr"])
               .head(3).collect())
        for h in hit.iter_rows():
            print(f"  {h[0]}  {h[1][:30]}  addr={str(h[2])[:25]}")

    # 個人らしい相手の実例と先頭桁
    persons = (fd.filter(pl.col("cat") == "個人らしい")
               .select(["applicant_id", "disp_name", "m_addr"]).head(10))
    print("\n個人らしい相手の例（ID/名称/住所）")
    for h in persons.iter_rows():
        print(f"  {h[0]}  {h[1]}  {str(h[2])[:25]}")

    # --- 相手方 上位100名（目視分類用）---
    top = (co.group_by("disp_name")
           .agg(pl.col("application_number").n_unique().alias("apps"),
                pl.col("applicant_id").drop_nulls().first().alias("aid"),
                pl.col("addr_domestic").drop_nulls().first().alias("dom"))
           .sort("apps", descending=True))
    print(f"\n相手方の異なり名称数: {top.height:,}")
    print("\n上位100（件数 / ID先頭桁 / 住所国内 / 暫定分類 / 名称）")
    top100 = top.head(100).with_columns(
        classify_expr("disp_name", "dom").alias("cat"))
    for h in top100.iter_rows(named=True):
        d1 = h["aid"][0] if h["aid"] else "-"
        print(f"  {h['apps']:>5,}  d1={d1}  dom={h['dom']}  [{h['cat']}]  {str(h['disp_name'])[:40]}")

    # --- 分類カバレッジ（相手方の出現行ベース）---
    co2 = co.with_columns(classify_expr("disp_name", "addr_domestic").alias("cat"))
    print("\n暫定分類の分布（相手方の出現行ベース・特許のみ）")
    cd = (co2.filter(pl.col("law_cd") == "1").group_by("cat").len()
          .sort("len", descending=True))
    t = cd["len"].sum()
    for h in cd.iter_rows(named=True):
        print(f"  {h['cat']}: {h['len']:,} ({h['len'] / t:.1%})")

    # --- G10 ドライラン: 5年区間 × カテゴリ（出願単位・優先順位で1ラベル）---
    pri = {"大学・研究機関": 3, "海外": 2, "国内企業": 1, "個人らしい": 0, "名称欠損": -1}
    app_cat = (co2.filter(pl.col("law_cd") == "1")
               .with_columns(pl.col("cat").replace_strict(pri).alias("p"))
               .group_by("application_number")
               .agg(pl.col("cat").sort_by("p", descending=True).first(),
                    pl.col("application_year").first()))
    sole = (napp.filter((pl.col("law_cd") == "1") & (pl.col("n_applicants") == 1))
            .select(["application_number", "application_year"])
            .with_columns(pl.lit("単願").alias("cat")))
    g10 = (pl.concat([app_cat.select(["application_number", "application_year", "cat"]),
                      sole.select(["application_number", "application_year", "cat"])])
           .with_columns(((pl.col("application_year") // 5) * 5).alias("bkt"))
           .group_by(["bkt", "cat"]).len().sort(["bkt", "cat"]))
    print("\nG10 ドライラン（特許・出願単位・5年区間）")
    piv = g10.pivot(values="len", index="bkt", on="cat").sort("bkt")
    print(piv)


def main() -> int:
    OUT.mkdir(exist_ok=True)
    task1()
    task2()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
