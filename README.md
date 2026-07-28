# Patent-project

特許庁(JPO)バルクデータから**企業別の特許分析**を行うローカル処理パイプライン。
特許のメタデータから企業の技術動向を分析する（本番はアフィリエイト等のWebメディア化を想定）。

## 絶対制約（要件定義）
- 本番処理で **LLM API を使わない**（テンプレート＋実データのみ）
- **特許本文(全文)は保持しない**。軽量メタデータのみ抽出・保存
- **メモリ8GB以内**で回る設計（Polars lazy/streaming＋チャンク処理＋Parquetパーティション）
- ツール: **Polars + DuckDB**（+ lxml/pyyaml/matplotlib）
- 対象期間は設定可変。既定は 2011年〜（過去15年）

## セットアップ
```bash
pip install -r requirements.txt
pip install -e .            # patentpipe を import 可能にする（開発用）
```

## クイックスタート（合成サンプルで通しE2E）
```bash
python -m patentpipe.cli all      # sample → extract → tag → analyze → viz を通しで実行
```
出力:
- `output/*.csv`（UTF-8 BOM付き。Excel文字化け防止）
- `output/figures/*.png`（確認用グラフ）

個別実行:
```bash
python -m patentpipe.cli sample [--with-diff]        # 合成HDDデータ生成（差分サンプルも）
python -m patentpipe.cli extract [--mode full|diff]  # 生データ→正準Parquet（差分upsert対応）
python -m patentpipe.cli tag                         # 企業タグ付与
python -m patentpipe.cli analyze [--metrics ...] [--field <id>]  # 分析CSV（分野で絞れる）
python -m patentpipe.cli viz [--field <id>]          # 確認用グラフPNG
python -m patentpipe.cli audit [--field <id>]        # 出力の来歴表示＋CSV改変チェック（詳細 docs/AUDIT.md）
python -m patentpipe.cli list-fields                 # 定義済み分野(技術セグメント)一覧
python -m patentpipe.cli fetch-text                  # ウォッチリスト本文取得（スタブ）
python -m patentpipe.cli list                        # 登録済み指標一覧
```

### 分野(技術セグメント)フィルタ
大企業は事業が多岐にわたるため、`--field <field_id>` で技術分野に絞った各グラフ/CSVを出せる。
```bash
python -m patentpipe.cli list-fields                        # 分野一覧
python -m patentpipe.cli analyze --field secondary_battery   # 二次電池に絞って全指標
python -m patentpipe.cli viz --field secondary_battery       # その分野のグラフ
```
- 分野定義は `config/fields.yaml`（IPC/FIグルーピング。名前・粒度・コードは調整可）。
- 判定方法は `settings.yaml` の `field_match`: `primary`(筆頭分類一致・既定) / `any`(全IPC/FIのいずれか)。
- 全分野版は従来どおり `output/` 直下、分野版は `output/fields/<field_id>/` に隔離（後方互換）。

## データフロー（一括複数社方式＋差分更新）
```
extract → 正準Parquet（company非依存・application_yearでパーティション・差分upsert・本体キャッシュ）
tag     → タグ付きParquet（applicant_names→company_id。共同出願は各社フルカウント／子会社は親へ統合）
analyze → 指標CSV（対象全社を1パス集計・横比較可能・縦持ち）
viz     → グラフPNG（将来は本番Web=Chart.js/Cloudflareへ）
```
- **会社を追加**したら `companies.yaml` を直して `tag`→`analyze` のみ（重い extract は再実行不要）。
- **差分が届いた**ら生データを新しい更新日フォルダに置いて `extract --mode diff`。
  出願番号キーの **upsert**（無ければ追加/有れば上書き）。取込台帳 `ingested_manifest.json`
  で二重取込を防止。

## 分析アウトプット（プラグイン方式＝指標/グラフを後から足せる）
- `applications_timeseries` … 企業別 出願年/公開年の件数推移（＋単独/共同の内訳・比率）
- `ipc_composition` … 企業×年のIPC/FI構成比。`basis`(出願年/公開年)×`ipc_basis`(筆頭/全分類)
  ×`scheme`(IPCセクション/IPCサブクラス/FIサブクラス)を縦持ち
- `lead_time` … 出願→公開リードタイム(月数)の中央値/平均/分布（短い＝本気度が高い、の解釈）
- `inventor_concentration` … 個人依存度（キーパーソンリスク）。上位1/5発明者シェア・
  1位/2〜3位/4〜5位/その他の内訳・CR3・HHI。別表 `inventor_distribution`（パレート用・匿名ランク）。
  発明者名は内部処理限定、出力は集約値/匿名ランクのみ（公開Webでは実名を出さない方針）
- `portfolio` … 会社別 技術ポートフォリオ（技術強みマップ）。技術軸=分野(fields.yaml)/IPCサブクラス。
  count・社内構成比・CAGR・**RTA(相対技術優位)** を算出。RTA>1＝平均より突出＝その技術が強み。
  RTA = (自社のその技術特化度) ÷ (全対象社での当該技術の普及度)。※対象1社のみだと RTA は null。
- `watchlist` … 気になる特許の公開番号リスト（本文オンデマンド取得の入口）

グラフ(PNG)には上記に加え、技術強みマップ(RTAヒートマップ)・伸び率×規模バブル・
発明者依存度100%積み上げ棒・CR3ランキング・発明者パレート図（集中度最大社を自動選択）を出力。

将来必要データは `docs/METRICS_ROADMAP.md` / `docs/DATA_WISHLIST.md` に記録。

## テスト
```bash
pytest        # generate→extract(full)→tag→analyze→viz→差分upsert を通しで検証
```

## 設定ファイル（`config/`）
- `settings.yaml` … パス/期間/権利種別/出力形式/docstore
- `companies.yaml` … 対象企業・エイリアス・子会社（親へ統合）
- `field_map.yaml` … **実データ到着時に直す唯一の対応表**（生の列名/タグ→正準フィールド）

## ドキュメント
- `docs/DATA_FORMAT.md` … 実データ到着時の手順、field_mapの直し方、8GB対応、本文取得層
- `docs/EXTENDING.md` … 指標の足し方／グラフの足し方／新データ源の足し方／スキーマ拡張

## 開発メモ
- ローカル前提。本番インフラ(Cloudflare D1/Workers/Pages)への同期は次フェーズ。
- `CLAUDE.md` にプロジェクト全体のコンセプトと制約。
