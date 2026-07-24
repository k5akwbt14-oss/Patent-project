# データ・ウィッシュリスト（今後必要なデータ）

今回のHDD発注(16項目)に含まれない/部分的で、今後の分析拡張に必要なデータを
優先度・用途・入手元つきで記録する。指標側は既にプラグインで受け入れ可能。

## HIGH（次回HDD発注候補）
1. **JP引用・被引用データ（審査官引用/被引用）**
   - 用途: 他社ブロックマトリクス、強特許判定（被引用数）。
   - 現状: 今回は中国引用のみでJP分は未発注。
   - 入手元: 特許庁 特許情報標準データ（引用文献情報の項目）。
   - 受け皿: 予約列 `citations_examiner`（+ 新パーサ/指標）。

2. **パテントファミリー / PCT指定国（outbound）**
   - 用途: 海外出願国タイムライン、質×量（重要案件ほど多国出願）。
   - 現状: 今回は国内移行PCT（inbound）のみ。
   - 入手元: 特許庁データ or 商用DB（DOCDB/INPADOCファミリー等）。
   - 受け皿: 予約列 `family_size`, `designated_states`。

3. **明細書本文 / 高精度公報テキスト**
   - 用途: 実施例数、データの細かさ、クレーム全文解析。
   - 現状: 今回HDDに本文なし。
   - 入手元: 別HDD発注 or JPO/商用API。
   - 受け皿: `docstore` 本文バックエンド（本番索引には混ぜず、ローカル・オンデマンドで隔離）。

## MEDIUM
4. **Fターム全件**（現状はPCT移行分のみ）
   - 用途: 技術ポートフォリオのより細かい分類分析。
   - 受け皿: 分類テーブルに列追加（field_map で対応）。

5. **請求項数の実データ確認**
   - 用途: 権利範囲の広さ・出願の重さの代理指標。
   - 受け皿: 予約列 `claim_count`。

## RESOURCE（HDD不要・無料）
6. **国税庁 法人番号API**
   - 用途: 名寄せ・子会社統合の裏取り（13桁法人番号で厳密同定）。
   - 受け皿: `normalize.lookup_corporate_number()`（現在スタブ）。

---

これらは全て、正準スキーマの**予約列**
（`priority_date` / `priority_numbers` / `claim_count` / `inventor_names` /
`parent_application_number` / `is_divisional` / `designated_states` /
`citations_examiner` / `family_size`）で受けられる。
取り込みは `parsers/base` を継承した新ローダ＋`field_map.yaml` の対応列追加、
分析は `analyze/` のプラグイン指標追加で後付けできる（既存パイプラインは無改修）。
詳細な手順は `docs/EXTENDING.md`。
