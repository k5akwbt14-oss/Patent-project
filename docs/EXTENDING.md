# 拡張ポイント一覧（使うデータ・出す指標/グラフは後々変わる前提）

このパイプラインは「拡張性最優先」で作ってある。**既存を書き換えず、足すだけ**で
指標・グラフ・データ源を増やせる。4つの拡張ポイントを手順で示す。

## 1. 指標(metric)を足す — `analyze/` に1ファイル追加
1. `src/patentpipe/analyze/<新指標>.py` を作る。
2. 次の形で1関数=1指標を登録する:
   ```python
   from .registry import AnalysisContext, register

   @register("citations")   # ← CLIやrun_metricsから呼べる名前
   def citations(ctx: AnalysisContext) -> dict[str, "pl.DataFrame"]:
       frame = ctx.company_frame   # 1行=(特許×company_id) の企業帰属フレーム
       # ... 集計 ...
       return {"citations": result_df}   # {出力CSVベース名: DataFrame}
   ```
3. `analyze/__init__.py` の import 群に `from . import <新指標>  # noqa` を1行足す。
   → これだけで `analyze`/`all` の実行時に自動で走り、`output/<名前>.csv` が出る。
- 既存指標: `applications_timeseries`, `ipc_composition`, `lead_time`,
  `inventor_concentration`(個人依存度＋分布), `portfolio`(技術強みマップ/RTA), `watchlist`。
- 1指標が複数CSVを返してよい（辞書に複数キー。例: inventor_concentration は
  `inventor_concentration` と `inventor_distribution` の2表を返す）。
- **例(portfolio)**: `analyze/portfolio.py` は会社×技術の count/share/cagr/**RTA** を出す。
  RTA = (自社のその技術特化度) ÷ (全対象社での当該技術の普及度)。>1 で強み。分野軸(fields.yaml)を
  技術軸に流用しており、指標プラグインの良い雛形。`ctx.field_id` を見て軸を切替える例でもある。

## 2. グラフ(chart)を足す — `viz/` に1ファイル追加
1. `src/patentpipe/viz/<新グラフ>_chart.py` を作る。
2. 次の形で1関数=1グラフを登録する:
   ```python
   from .registry import VizContext, register_chart

   @register_chart("my_chart")
   def my_chart(ctx: VizContext) -> list["Path"]:
       df = ctx.results["applications_timeseries"]  # 指標の結果を参照
       # ... matplotlib で描画 ...  ctx.jp_ok=日本語可否, ctx.label(cid,name)=表示名
       # fig.savefig(ctx.fig_dir / "my_chart.png")
       return [ctx.fig_dir / "my_chart.png"]
   ```
3. `viz/__init__.py` の import 群に `from . import <新グラフ>_chart  # noqa` を1行足す。
   → `viz`/`all` 実行時に自動で走り、`output/figures/` にPNGが出る。
- 1グラフの失敗は全体を止めない（`generate_figures` が例外を捕捉して警告）。
- グラフはローカル確認用。将来の本番は Web(Chart.js/Cloudflare) に置換予定。

## 3. データ源(loader/parser)を足す — `parsers/` に1ファイル追加
将来「海外・翻訳・引用・リーガルステータス」等を取り込む時。
1. `src/patentpipe/parsers/<新ソース>.py` に `BaseParser` を継承したクラスを作る:
   ```python
   from .base import BaseParser

   class CitationParser(BaseParser):
       source = "citation_data"          # source名（正準スキーマの source 列に入る）
       def iter_chunks(self):
           # (chunk_key, 正準スキーマDataFrame) をチャンク単位で yield
           # chunk_key は manifest の二重取込防止キー（ファイル/更新日の相対パス）
           yield chunk_key, self.finalize(df)   # finalize が正準列を整える
   ```
2. `parsers/__init__.py` の `PARSERS` 辞書に `"citation_data": CitationParser` を足す。
3. `config/field_map.yaml` に対応セクションを足す。
   → `extract` が自動でこのソースも走査・取り込みするようになる。
- `finalize()` が「不足列を補完・年派生・list整形・doc_country/source付与」を担うので、
  パーサは分かる列だけ埋めればよい（未知/欠損列に強い）。

## 4. 正準スキーマにフィールドを足す — 既存を壊さず拡張
新フィールド（例: `citation_count`, `examiner_status`, `current_owner`）を足す時。
1. `src/patentpipe/__init__.py` の `CANONICAL_FIELDS` に列名を追加
   （list型なら `LIST_FIELDS` にも）。
2. `parsers/base.py` の `finalize()` は「不足列は null/空listで補完」するので、
   既存パーサは無改修で通る（**未知列を許容する作り**）。
3. 新フィールドを埋めたいパーサ側で、`field_map.yaml` に対応する列/XPath を足す。
- 権利移転追跡の布石として `prior_applicant_names`(list) と `rights_transfer`(bool) は
  既に枠を用意済み。差分upsertで出願人が変わると自動で埋まる。

## 5. 分野(技術セグメント)を足す — `config/fields.yaml` を編集
分野は「軸」なので、**指標プラグインを一切書き換えずに効く**（フィルタは analyze 入口で1回だけ）。
1. `config/fields.yaml` の `fields:` に1エントリ足す:
   ```yaml
   - field_id: my_segment          # 内部ID（出力ディレクトリ名・CLI --field 指定に使う）
     name: 私の技術分野             # 表示名（グラフ/CSVメタ・将来Webのドロップダウン）
     scheme: both                  # ipc | fi | both（判定に見る分類系統）
     codes: [H01L, C09]            # IPC/FI接頭辞（前方一致。1桁〜サブクラス〜メイングループ可）
   ```
2. 使う: `python -m patentpipe.cli analyze --field my_segment`（`viz`/`all` も `--field` 可）。
   → その分野に該当する特許だけで全指標を再計算し、`output/fields/my_segment/` に隔離出力。
3. メンバーシップの厳密さは `settings.yaml` の `field_match`:
   `primary`(筆頭分類が一致・既定/狭め) / `any`(付与IPC/FIのいずれか一致・広め)。
4. 一覧は `python -m patentpipe.cli list-fields`。
- 粒度・命名・コードはユーザーが自由に調整してよい（fields.yaml のコメント参照）。

---

## アーキテクチャ（データフローと責務分離）
```
sample(合成) ─┐
              ▼
  extract ──►  正準Parquet（company非依存・application_yearでパーティション・差分upsert）
   （重いHDDスキャン。会社追加時は再実行不要＝キャッシュ/再利用）
              ▼
  tag    ──►  タグ付きParquet（applicant_names→company_id 付与。共同出願は各社フルカウント）
   （会社を足したら tag+analyze の軽い再実行だけでよい）
              ▼
  analyze ─►  指標CSV（全社1パス集計・横比較可能・縦持ちUTF-8 BOM）
              ▼
  viz    ──►  確認用グラフPNG
```
- **会社を追加/変更**したら: `companies.yaml` を直して `tag` → `analyze`（`extract` 不要）。
- **差分データが届いた**ら: `extract --mode diff` → `tag` → `analyze`。
- 分析結果は company_id をキーに縦持ち構造化しており、将来の Web/API がそのまま読める。

## 将来のWeb化(Phase C)の布石
- 名寄せは今は `companies.yaml` 手書き前提。将来「索引の出願人名一覧から候補を出す」
  ための `normalize.suggest_candidates(query, applicant_index)` を分離済み（スタブ）。
  Web の「会社名入力→名寄せ候補サジェスト」がこの関数を呼べる。
- `normalize.lookup_corporate_number()` に法人番号突合フック（スタブ）。
