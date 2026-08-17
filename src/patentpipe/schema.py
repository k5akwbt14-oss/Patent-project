"""マスターデータの正規化スキーマ（P1）。

`docs/MASTER_PLAN.md` §4 のテーブル定義をコードにしたもの。**ここがマスターの正**で、
既存の横持ち正準スキーマ（`CANONICAL_FIELDS`）は**ここから生成する派生ビュー**に格下げになる。

## なぜ正規化するのか
1出願に対して出願人・引用・権利移転・経過イベントは**複数ぶら下がる**。
横持ち1枚では「誰から誰へ移転したか」「どの文献を引いたか」を保持できない。
一方で既存の17指標は横持ちを前提に書かれているので、
**マスター（正規化）→ 派生ビュー（横持ち）→ 指標** の三層にして、指標側は無改修で通す。

## 有効期間（`coverage`）は飾りではない
整理標準化は2019/9で終わり、標準データは2026/2まで、本文は2016-05〜2020-04の4年分しかない。
**指標がこれを読まないと、「データが無いだけの年」が「実績ゼロ」としてグラフに描かれる。**
テーブル定義に持たせて、集計時に必ず突き合わせること。

## 四法の追加余地（`docs/MASTER_PLAN.md` §7）
いまは特許（一部で実用新案）だけを入れるが、意匠・商標を後から足せる形にしておく。
そのために**法を跨ぐテーブルには `law_cd` を最初から持たせる**。
特許庁の四法コードをそのまま使う（1=特許 / 2=実用新案 / 3=意匠 / 4=商標）。
標準データのTSVは先頭列が `law_cd` または `yonpo_code` で、既にこの値が入っている（実測済み）。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import polars as pl

# 四法コード（特許庁の値をそのまま使う。標準データTSVの law_cd / yonpo_code と同じ）
LAW_PATENT = "1"
LAW_UTILITY = "2"
LAW_DESIGN = "3"
LAW_TRADEMARK = "4"

LAW_LABELS = {
    LAW_PATENT: "特許",
    LAW_UTILITY: "実用新案",
    LAW_DESIGN: "意匠",
    LAW_TRADEMARK: "商標",
}

# 初期スコープ。意匠・商標を足すときはここに追加する（テーブル定義は変えなくてよい）
INITIAL_LAWS = (LAW_PATENT, LAW_UTILITY)


@dataclass(frozen=True)
class Column:
    name: str
    dtype: pl.DataType
    doc: str


@dataclass(frozen=True)
class Coverage:
    """そのテーブルに実際にデータがある期間。

    `start` / `end` は "YYYY-MM"。`None` は「その端は制限なし」。
    指標側はこれを読んで、範囲外の年を「実績ゼロ」ではなく「データなし」として扱う。
    """

    source: str
    start: str | None
    end: str | None
    note: str = ""


@dataclass(frozen=True)
class Table:
    name: str
    grain: str
    doc: str
    columns: tuple[Column, ...]
    primary_key: tuple[str, ...]
    coverage: tuple[Coverage, ...]
    partition_by: tuple[str, ...] = ("application_year",)
    # 法を跨ぐテーブルか（True なら law_cd を持ち、四法追加時にそのまま使える）
    law_scoped: bool = True
    # 1出願に複数行ぶら下がるテーブルか。
    # ★True のとき統合は「主キーごとに新しい方を残す」だけでは足りない。
    #   整理標準化の各レコードは**その出願の完全なスナップショット**なので、
    #   新しいイメージで消えた行（例: 共同出願人が3→2に訂正された）が
    #   古いイメージ由来のまま残り続け、共同出願者数が永久に狂う。
    #   出願単位で「勝ったイメージの行セット」に**丸ごと置き換える**必要がある
    replace_by_application: bool = False
    extras: dict = field(default_factory=dict)

    def polars_schema(self) -> dict[str, pl.DataType]:
        return {c.name: c.dtype for c in self.columns}

    def empty_frame(self) -> pl.DataFrame:
        return pl.DataFrame(schema=self.polars_schema())

    def column(self, name: str) -> Column:
        for c in self.columns:
            if c.name == name:
                return c
        raise KeyError(f"{self.name} に列がない: {name}")

    def covers(self, year: int) -> bool:
        """その年にデータが存在しうるか（どれか1つの出所が覆っていればTrue）。"""
        for cv in self.coverage:
            start_ok = cv.start is None or year >= int(cv.start[:4])
            end_ok = cv.end is None or year <= int(cv.end[:4])
            if start_ok and end_ok:
                return True
        return False

    def coverage_gap(self, years: range) -> list[int]:
        """指定期間のうち、データが存在しない年（＝ゼロと描いてはいけない年）。"""
        return [y for y in years if not self.covers(y)]


# 出所の記号。実測で確認した場所を書く（推測で書かない）
S_SEIRI_APPM = "seiri:appm"
S_SEIRI_SEARCHM = "seiri:searchm"
S_SEIRI_REGISTRM = "seiri:registrm"
S_SEIRI_APPEALM = "seiri:appealm"
S_SEIRI_CDOCM = "seiri:cdocm"
S_SEIRI_IPCM = "seiri:ipcm"
S_STD_01 = "std:01"   # 特許・実用新案の案件
S_STD_03 = "std:03"   # 申請人登録情報
S_STD_05 = "std:05"   # 経過・管理・権利者・代理人・移転
S_STD_06 = "std:06"   # 送付済IPC（公報発行時のIPC。first_class_flg で筆頭が分かる）
S_STD_07 = "std:07"   # サーチマスタ
S_STD_08 = "std:08"   # 国内審査官引用
S_STD_17 = "std:17"   # 共有DB（審判）
S_FULLTEXT = "fulltext"
S_HOUJIN = "houjin"

# 整理標準化データの収録期間（実測: 2001-04〜2019-09）
SEIRI = ("2001-04", "2019-09")
# 標準データの基準日（2026-02-28 全件スナップショット）
STD_END = "2026-02"

_LAW = Column("law_cd", pl.Utf8, "四法コード 1=特許/2=実用新案/3=意匠/4=商標")
_APPNUM = Column("application_number", pl.Utf8, "出願番号（正規化済み。全テーブル共通のキー）")
_APPYEAR = Column("application_year", pl.Int32, "出願年（パーティションキー）")
_SRC = Column("source", pl.Utf8, "出所（seiri:appm / std:01 など）")
_PROFILE = Column("profile", pl.Utf8, "整理標準化の世代 sgml|xml。名称のカナ/漢字差の判別に使う")
_INGESTED = Column("ingested_at", pl.Utf8, "取込日時（ISO8601）。差分upsertの勝ち負け判定に使う")


APPLICATIONS = Table(
    name="applications",
    grain="1出願 = 1行",
    doc="案件の書誌。マスターの背骨で、他テーブルは全部これに出願番号でぶら下がる。",
    columns=(
        _APPNUM, _APPYEAR, _LAW,
        Column("application_date", pl.Date, "出願日"),
        Column("publication_number", pl.Utf8, "公開番号"),
        Column("publication_date", pl.Date, "公開日"),
        Column("registration_number", pl.Utf8, "登録番号（特許番号）"),
        Column("registration_date", pl.Date, "登録日（設定登録。公報発行日ではない）"),
        Column("invention_title", pl.Utf8,
               "発明の名称。★SGML期の古い案件はカタカナで入る。profile で判別すること"),
        Column("kind_of_application", pl.Utf8, "出願種別コード（0000/0002 など）"),
        Column("claim_count", pl.Int32, "出願時の請求項数"),
        Column("claim_count_registered", pl.Int32, "登録時の請求項数"),
        Column("parent_application_number", pl.Utf8, "分割の原出願番号"),
        Column("is_divisional", pl.Boolean, "分割出願か"),
        # ★★列の意味を取り違えていた（2026-08-17 訂正）。
        #   仕様書 C0350 / C0360 は別のコード体系:
        #     final_disposition     = 審査最終処分 (C0360 / 標準データ INDEX 01270)
        #        A01=登録 / A04=取下 / A05=放棄 / A09=未審査請求みなし取下 / A45=登録料未納却下
        #     examination_decision  = 査定種別 (C0350) 0=査定無し / 1=登録査定 / 2=拒絶査定
        #   仕様書は「査定種別は審査段階の識別であり**最終処分とは異なる**」と明記している。
        #   両者を混同すると登録率が壊れる（実測 26-34% と出たが、決着ベースの正解は 62-71%）
        Column("final_disposition", pl.Utf8,
               "審査最終処分コード（A01=登録 / A09=未審査請求みなし取下 など）。"
               "★登録率の分母は**決着した案件**に限ること。"
               "A09（審査請求せず）は各社の22-38%を占め、失敗として数えると率が潰れる"),
        Column("examination_decision", pl.Utf8,
               "査定種別（0=査定無し / 1=登録査定 / 2=拒絶査定）。"
               "★拒絶の判定はこちらを使う。最終処分の A02（拒絶）は実データにほぼ付与されない"),
        Column("final_disposition_date", pl.Date, "査定発送日"),
        Column("kind_of_examination", pl.Utf8, "審査種別"),
        Column("request_for_examination_number", pl.Utf8,
               "審査請求番号。出願→審査請求のラグは出願戦略の指標になる"),
        Column("examiner_code", pl.Utf8, "審査官コード（内部処理限定。公開しない）"),
        # ★明示的に列にしていない残りの項目を**全部**持つ。
        #   列挙方式だと書き忘れても静かに欠けるだけで気づけないため、
        #   「拾い残しゼロ」を構造で担保する。分析で常用するものは列へ昇格させる
        Column("attributes", pl.Struct([
            pl.Field("keys", pl.List(pl.Utf8)),
            pl.Field("values", pl.List(pl.Utf8)),
        ]), "明示マッピング以外の全項目（パス→値）"),
        Column("designated_states", pl.List(pl.Utf8),
               "PCT指定国。★`docs/DATA_WISHLIST.md` が「本当に無い」と書いていたが"
               "実際は収録されている（実測 SGML 0.44/件 / XML 0.95/件）"),
        _PROFILE, _SRC, _INGESTED,
    ),
    primary_key=("law_cd", "application_number"),
    coverage=(
        Coverage(S_SEIRI_APPM, *SEIRI, "週次イメージの積み上げ"),
        Coverage(S_STD_01, None, STD_END, "2026-02-28 全件スナップショット"),
    ),
)

APPLICANTS = Table(
    name="applicants",
    grain="1出願 × 1出願人",
    doc=(
        "出願人。★XML期は addressbook が lang=ja/en の2組来るので ja だけを取る"
        "（両方拾うと1.46倍に水増しされ、共同出願者数が壊れる）。"
    ),
    columns=(
        _APPNUM, _APPYEAR, _LAW,
        Column("seq", pl.Int32, "共同出願の順位（1始まり）"),
        Column("applicant_id", pl.Utf8,
               "出願人識別番号。★古い出願ほど欠ける（実測 SGML期50.5% / XML期73.8%）"),
        Column("applicant_name", pl.Utf8, "出願人名（原文）"),
        Column("applicant_name_norm", pl.Utf8, "正規化名（法人格・全半角を揃えたもの。名寄せ用）"),
        Column("is_representative", pl.Boolean, "代表出願人か"),
        _PROFILE, _SRC, _INGESTED,
    ),
    primary_key=("law_cd", "application_number", "seq"),
    coverage=(
        Coverage(S_SEIRI_APPM, *SEIRI),
        Coverage(S_STD_01, None, STD_END, "upd_pmab_gr_appl_case_biblog の abaa_appl_atty_id"),
    ),
    replace_by_application=True,
)

APPLICANT_MASTER = Table(
    name="applicant_master",
    grain="1申請人 = 1行",
    doc=(
        "申請人登録マスタ。**名寄せの根幹**で、四法共通の1本（実測1,544,185件）。"
        "うち52.1%は意匠・商標の出願人なので、特許だけの会社名リストではない。"
        "★このまま会社名サジェストにすると特許ゼロの会社が大量に候補に出る（→P6で要判断）。"
    ),
    columns=(
        Column("applicant_id", pl.Utf8, "識別番号（appl_cd）"),
        Column("applicant_name", pl.Utf8, "名称"),
        Column("applicant_kana", pl.Utf8, "カナ名称"),
        Column("applicant_addr", pl.Utf8, "住所"),
        Column("applicant_postcode", pl.Utf8, "郵便番号"),
        Column("applicant_name_en", pl.Utf8, "英語名称（wes_join_name）"),
        Column("integrated_applicant_id", pl.Utf8,
               "統合先の識別番号。合併・商号変更を特許庁が管理した結果（実測28,763件が保持）。"
               "★自前の文字列名寄せより、まずこれを信じる"),
        Column("corporate_number", pl.Utf8, "国税庁法人番号13桁（突合結果。未突合はnull）"),
        _SRC, _INGESTED,
    ),
    primary_key=("applicant_id",),
    partition_by=(),           # 全件で1枚。出願年に紐づかない
    law_scoped=False,          # 四法共通の台帳
    coverage=(Coverage(S_STD_03, None, STD_END, "四法共通。法別の区分を持たない"),),
)

AGENTS = Table(
    name="agents",
    grain="1出願 × 1代理人",
    doc="代理人（弁理士）。事務所の観点で見るときに使う。",
    columns=(
        _APPNUM, _APPYEAR, _LAW,
        Column("seq", pl.Int32, "順位"),
        Column("agent_id", pl.Utf8, "弁理士登録番号／識別番号"),
        Column("agent_name", pl.Utf8, "氏名・名称"),
        Column("agent_kind", pl.Utf8, "種別（代理人/復代理人など）"),
        _PROFILE, _SRC, _INGESTED,
    ),
    primary_key=("law_cd", "application_number", "seq"),
    coverage=(
        Coverage(S_SEIRI_APPM, *SEIRI),
        Coverage(S_STD_05, None, STD_END, "upd_atty_art_p"),
    ),
    replace_by_application=True,
)

CLASSIFICATIONS = Table(
    name="classifications",
    grain="1出願 × 1分類",
    doc=(
        "IPC / FI / Fターム。★IPCは6要素に分解して格納されているのでコード側で連結する。"
        "★収録箇所が公開時・公告時の2つあり同じコードが両方に載るため、(code, kind) で重複排除する。"
    ),
    columns=(
        _APPNUM, _APPYEAR, _LAW,
        Column("scheme", pl.Utf8, "分類体系 ipc|fi|fterm|facet"),
        Column("code", pl.Utf8, "分類コード（IPCは連結後。例 B23P1/08）"),
        Column("kind", pl.Utf8, "収録箇所 unexamined|examined|registered|search|dispatched"),
        Column("is_primary", pl.Boolean, "筆頭分類か（IPC-classification が '*'）"),
        Column("version", pl.Utf8, "版（IPC版数など）"),
        _PROFILE, _SRC, _INGESTED,
    ),
    primary_key=("law_cd", "application_number", "scheme", "code", "kind"),
    coverage=(
        Coverage(S_SEIRI_APPM, *SEIRI, "公開時IPC・公告時IPC"),
        Coverage(S_SEIRI_SEARCHM, *SEIRI, "Fターム・サーチIPC"),
        Coverage(S_SEIRI_IPCM, "2006-01", "2019-09", "IPC第8版への再分類。★BIN7本はISOルート直下"),
        Coverage(S_STD_07, None, STD_END, "upd_search_mstr_search_ipc / _f_term（検索IPC・Fターム全量）"),
        Coverage(S_STD_06, None, STD_END, "upd_dsptch_fin_ipc（送付済IPC。筆頭フラグ付き）"),
    ),
    replace_by_application=True,
)

PROGRESS_EVENTS = Table(
    name="progress_events",
    grain="1出願 × 1イベント",
    doc="経過情報（中間書類の受付・発送）。審査の進み方や係属期間を出すのに使う。",
    columns=(
        _APPNUM, _APPYEAR, _LAW,
        Column("event_date", pl.Date, "日付"),
        Column("event_code", pl.Utf8, "中間コード"),
        Column("direction", pl.Utf8, "受付 accept / 発送 dispatch / 国内 domestic"),
        Column("document_number", pl.Utf8, "書類番号"),
        # ★イベントに付随する残りの属性を**まとめて**持つ。
        #   1つずつ列にすると、仕様変更や世代差のたびに取りこぼす。
        #   コンテナ配下の子要素を全部拾って (要素名 → 値) で入れる。
        #   分析で常用するものは上の専用列に昇格させる方針
        Column("attributes", pl.Struct([
            pl.Field("keys", pl.List(pl.Utf8)),
            pl.Field("values", pl.List(pl.Utf8)),
        ]), "その他の属性（手数料額・方式チェックフラグ・起案日・対応番号など）"),
        _SRC, _INGESTED,
    ),
    primary_key=("law_cd", "application_number", "event_date", "event_code", "direction"),
    coverage=(
        Coverage(S_SEIRI_APPM, *SEIRI),
        Coverage(S_STD_05, None, STD_END, "upd_prog_info_div_p"),
    ),
)

RIGHT_PERSONS = Table(
    name="right_persons",
    grain="1登録 × 1権利者",
    doc="権利者。出願人と違い、移転後の**現在の持ち主**を表す。",
    columns=(
        _APPNUM, _APPYEAR, _LAW,
        Column("registration_number", pl.Utf8, "登録番号"),
        Column("seq", pl.Int32, "順位"),
        Column("right_person_id", pl.Utf8, "権利者識別番号"),
        Column("right_person_name", pl.Utf8, "権利者名"),
        Column("share", pl.Utf8, "持分"),
        _SRC, _INGESTED,
    ),
    # ★出願番号を主キーに含める。含めないと登録番号が null の行どうしが
    #   （polars の unique は null==null）**別々の出願をまたいで潰し合う**。
    #   登録前の案件や、登録番号の取得に失敗した行で実際に起きる
    primary_key=("law_cd", "application_number", "registration_number", "seq"),
    coverage=(
        Coverage(S_SEIRI_REGISTRM, *SEIRI),
        Coverage(S_STD_05, None, STD_END, "upd_right_person_art_p"),
    ),
    replace_by_application=True,
)

TRANSFERS = Table(
    name="transfers",
    grain="1移転 = 1行",
    doc="権利移転。M&A・事業譲渡の追跡に使う（本プロジェクトの中心指標のひとつ）。",
    columns=(
        _APPNUM, _APPYEAR, _LAW,
        Column("registration_number", pl.Utf8, "登録番号"),
        Column("transfer_date", pl.Date, "移転日（受付日）"),
        Column("transfer_kind", pl.Utf8, "移転種別（一般承継/特定承継など）"),
        Column("from_person_id", pl.Utf8, "前権利者の識別番号"),
        Column("from_person_name", pl.Utf8, "前権利者名"),
        Column("to_person_id", pl.Utf8, "後権利者の識別番号"),
        Column("to_person_name", pl.Utf8, "後権利者名"),
        _SRC, _INGESTED,
    ),
    primary_key=("law_cd", "registration_number", "transfer_date", "to_person_id"),
    coverage=(
        Coverage(S_SEIRI_REGISTRM, *SEIRI),
        Coverage(S_STD_05, None, STD_END, "upd_trnsfr_rcpt_info_p"),
    ),
)

CITATIONS = Table(
    name="citations",
    grain="1引用ペア = 1行",
    doc=(
        "審査官引用。他社ブロックマトリクス・強特許判定（被引用数）の素材。"
        "★標準データの出所は `08`。ファイル名が intnl_ だが中身は国内（実測で確認）。"
        "`11` は意匠なので使わない。"
    ),
    columns=(
        _APPNUM, _APPYEAR, _LAW,
        Column("cited_doc_number", pl.Utf8, "引用された文献番号（例 JPA 403253776）"),
        Column("citation_type", pl.Utf8, "引用種別（審査官/出願人）"),
        Column("cited_kind", pl.Utf8, "被引用文献の種類 patent|non_patent"),
        Column("drafted_date", pl.Date, "起案日"),
        _SRC, _INGESTED,
    ),
    primary_key=("law_cd", "application_number", "cited_doc_number", "citation_type"),
    coverage=(
        Coverage(S_SEIRI_CDOCM, *SEIRI),
        Coverage(S_STD_08, None, STD_END, "upd_intnl_citation_doc_mstr_data"),
    ),
    replace_by_application=True,
)

APPEALS = Table(
    name="appeals",
    grain="1審判 = 1行",
    doc=(
        "審判。★整理標準化の `appealm` は**SGML形式にしかなく2019-09で切れる**。"
        "2019年以降は標準データの `17`（共有DB(審判)）で埋める。"
    ),
    columns=(
        _APPNUM, _APPYEAR, _LAW,
        Column("appeal_number", pl.Utf8, "審判番号"),
        Column("appeal_type", pl.Utf8, "審判種別（拒絶査定不服/無効/訂正など）"),
        Column("request_date", pl.Date, "請求日"),
        Column("kind_of_instance", pl.Utf8, "審級"),
        Column("result", pl.Utf8, "結果（審決の結論コード）"),
        Column("result_date", pl.Date, "審決日"),
        Column("attributes", pl.Struct([
            pl.Field("keys", pl.List(pl.Utf8)),
            pl.Field("values", pl.List(pl.Utf8)),
        ]), "明示マッピング以外の全項目（パス→値）"),
        _SRC, _INGESTED,
    ),
    primary_key=("appeal_number",),
    coverage=(
        Coverage(S_SEIRI_APPEALM, *SEIRI, "SGMLのみ。XML版イメージには一度も入っていない"),
        Coverage(S_STD_17, None, STD_END, "共有データベース（審判）"),
    ),
)

APPEAL_PARTIES = Table(
    name="appeal_parties",
    grain="1審判 × 1当事者",
    doc=(
        "審判の当事者。★**企業間の攻守関係が見える唯一の場所**。"
        "無効審判の請求人は「その特許を潰しに来た会社」で、"
        "共同出願や引用では見えない敵対関係が直接わかる。"
        "役割は claimant(請求人) / defendant(被請求人) / opponent(異議申立人) / "
        "licensee(通常実施権者) / attorney(代理人)。"
    ),
    columns=(
        _APPNUM, _APPYEAR, _LAW,
        Column("appeal_number", pl.Utf8, "審判番号"),
        Column("role", pl.Utf8, "claimant|defendant|opponent|licensee|attorney"),
        Column("seq", pl.Int32, "同一役割内の連番"),
        Column("party_id", pl.Utf8, "識別番号（申請人登録マスタで名寄せできる）"),
        Column("party_name", pl.Utf8, "氏名・名称"),
        Column("party_addr", pl.Utf8, "住所"),
        _SRC, _INGESTED,
    ),
    primary_key=("law_cd", "appeal_number", "role", "seq"),
    coverage=(
        Coverage(S_SEIRI_APPEALM, *SEIRI, "SGMLのみ"),
        Coverage(S_STD_17, None, STD_END, "共有データベース（審判）"),
    ),
    replace_by_application=True,
)

PUBLICATION_CLASSIFICATIONS = Table(
    name="publication_classifications",
    grain="1公報 × 1分類",
    doc=(
        "公報番号でキーされた分類（IPC第8版への遡及再分類）。"
        "★出願番号を持たないので `classifications` には入れられない。"
        "無理に出願へ解決しようとすると失敗する: 実測では1924〜1926年の公報が並び、"
        "その時代の出願レコードはマスターに存在しない（整理標準化は2001年以降の"
        "イメージが古い出願を含む形なので、戦前の公報までは覆わない）。"
        "**公報キーのまま保持し、分析時に出願と突き合わせる**のが正しい扱い。"
    ),
    columns=(
        Column("publication_number", pl.Utf8, "公報番号"),
        Column("publication_kind", pl.Utf8, "公報種別（B=公告 / C=特許公報 など）"),
        Column("scheme", pl.Utf8, "分類体系（ipc）"),
        Column("code", pl.Utf8, "分類コード"),
        Column("kind", pl.Utf8, "収録箇所（reclassified）"),
        Column("is_primary", pl.Boolean, "筆頭分類か（AFI=筆頭 / ALI=付加）"),
        _SRC, _INGESTED,
    ),
    primary_key=("publication_number", "scheme", "code"),
    partition_by=(),          # 出願年に紐づかない
    law_scoped=False,
    coverage=(
        Coverage(S_SEIRI_IPCM, "2005-12", "2007-03",
                 "遡及一括BIN 6本（データがISOルート直下）"),
    ),
)

INVENTORS = Table(
    name="inventors",
    grain="1出願 × 1発明者",
    doc=(
        "発明者。個人依存度（キーパーソンリスク）の指標に使う。"
        "★公開Webでは実名を出さず、集約値（人数・集中度）だけを出すこと。"
    ),
    columns=(
        _APPNUM, _APPYEAR, _LAW,
        Column("seq", pl.Int32, "順位"),
        Column("inventor_name", pl.Utf8, "氏名（内部処理限定）"),
        Column("inventor_addr", pl.Utf8, "住所（内部処理限定）"),
        _PROFILE, _SRC, _INGESTED,
    ),
    primary_key=("law_cd", "application_number", "seq"),
    coverage=(
        Coverage(S_SEIRI_APPM, *SEIRI),
        Coverage(S_STD_01, None, STD_END, "abii_inventor_name"),
    ),
    replace_by_application=True,
)

PRIORITIES = Table(
    name="priorities",
    grain="1出願 × 1優先権",
    doc="優先権主張。海外展開の起点や、国内優先の使い方を見るのに使う。",
    columns=(
        _APPNUM, _APPYEAR, _LAW,
        Column("seq", pl.Int32, "同一出願内の連番（1始まり）"),
        Column("priority_kind", pl.Utf8, "paris|internal|international"),
        Column("priority_country", pl.Utf8, "優先国コード"),
        Column("priority_number", pl.Utf8, "優先権主張番号"),
        Column("priority_date", pl.Date, "優先日"),
        _PROFILE, _SRC, _INGESTED,
    ),
    # ★`seq` を主キーに入れる。優先権主張番号は欠けることがあり
    #   （標準データの `pp` 行で実測 約0.9%）、polars の unique は null==null なので、
    #   番号なしの優先権を2つ持つ出願が**1件に潰れる**。
    primary_key=("law_cd", "application_number", "priority_kind",
                 "priority_number", "seq"),
    coverage=(
        Coverage(S_SEIRI_APPM, *SEIRI),
        Coverage(S_STD_01, None, STD_END, "abpp_pri_*"),
    ),
    replace_by_application=True,
)

FULLTEXT = Table(
    name="fulltext",
    grain="1公報 = 1行",
    doc=(
        "本文（請求項・明細書）。★**2016-05〜2020-04の4年分しかない。**"
        "しかもその中に6〜7週の空白が2箇所ある（2018年春・2018年末〜2019年始）。"
        "本文由来の指標はこの期間しか出せない。"
    ),
    columns=(
        Column("publication_number", pl.Utf8, "公報番号"),
        _APPNUM, _APPYEAR, _LAW,
        Column("claims", pl.Utf8, "請求項"),
        Column("description", pl.Utf8, "明細書本文"),
        Column("published_at", pl.Date, "公報発行日"),
        _SRC, _INGESTED,
    ),
    primary_key=("publication_number",),
    coverage=(
        Coverage(S_FULLTEXT, "2016-05", "2020-04",
                 "週次189本。発行曜日が途中で変わり、実際に発行の無い週が約19週ある"),
    ),
)

HOUJIN = Table(
    name="houjin",
    grain="1法人 = 1行",
    doc="国税庁 法人番号。名寄せの裏取りに使う（13桁で厳密同定）。",
    columns=(
        Column("corporate_number", pl.Utf8, "法人番号13桁"),
        Column("name", pl.Utf8, "商号または名称"),
        Column("name_norm", pl.Utf8, "正規化名"),
        Column("address", pl.Utf8, "所在地"),
        Column("close_date", pl.Date, "登記記録の閉鎖等年月日"),
        _SRC, _INGESTED,
    ),
    primary_key=("corporate_number",),
    partition_by=(),
    law_scoped=False,
    coverage=(Coverage(S_HOUJIN, None, None, "現在時点のスナップショット"),),
)


TABLES: tuple[Table, ...] = (
    APPLICATIONS, APPLICANTS, APPLICANT_MASTER, AGENTS, CLASSIFICATIONS,
    PROGRESS_EVENTS, RIGHT_PERSONS, TRANSFERS, CITATIONS, APPEALS,
    INVENTORS, PRIORITIES, FULLTEXT, HOUJIN, APPEAL_PARTIES,
    PUBLICATION_CLASSIFICATIONS,
)

BY_NAME: dict[str, Table] = {t.name: t for t in TABLES}


def get(name: str) -> Table:
    try:
        return BY_NAME[name]
    except KeyError:
        raise KeyError(f"未定義のテーブル: {name}（定義済み: {', '.join(BY_NAME)}）") from None


def master_dir(ssd_work: Path) -> Path:
    """マスターの本体（正規化Parquet）の置き場。"""
    return Path(ssd_work) / "master"


def table_dir(ssd_work: Path, name: str) -> Path:
    return master_dir(ssd_work) / get(name).name


def describe() -> str:
    """人が読める一覧。`patentpipe schema` で出す想定。"""
    lines = ["# マスタースキーマ", ""]
    for t in TABLES:
        part = "/".join(t.partition_by) or "（分割なし）"
        lines.append(f"## {t.name} — {t.grain}")
        lines.append(f"{t.doc}")
        lines.append("")
        lines.append(f"- 主キー: {', '.join(t.primary_key)}")
        lines.append(f"- パーティション: {part}")
        lines.append(f"- 四法対応: {'あり（law_cd を持つ）' if t.law_scoped else '法に依らない'}")
        lines.append("- データのある期間:")
        for cv in t.coverage:
            rng = f"{cv.start or '(制限なし)'} 〜 {cv.end or '(制限なし)'}"
            note = f" … {cv.note}" if cv.note else ""
            lines.append(f"    - {cv.source}: {rng}{note}")
        lines.append("- 列:")
        for c in t.columns:
            lines.append(f"    - `{c.name}` ({c.dtype}) {c.doc}")
        lines.append("")
    return "\n".join(lines)
