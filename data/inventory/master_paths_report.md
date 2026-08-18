# 整理標準化データ XML期 4マスタ 要素パス調査報告

`field_map.yaml` のXMLプロファイル（registrm / cdocm / searchm / appealm）を書くための実測調査。
**すべて実データからの観測値であり、仕様書からの引用や推測は含まない。**
存在を確認できなかったものは「見つからない」と明記した。

## 調査方法

- 入力台帳: `data/inventory/iso_contents.csv`（`label_fmt == "XML"` の行）
- 読み口: `src/patentpipe/iso_reader.py` の `IsoImage` ＋ `src/patentpipe/parsers/seiri_iso.py` の `wrap_records()`
- 各マスタにつき **XML期の最初のISOと最後のISO** の先頭データファイル
  （`/patent/<master>/contents/data0001/0001.xml`）を読み、先頭 **200レコード**（最後のISOは100レコード）を集計
  - 最初: `P2003-25(01-01)20040317-XML.ISO`（2004年3月納品）
  - 最後: `P2019-25(01_01)20190925-XML.ISO`（2019年9月納品）
- レコード要素は3マスタとも **`jp:infdoc`**（1ファイル=1,000レコード、フラット並び）。
  基底要素はその直下の唯一の子。パスはすべて**基底要素を含む、`jp:infdoc` からの相対パス**で表記
- 名前空間: `jp` → `http://www.jpo.go.jp`。**`jp:` の有無は実物のまま**書いてある。
  接頭辞なしの要素（`application-reference` `document-id` `doc-number` `date` `country` `kind` `name`
  `publication-reference` `invention-title` `registered-number` `dates-of-public-availability`
  `printed-with-grant`）に `jp:` を付けると**1件もマッチしない**。逆も同じ

表の「出現/レコード」は「出現総数 ÷ サンプルレコード数」。`—` はそのサンプルで**1件も観測されなかった**ことを示す。

---

## 1. registrm（登録マスタ）

- 基底要素: `jp:registration-article-info`（`jp:infdoc` 直下）
- サンプル: 2004年ISO 200件（1977年出願ごろの古い登録）／2019年ISO 100件（1994年出願ごろ）

### 葉要素（テキストを持つもの）

| パス（jp:infdoc からの相対） | 2004 | 2019 | 例（40字まで） |
|---|---:|---:|---|
| `jp:registration-article-info/application-reference/document-id/country` | 1.00 | 1.00 | `JP` |
| `jp:registration-article-info/application-reference/document-id/doc-number` | 1.00 | 1.00 | `1977016008` |
| `jp:registration-article-info/application-reference/document-id/date` | 1.00 | 1.00 | `19770216` |
| `jp:registration-article-info/invention-title` | 1.00 | 1.00 | `改良されたセル状再帰反射性シ−テイングの製造法` |
| `jp:registration-article-info/jp:law` | 1.00 | 1.00 | `1` |
| `jp:registration-article-info/jp:renewal-date` | 1.00 | 1.00 | `20040220` |
| `jp:registration-article-info/jp:number-of-claim-info` | 1.00 | 1.00 | `1` |
| `jp:registration-article-info/jp:term-of-payment-info` | 1.00 | 1.00 | `11` |
| `jp:registration-article-info/jp:date-of-expiration-info` | 1.00 | 1.00 | `19970414` |
| `jp:registration-article-info/jp:closed-register-info/jp:register-closing-date` | 1.00 | 0.02 | `19970709` |
| `jp:registration-article-info/jp:detail-of-registration-info/jp:cancellation-classification` | 1.00 | 1.00 | `2` |
| `jp:registration-article-info/jp:detail-of-registration-info/jp:final-date-of-duration` | 1.00 | 1.00 | `19970216` |
| `jp:registration-article-info/jp:detail-of-registration-info/jp:termination-of-right-date` | 1.00 | 0.02 | `19970216` |
| `jp:registration-article-info/jp:detail-of-registration-info/jp:flag-of-relation-with-government` | 1.00 | 1.00 | `0` |
| `jp:registration-article-info/jp:detail-of-registration-info/jp:payment-of-annual-fee-flag` | 1.00 | 1.00 | `0` |
| `jp:registration-article-info/jp:detail-of-registration-info/jp:transfer-of-closed-register-flag` | 1.00 | 1.00 | `1` |
| `jp:registration-article-info/jp:holder-of-right-or-attorney-info/jp:holder-of-right-info/jp:name` | 1.15 | 1.15 | `ミネソタ　マイニング　アンド　マニユフアクチユアリング　コンパニ−` |
| `jp:registration-article-info/jp:holder-of-right-or-attorney-info/jp:holder-of-right-info/jp:address` | 1.15 | 1.15 | `東京都台東区` |
| `jp:registration-article-info/jp:holder-of-right-or-attorney-info/jp:holder-of-right-info/registered-number` | 0.005 | 0.84 | `000135748` |
| `jp:registration-article-info/jp:holder-of-right-or-attorney-info/jp:attorney-info/jp:name` | 0.005 | 1.95 | `柳田　征史` |
| `jp:registration-article-info/jp:holder-of-right-or-attorney-info/jp:attorney-info/jp:kind-of-attorney` | 0.005 | 1.95 | `1` |
| `jp:registration-article-info/jp:holder-of-right-or-attorney-info/jp:attorney-info/registered-number` | 0.005 | 1.95 | `100073184` |
| `jp:registration-article-info/publication-reference/document-id/doc-number` | 2.00 | 1.00 | `1986013561` |
| `jp:registration-article-info/publication-reference/document-id/date` | 2.00 | 1.00 | `19860414` |
| `jp:registration-article-info/publication-reference/document-id/country` | 2.00 | 1.00 | `JP` |
| `jp:registration-article-info/publication-reference/document-id/kind` | 1.00 | 1.00 | `B2` |
| `jp:registration-article-info/publication-reference/document-id/name` | 1.00 | 1.00 | `Patent` |
| `jp:registration-article-info/dates-of-public-availability/printed-with-grant/document-id/doc-number` | 0.005 | 1.00 | `2741340` |
| `jp:registration-article-info/dates-of-public-availability/printed-with-grant/document-id/country` | 0.005 | 1.00 | `JP` |
| `jp:registration-article-info/jp:priority-in-registration-info/jp:m-priority-country` | 0.09 | 0.20 | `US` |
| `jp:registration-article-info/jp:priority-in-registration-info/jp:priority-claim-date` | 0.09 | 0.20 | `19760217` |
| `jp:registration-article-info/jp:priority-in-registration-info/jp:number-of-count` | 0.09 | 0.20 | `1` |
| `jp:registration-article-info/jp:trial-decision-date-info/jp:final-decision-date` | 0.87 | 0.94 | `19880701` |
| `jp:registration-article-info/jp:trial-decision-date-info/jp:trial-decision-date` | 0.14 | 0.06 | `19881027` |
| `jp:registration-article-info/jp:intermediate-in-registration-inf/jp:registration-action/jp:m-intermediate-code` | 10.90 | 26.89 | `R313531` |
| `jp:registration-article-info/jp:intermediate-in-registration-inf/jp:registration-action/jp:m-construct-date` | 10.90 | 26.89 | `20030415` |
| `jp:registration-article-info/jp:intermediate-in-registration-inf/jp:registration-action/jp:accept-payment-dispatch-date` | 10.90 | 26.83 | `20030409` |
| `jp:registration-article-info/jp:intermediate-in-registration-inf/jp:registration-action/jp:corresponding-mark` | 10.90 | 26.89 | `01` |
| `jp:registration-article-info/jp:intermediate-in-registration-inf/jp:registration-action/jp:amount-of-fee` | 0.75 | — | `134400` |
| `jp:registration-article-info/jp:rate-of-share-info` | — | 0.02 | `0002500100` |
| `jp:registration-article-info/jp:trust-registration-info` | — | 1.00 | `0` |
| `jp:registration-article-info/jp:transfer-registration-application-receipt-info/jp:transfer-registration-application-receipt/jp:receipt-date` | — | 0.01 | `20190807` |
| `jp:registration-article-info/jp:transfer-registration-application-receipt-info/jp:transfer-registration-application-receipt/jp:receipt-number` | — | 0.01 | `2019005445` |
| `jp:registration-article-info/jp:transfer-registration-application-receipt-info/jp:transfer-registration-application-receipt/jp:transfer-name` | — | 0.01 | `移転登録申請` |

### 属性

| パス | 2004 | 2019 | 例 |
|---|---:|---:|---|
| `jp:registration-article-info/application-reference/@appl-type` | 1.00 | 1.00 | `0000` |
| `jp:registration-article-info/application-reference/document-id/@lang` | 1.00 | 1.00 | `ja` |
| `jp:registration-article-info/publication-reference/@jp:kind-of-jp` | 2.00 | 1.00 | `B` / `NA` / `B9` |
| `jp:registration-article-info/publication-reference/document-id/@lang` | 2.00 | 1.00 | `ja` |
| `jp:registration-article-info/dates-of-public-availability/printed-with-grant/document-id/@lang` | 0.005 | 1.00 | `ja` |

### `publication-reference` の `@jp:kind-of-jp` 別内訳（各ISOの先頭ファイル全1,000件で追加集計）

| ISO / データファイル | `@jp:kind-of-jp` | `kind` | 件数 | 例（doc-number, date, name） |
|---|---|---|---:|---|
| 2004 data0001 | `B`  | `B2` | 985 | `1986013561`, `19860414`, `Examined patent application publication`（＝公告公報） |
| 2004 data0001 | `NA` | なし | 985 | `1481371`, `19890210`, name なし（＝**登録番号＋設定登録日**） |
| 2004 data0001 | `B9` | `B2` | 15  | `2525345`, `19960531`, `Patent`（＝特許公報） |
| 2019 data0001 | `B9` | `B2`/`B1` | 1,000 | `2741340`, `19980130`, `Patent` |
| 2019 data0036 | `B9` | `B2`/`B1` | 1,000 | `5412282`, `20131115`, `Patent` |
| 2019 data0071 | `B9` | なし/`B1`/`B2` | 450 | `6585828`, `20190913`, `Patent` |

**2019年ISOでは `NA`（登録記事）が全ファイルを通じて1件も見つからない。**

### 概念との対応（registrm）

- **出願番号**: `jp:registration-article-info/application-reference/document-id/doc-number`（同 `date` が出願日）。**この一帯は全部接頭辞なし**
- **登録番号**:
  - 2019年期: `jp:registration-article-info/dates-of-public-availability/printed-with-grant/document-id/doc-number`（100%）。
    `publication-reference[@jp:kind-of-jp='B9']/document-id/doc-number` も同値（name=`Patent`）
  - 2004年期: `publication-reference[@jp:kind-of-jp='NA']/document-id/doc-number`（985/1000。`printed-with-grant` は15/1000しか無い）
  - → 取りこぼさないには**両方を引いて優先順位で束ねる**必要がある
- **登録日**: 2004年期は `publication-reference[@jp:kind-of-jp='NA']/document-id/date`（例 `19890210`）。
  **2019年期のサンプルでは設定登録日そのものの葉は見つからない**。
  `B9` の `date` は特許公報の発行日（登録日より数週間〜数ヶ月後）で、`printed-with-grant/document-id/date` は
  要素はあるがテキストが空（0/1000）。代替として登録経過記事（`jp:m-intermediate-code`＝`A01` 等の
  `jp:m-construct-date`）が候補だが、コードの意味は未確認 → **確認するまで field_map に書かない**
- **権利者名**: `jp:holder-of-right-or-attorney-info/jp:holder-of-right-info/jp:name`（住所 `jp:address`、
  識別番号は**接頭辞なしの** `registered-number`。9桁の申請人コードであり法人番号ではない）。
  共有のとき繰り返す（平均1.15）。代理人は兄弟の `jp:attorney-info`
- **存続期間満了日**: `jp:detail-of-registration-info/jp:final-date-of-duration`（出願日＋20年と一致することを確認）。
  なお `jp:date-of-expiration-info` も毎レコードあるが値が数日〜ずれる（用途未確認）
- **権利消滅日**: `jp:detail-of-registration-info/jp:termination-of-right-date`。
  消滅済みの権利にしか入らない（2019年サンプルで2/100）。閉鎖日は `jp:closed-register-info/jp:register-closing-date`、
  抹消区分は `jp:cancellation-classification`
- **移転関連**: `jp:transfer-registration-application-receipt-info/jp:transfer-registration-application-receipt/`
  配下の `jp:receipt-date` / `jp:receipt-number` / `jp:transfer-name`（例 `移転登録申請`）。
  **2019年期にのみ観測、頻度は低い（1/100）**。移転の相手方（新旧権利者名）はこの中には**見つからない** —
  権利者記事は常に現在値。履歴が要るなら登録経過記事（`jp:registration-action`、例 `R313531`）のコード解読が必要

---

## 2. cdocm（引用文献マスタ）

- 基底要素: `jp:internal-appli-cited-doc-info`（`jp:infdoc` 直下）
- 構造: 1レコード＝1出願。`jp:cited-remain-data-info`（起案単位、平均1.6〜4.0回）が繰り返し、
  その中で `jp:internal-appli-cited-doc-prof`（文献単位）が繰り返す

### 葉要素

| パス（jp:infdoc からの相対） | 2004 | 2019 | 例（40字まで） |
|---|---:|---:|---|
| `jp:internal-appli-cited-doc-info/application-reference/document-id/country` | 1.00 | 1.00 | `JP` |
| `jp:internal-appli-cited-doc-info/application-reference/document-id/doc-number` | 1.00 | 1.00 | `1980127438` |
| `jp:internal-appli-cited-doc-info/jp:law` | 1.00 | 1.00 | `1` |
| `jp:internal-appli-cited-doc-info/jp:renewal-date` | 1.00 | 1.00 | `20040225` |
| `jp:internal-appli-cited-doc-info/jp:cited-remain-data-info/jp:cited-type` | 1.65 | 4.02 | `19` |
| `jp:internal-appli-cited-doc-info/jp:cited-remain-data-info/jp:drafting-date` | 1.65 | 4.01 | `19880628` |
| `jp:internal-appli-cited-doc-info/jp:cited-remain-data-info/jp:internal-appli-cited-doc-prof/jp:cited-document-number` | 5.17 | 18.12 | `JPA 353095602` |
| `.../jp:internal-appli-cited-doc-prof/jp:cited-document-category` | — | 1.48 | `OOX` |
| `.../jp:internal-appli-cited-doc-prof/jp:m-publication-name` | — | 1.48 | `実験成績証明書` |
| `.../jp:internal-appli-cited-doc-prof/jp:m-date-flag` | — | 1.42 | `1` |
| `.../jp:internal-appli-cited-doc-prof/jp:publish-date` | — | 1.31 | `20120511` |
| `.../jp:internal-appli-cited-doc-prof/jp:issue` | — | 0.92 | `第六版第一刷` |
| `.../jp:internal-appli-cited-doc-prof/jp:m-quotation-page` | — | 0.92 | `Ｐ４１−５２` |
| `.../jp:internal-appli-cited-doc-prof/jp:dissertation-title` | — | 0.75 | `４章運動と体重および身体組成の変化` |
| `.../jp:internal-appli-cited-doc-prof/jp:author-or-translater` | — | 0.62 | `勝野久美子` |
| `.../jp:internal-appli-cited-doc-prof/jp:publisher` | — | 0.61 | `中村亮` |
| `.../jp:internal-appli-cited-doc-prof/jp:m-publishing-country` | — | 0.46 | `JP` |

（`.../` は `jp:internal-appli-cited-doc-info/jp:cited-remain-data-info/` の省略。field_map には完全形で書くこと）

### 属性

| パス | 2004 | 2019 | 例 |
|---|---:|---:|---|
| `jp:internal-appli-cited-doc-info/application-reference/@appl-type` | 1.00 | 1.00 | `0000` |
| `jp:internal-appli-cited-doc-info/application-reference/document-id/@lang` | 1.00 | 1.00 | `ja` |

### 概念との対応（cdocm）

- **出願番号**: `jp:internal-appli-cited-doc-info/application-reference/document-id/doc-number`。
  **`date`（出願日）はこのマスタには見つからない**（`country` と `doc-number` のみ）
- **引用文献番号**: `jp:cited-remain-data-info/jp:internal-appli-cited-doc-prof/jp:cited-document-number`
  （例 `JPA 353095602` — 種別コード＋空白＋番号の複合文字列。非特許文献のレコードではこの要素の代わりに
  上記の書誌系要素群が入る）
- **引用種別**: `jp:cited-remain-data-info/jp:cited-type`（数字2桁コード、例 `19`）。
  文献側の `jp:cited-document-category`（例 `OOX`）は2019年期のみの別概念（カテゴリー表示）
- **起案日**: `jp:cited-remain-data-info/jp:drafting-date`（起案単位。同一起案内の全文献に共通）

---

## 3. searchm（サーチマスタ）

- 基底要素: `jp:search-article-info`（`jp:infdoc` 直下）

### 葉要素

| パス（jp:infdoc からの相対） | 2004 | 2019 | 例（40字まで） |
|---|---:|---:|---|
| `jp:search-article-info/application-reference/document-id/country` | 1.00 | 1.00 | `JP` |
| `jp:search-article-info/application-reference/document-id/doc-number` | 1.00 | 1.00 | `1952012112` |
| `jp:search-article-info/application-reference/document-id/date` | 1.00 | 1.00 | `19520801` |
| `jp:search-article-info/invention-title` | 0.30 | 0.68 | `ツツガタ　ヒユ−ズ　ノ　セイゾウホウ` |
| `jp:search-article-info/jp:law` | 1.00 | 1.00 | `1` |
| `jp:search-article-info/jp:renewal-date` | 1.00 | 1.00 | `20040302` |
| `jp:search-article-info/jp:literature-info/jp:material-type` | 1.00 | 1.00 | `P` |
| `jp:search-article-info/jp:literature-info/jp:public-announcement-date` | 1.00 | 1.00 | `19550215` |
| `jp:search-article-info/jp:literature-info/jp:typically-literature-no` | 1.00 | 1.00 | `JPB330000928` |
| `jp:search-article-info/jp:literature-info/jp:document-number` | — | 0.14 | `JPB352008738` |
| `jp:search-article-info/jp:theme-code-info/jp:theme-code` | 3.17 | 3.72 | `2E110` |
| `jp:search-article-info/jp:F-term-info/jp:theme-code-F-term/jp:theme-code` | 20.60 | 11.81 | `2E220` |
| `jp:search-article-info/jp:F-term-info/jp:theme-code-F-term/jp:F-term` | 20.60 | 11.81 | `AA07` |
| `jp:search-article-info/jp:F-term-info/jp:theme-code-F-term/jp:F-term-additional-code` | 2.50 | — | `X` |
| `jp:search-article-info/jp:IPC-for-search-info/jp:IPC-for-search/jp:IPC-section` | 6.98 | 2.81 | `E` |
| `jp:search-article-info/jp:IPC-for-search-info/jp:IPC-for-search/jp:IPC-class` | 6.98 | 2.81 | `04` |
| `jp:search-article-info/jp:IPC-for-search-info/jp:IPC-for-search/jp:IPC-subclass` | 6.98 | 2.81 | `F` |
| `jp:search-article-info/jp:IPC-for-search-info/jp:IPC-for-search/jp:IPC-main-group` | 6.98 | 2.81 | `15` |
| `jp:search-article-info/jp:IPC-for-search-info/jp:IPC-for-search/jp:IPC-separator` | 6.98 | 2.81 | `/` |
| `jp:search-article-info/jp:IPC-for-search-info/jp:IPC-for-search/jp:IPC-sub-group` | 6.98 | 2.81 | `08` |
| `jp:search-article-info/jp:IPC-for-search-info/jp:IPC-for-search/jp:IPC-identification-sub-code` | 6.98 | 2.81 | `A` |
| `jp:search-article-info/jp:IPC-for-search-info/jp:IPC-for-search/jp:IPC-identification-code` | 0.90 | 0.22 | `102` |
| `jp:search-article-info/jp:IPC-for-search-info/jp:IPC-for-search/jp:version-number` | 6.98 | 2.81 | `4` |
| `jp:search-article-info/jp:examiner-free-key-word-info/jp:examiner-free-key-word/jp:theme-code` | 3.86 | 1.09 | `2E110` |
| `jp:search-article-info/jp:examiner-free-key-word-info/jp:examiner-free-key-word/jp:free-word` | 3.86 | 1.09 | `積層` |

### 属性

| パス | 2004 | 2019 | 例 |
|---|---:|---:|---|
| `jp:search-article-info/application-reference/@appl-type` | 1.00 | 1.00 | `NA`（2019年期は `N/A`） |
| `jp:search-article-info/application-reference/document-id/@lang` | 1.00 | 1.00 | `ja` |

### 概念との対応（searchm）

- **出願番号**: `jp:search-article-info/application-reference/document-id/doc-number`（`date` が出願日）
- **Fターム**: コンテナ `jp:F-term-info/jp:theme-code-F-term`（繰り返し）内の
  **`jp:theme-code`（例 `2E220`）＋ `jp:F-term`（例 `AA07`）のペア**。
  付加コード `jp:F-term-additional-code`（例 `X`）は2004年期にのみ観測（2019年サンプルでは見つからない）。
  ※出願全体のテーマコード一覧は別コンテナ `jp:theme-code-info/jp:theme-code`
- **サーチIPCの構成要素**: コンテナ `jp:IPC-for-search-info/jp:IPC-for-search`（繰り返し）内の
  `jp:IPC-section` + `jp:IPC-class` + `jp:IPC-subclass` + `jp:IPC-main-group` + `jp:IPC-separator` +
  `jp:IPC-sub-group` の6要素連結で `E04F15/08` を組み立てる（appm と同じ分解方式）。
  ほかに `jp:IPC-identification-sub-code`（例 `A`、旧IPC識別記号。ほぼ毎回）、
  `jp:IPC-identification-code`（例 `102`、まれ）、`jp:version-number`（IPC版数）が付く

---

## 4. appealm（審判マスタ）— XML期のイメージは存在しない

`data/inventory/iso_contents.csv` を全行集計した結果:

| master | SGML | XML |
|---|---:|---:|
| appealm | **558** | **0** |
| registrm | 77 | 511 |
| cdocm | 77 | 509 |
| searchm | 77 | 518 |

appealm は `label_fmt == "XML"` の行が **0件**。全1,135イメージ中、appealm を収録するのは
SGML形式の558本だけであり、XML期の `*-XML.ISO` には appealm ディレクトリ自体が入っていない。
**したがって appealm の XMLプロファイルを field_map に書く必要はない**（書いても永久にマッチしない）。
XML期のパスは調査不能につきすべて「見つからない」。

---

## 横断的な注意（field_map を書くときの落とし穴）

1. **接頭辞の混在パターンは3マスタ共通**: WIPO ST.32 由来の書誌系要素
   （`application-reference` / `publication-reference` / `document-id` / `doc-number` / `date` / `country` /
   `kind` / `name` / `invention-title` / `registered-number` / `dates-of-public-availability` /
   `printed-with-grant`）だけが接頭辞なしで、JPO独自要素はすべて `jp:` 付き。
   特に `jp:holder-of-right-info/registered-number` のように **`jp:` 付き親の直下に無印の子**が来る
2. **レコード境界は3マスタとも `jp:infdoc`**（appm と同じ）。基底要素だけがマスタごとに違う
3. **世代内でも要素セットが動く**: registrm の登録番号の置き場（`NA`→`B9`/`printed-with-grant`）、
   cdocm の非特許文献書誌（2019年期のみ）、searchm の `jp:F-term-additional-code`（2004年期のみ）。
   2004年と2019年の端点しか見ていないので、切り替わり時期は未確認
4. **登録日（registrm・2019年期）だけは今回の観測で確定できなかった**。実装前に登録経過記事の
   コード表（`jp:m-intermediate-code`）を確認するか、`B9` 公報発行日で代用するかを決めること

### サンプルの出所（再現用）

| master | ISO | データファイル | 件数（ファイル内/集計） |
|---|---|---|---|
| registrm | `D:\【整理標準化データ】\【特許整理標準化XML・SGMLデータ】\整理標準化データ特2002-2019\2004\P2003-25(01-01)20040317-XML.ISO` ほか2019年版 | `/patent/registrm/contents/data0001/0001.xml` | 1,000 / 200（2019年版は100） |
| cdocm | 同上2本 | `/patent/cdocm/contents/data0001/0001.xml` | 1,000 / 200（同100） |
| searchm | 同上2本 | `/patent/searchm/contents/data0001/0001.xml` | 1,000 / 200（同100） |

観測スクリプトは scratchpad の一時ファイルで実行（リポジトリには追加していない）。
`@jp:kind-of-jp` の内訳のみ、各ファイル全1,000件＋2019年ISOの data0036・data0071 でも追加確認した。
