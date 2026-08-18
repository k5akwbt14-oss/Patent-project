# 実データ到着時の手順（field_map の直し方）

実データ(HDD)が届いたら、**基本的に `config/` の設定だけ**を直せばパイプライン本体
(`src/patentpipe/`)は無改修で動くように設計してある。触る場所は次の3ファイル。

## 1. `config/settings.yaml` — パスと期間
```yaml
paths:
  hdd_raw: "E:/jpo_bulk"        # ← 受領HDDの実パスに変更
  ssd_work: "D:/patent_work"    # ← 作業用SSD
  output: "output"
period:
  start_year: 2011              # 対象期間（出願年）
  end_year: 2025
doc_types: [patent]             # 特許のみ。実用新案も足すなら [patent, utility_model]
docstore:
  type: "null"                  # 本文取得層。既定は未接続（本番索引に本文を混ぜない）
```

## 2. `config/field_map.yaml` — 生の列名/タグ → 正準フィールド（最重要）
実ファイルの仕様が判明したら、ここの **右辺（正準名）は固定のまま、左辺（生データ側の
列名・XPath）を実際の名前に書き換える**だけ。

### 特許情報標準データ（TSV系）
- `standard_data.read.separator / encoding` を実ファイルに合わせる（TSVなら`"\t"`）。
- `tables.*.file_glob` を実際のファイル名パターンに。
- `tables.*.columns` の各行 `生の列名: 正準フィールド` を実列名へ。
- 1出願=複数行のテーブル（出願人・分類など）は `multi: true` を付けると
  出願番号ごとに list へ畳み込む。
- 主分類（筆頭IPC）列が別にある場合、それを IPC リストの先頭に来るよう並べる
  （tag ステージが「リスト先頭＝筆頭分類」として `ipc_primary` を作る）。

### 整理標準化データ（SGML/XML）
- `seiri_hyojunka.record_tag` を1レコードを表す要素名に。
- `fields` / `list_fields` の XPath を実タグ構造に合わせる。
- 名前空間があれば `namespaces` に接頭辞を定義し、XPath に接頭辞を付ける。

### 権利種別・主分類（推奨マッピング）
- **権利種別列**: 実データに権利種別列があれば `columns` で `doc_type` にマップ推奨
  （値は `patent` / `utility_model` 等に正規化）。明示すると extract の権利種別フィルタが
  番号形状ヒューリスティックより**優先**して使う。未指定時のみヒューリスティックにフォールバック。
- **主分類/筆頭IPCフラグ**: 分類テーブルに主分類フラグ列があれば
  `classification.primary_flag: <生の列名>` を指定推奨。指定するとその行を各出願内で先頭へ
  並べ替え、`ipc_primary`/`fi_primary`（筆頭分類）に採用する。未指定時は「記載順の先頭」を筆頭とみなす。

### 日付フォーマット
- `date_formats` に実データの形式を追加（和暦や `YYYYMMDD` 等）。正準は `YYYY-MM-DD`。

## 3. `config/companies.yaml` — 対象企業
- `groups > companies` に会社を追加。`aliases` に表記ゆれ・旧社名・英字名を列挙。
- 子会社は `subsidiaries` に記載すると**親 company_id に自動統合**される（名寄せ）。
- 完全な子会社網羅・厳密な同定は、将来の**国税庁法人番号(13桁)突合**で担保する
  （`normalize.lookup_corporate_number()` が今はスタブ。ここを実装して
  `corporate_number` を各社に付与すれば、エイリアス依存を減らせる）。

## 差し替え後の実行
```bash
python -m patentpipe.cli extract --mode full   # 初回フル構築（重いHDDスキャンは1回だけ）
python -m patentpipe.cli tag                    # 企業タグ付与
python -m patentpipe.cli analyze                # 分析CSV
python -m patentpipe.cli viz                    # 確認用グラフPNG
```
差分が届いたら（週次バルク/日次API相当）:
```bash
# 差分生データを hdd_raw 配下に新しい更新日フォルダとして置く → 
python -m patentpipe.cli extract --mode diff    # 差分だけを upsert マージ
python -m patentpipe.cli tag
python -m patentpipe.cli analyze
```

---

# メモリ8GB制約への対応（どこを streaming/chunk にしたか）

- **extract**: パーサは**チャンク単位**（標準データ=更新日フォルダ単位 / 整理標準化=
  XMLファイル単位）で読み、都度 Parquet へ書き出す。全件を同時にメモリ展開しない。
  整理標準化XMLは `lxml.iterparse` でレコード境界ごとに処理し、処理済み要素を
  `elem.clear()` で解放する（大きなXMLでもDOM全展開しない）。
- **正準Parquet**は `application_year` で**Hiveパーティション分割**して保存。
  差分は該当パーティションのみ書き換え、全体を毎回書き直さない。
- **本文は保持しない**。軽量メタデータのみ（正準スキーマ）を抽出。本文は別層(docstore)へ隔離。
- **tag/analyze**: 正準/タグ付きParquetを `scan_parquet` + `collect(engine=...)` で読む。
  `settings.processing.streaming: true` のとき streaming エンジン（アウトオブコア寄り）で実行。
- **DuckDB**: 件数の時系列集計(`applications_timeseries`)は DuckDB が タグ付きParquet を
  直接 `read_parquet(...)` で SQL 集計する（全件をメモリ展開しないアウトオブコア経路）。
  他の重い集計もこの経路に寄せれば 8GB 制約下でスケールできる。
- 実データが本当に巨大で tag/analyze もメモリに乗らない場合は、`settings.period` で
  年を区切って複数回に分けるのも可（Parquet群はそのまま DuckDB でクエリ可能）。

---

# 明細書本文は「別HDD/APIを後付け」する（本番索引には混ぜない）

本番DB(Cloudflare D1)は軽量メタデータのみを持ち、明細書本文は保持しない。本文が必要な
時は、**アプリは1つのまま** `config/settings.yaml` の `docstore` でバックエンドを差すだけで
取得できる継ぎ目を用意してある。メタデータは結合キー `application_number` /
`publication_number` を一級で保持しており、これが本文を引く索引になる。

- `docstore.type: null`（既定）… 未接続。本文は取得されない。
- 将来 `type: hdd`（別HDDの全文ファイル）や `type: api`（JPO/商用API）を
  `src/patentpipe/docstore/base.py` に実装すれば、`fetch-text` コマンドが
  `output/watchlist.csv`（気になる特許の公開番号リスト）を DocumentStore に渡して
  本文を取得し、`docstore.cache_dir`（SSD）にキャッシュする流れになる。
- 本文はローカルのオンデマンド層に隔離し、本番索引（D1）へは同期しない。
