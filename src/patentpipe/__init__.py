"""patentpipe: 特許庁バルクデータ → 企業別 軽量メタデータ抽出・分析パイプライン。

本番処理は LLM API 不使用。特許本文は保持せず軽量メタデータのみ。
Polars(lazy/streaming) + DuckDB でメモリ8GB以内を目標に設計。
"""

__version__ = "0.1.0"

# 正準スキーマ（抽出後の軽量メタデータ列）。全モジュールで参照する共通定義。
CANONICAL_FIELDS = [
    "application_number",
    "application_date",
    "application_year",
    "publication_number",
    "publication_date",
    "publication_year",
    "registration_number",
    "registration_date",
    "applicant_names",         # list[str] 現・出願人/権利者
    "ipc_codes",               # list[str]
    "fi_codes",                # list[str]
    # Fターム（例 5H050AA12 = テーマ5桁+観点2字+数字2桁）。観点が「課題」「解決手段」等の
    # 分析軸に対応するため、課題×解決手段マップの素材になる。実データはサーチマスタ由来。
    "fterm_codes",             # list[str]
    "invention_title",
    "doc_country",
    "doc_type",                # patent | utility_model 等（field_mapで明示できれば優先。既定null）
    "source",                  # standard_data | seiri_hyojunka
    # --- 権利移転追跡の布石（今回は枠のみ。差分upsertで既存と出願人が変わった時に埋まる）---
    "prior_applicant_names",   # list[str] 以前の出願人/権利者の履歴
    "rights_transfer",         # bool 権利者変更が観測されたか
    # --- 発明者（個人依存度＝キーパーソンリスク分析用。書誌データにあり）---
    "inventor_names",          # list[str] 発明者名（内部処理限定。公開Webでは実名を出さない）
    "inventor_count",          # int 発明者人数（inventor_names から派生）
    # --- 将来指標を受け入れる任意スロット（今回は未充足=NULL許容。field_mapで後から充填）---
    "priority_date",           # 優先日
    "priority_numbers",        # list[str] 優先権主張番号
    "claim_count",             # int 請求項数
    "parent_application_number",  # 分割の原出願番号
    "is_divisional",           # bool 分割出願か
    "designated_states",       # list[str] PCT指定国（海外展開分析用）
    "citations_examiner",      # list[str] 審査官引用/被引用（他社ブロック分析用）
    "family_size",             # int パテントファミリー数
]

# list として扱う正準フィールド
LIST_FIELDS = [
    "applicant_names",
    "ipc_codes",
    "fi_codes",
    "fterm_codes",
    "prior_applicant_names",
    "inventor_names",
    "priority_numbers",
    "designated_states",
    "citations_examiner",
]

# 将来指標用の任意スカラースロット（dtype固定でパーティション間の概念一貫性を保つ）
_OPTIONAL_STR = ["priority_date", "parent_application_number"]
_OPTIONAL_INT = ["claim_count", "family_size"]
_OPTIONAL_BOOL = ["is_divisional"]
