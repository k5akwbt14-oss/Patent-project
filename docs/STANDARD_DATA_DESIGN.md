# 標準データ（tar.gz）の取り込み設計

整理標準化データ（ISO・〜2019-09）を `build_master.py` が入れる。
こちらは標準データ（TSV・〜2026-02）を入れて**2019-10以降の空白を埋める**。
出願番号の形式が両者で一致するので、そのまま同じマスターへ重ねられる。

- 仕様の突合結果: `data/inventory/standard_data_mapping_report.md`
- 実データの構造: `data/inventory/pmab_gr_probe.json`（`scripts/probe_pmab_gr.py` が生成）

## 出願番号の形式が一致することを確認済み

仕様書コード表 **01550** が `app_num` を **C10 ＝ 出願年(西暦4桁) + 連番6桁**と定義。
整理標準化側の `filing-info/application-number`（実測 `1973032882`）と同じ形。
**ここがズレていたら2019年前後で繋がらなかった。**

## 最大の山: `01/upd_pmab_gr_appl_case_biblog.tsv`

377,038,283行 / 展開30.5GB。出願人・発明者・優先権・指定国・親出願が
**1ファイルに同居**し、`article_id` で行の種別が決まる。

先頭40万行の実測:

| `article_id` | 割合 | 中身 | 我々のテーブル |
|---|---:|---|---|
| `aa` | 33.4% | 出願人・代理人の**識別番号**（`abaa_appl_atty_class` 1=出願人/2=代理人） | applicants / agents |
| `ii` | 25.6% | 発明者（**氏名・住所が同じ行にある**） | inventors |
| `ct` | 12.2% | 請求人・代理人 | （審判側。後日） |
| `at` | 9.1% | 共通列のみ | 用途未確認 |
| `ds` | 7.7% | **PCT指定国**（`abds_design_state_cd`） | applications.designated_states |
| `ae` | 3.7% | 出願人・代理人の**氏名・住所** | applicants（名前の供給元） |
| `na` | 3.1% | **親出願**（`abna_newapp_app_num`＝分割・変更の元） | applications.parent_application_number |
| `pp` | 2.7% | 優先権（国・番号・日） | priorities |

## ★名前は別の行にある。ただし全部ではない

`aa` 行（133,522件）には識別番号しかなく、氏名は `ae` 行にある。
両者は `crrspnd_num`（対応番号）で結ぶ。

**しかし `ae` は `aa` の 11.1% しかない。** 理由は実データを見れば分かる:

| | 割合 | 名前の取り方 |
|---|---:|---|
| `abaa_appl_atty_id` あり | **93.3%** | 識別番号で**申請人登録マスタ(03)を引く**。`ae` 行は不要 |
| 識別番号なし | 6.7% | `crrspnd_num` で `ae` 行を引く（外国出願人・古い出願） |

実例（`abaa_crrspnd_num` の値が使い分けを示している）:

    app_num=1964002632  aa repeat=1  atty_class=1 appl_atty_id=000000320 crrspnd_num=0000
                         → 識別番号あり。名前は 03 から引く（0000＝対応行なし）
    app_num=1964013037  aa repeat=1  atty_class=1 （識別番号なし） crrspnd_num=0001
                         → 名前は ae 行の crrspnd_num=0001 から引く

**つまり申請人登録マスタ(03)を先に入れておくことが前提になる。**
これは費用対効果の順番（03が1番）と一致していて、既に取り込み済み。

## ★1パスでは書けない（当初の判断は誤りだった）

**最初この節には「1パスで書ける」と書いていた。誤りだったので経緯ごと残す。**

3出願（1964002632 → 1964004683 → 1964013037）を見て「app_num で単調増加、
同一出願の行は隣接」と判断した。標本が3件では足りなかった。
400万行で数え直した結果（`scripts/check_pmab_gr_contiguity.py`）:

    読了 4,000,000 行 / 359,665 出願
    分断された出願（一度離れて再登場）: 31,342 件 = 全出願の 8.71%
      分断の幅: 中央値 48 行 / **最大 2,260,636 行**
    app_num が減少した箇所（＝ソートされていない）: 22,862

**「app_num が変わったら確定して吐く」逐次グループ化を使うと、
分断された8.7%の出願の行を取りこぼす**（後から同じ出願番号が再登場しても
別物として扱われ、出願人が欠けたり `seq` が重複したりする）。
しかも377M行を流し終えてから気づく類の欠陥になる。

### 正しい設計: 記事別に振り分けてから結合する二段構え

    第1段（解凍1回）: 行を article_id で振り分け、記事別Parquetへ追記
        aa → staging/_std/aa/*.parquet   （出願人・代理人の識別番号）
        ae → staging/_std/ae/*.parquet   （識別番号なしの氏名・住所）
        ii → inventors / pp → priorities / ds → 指定国 / na → 親出願
    第2段（SSD上・polars lazy）: 出願番号で結合
        aa ⟕ ae（crrspnd_num）⟕ applicant_master（識別番号）→ applicants / agents

第1段はメモリが平坦（バッチごとに書くだけ）、第2段はSSD上の Parquet 同士の
結合なのでストリーミングで通せる。**解凍は1回で済む**（30.5GBを2回読まない）。

### 読む量を1割減らせる

`at`・`ga`（計13.5%）は本ファイルに実列が無く、共通列しか埋まっていない。
振り分けの時点で捨ててよい。

### 各記事の行き先

| `article_id` | 行き先 | 備考 |
|---|---|---|
| `aa` | applicants / agents | `abaa_appl_atty_class` 1=出願人 / 2=代理人 |
| `ae` | （`aa` の名前を補完） | 識別番号が無い出願人だけ。`crrspnd_num` で突合 |
| `ii` | inventors | 氏名・住所が同じ行にある |
| `pp` | priorities | |
| `ds` | applications.designated_states | |
| `na` | ★**向きが逆**。下記参照 | |
| `at` `ga` | **捨てる** | 実列が空 |

`repeat_num` は仕様書の主キー構成要素（`law_cd, app_num, article_id, repeat_num`）で、
記事内の連番。**そのまま `seq` に使える**（重複ゼロを確認）。

## ★`na` 行の向きを取り違えていた（訂正）

当初この節に「`na` 行（`abna_newapp_app_num`）は
`applications.parent_application_number` の供給元」と書いた。**逆だった。**

`abna_newapp_app_num` は**その出願から分かれて出た新しい出願（＝子）**を指す。
実データで確認:

    app_num=1967000822  newapp=1978121950  typ=04  → newapp の方が新しい
    app_num=1967001298  newapp=1976082637  typ=04  → 同上

仕様書のコード表 **01490 新願フラグ** も
「当該出願に対して**新出願が出願されているか否か**」と定義している
（`abna_newapp_app_typ` はコード表 01100 原出願種別。04=分割 / 05=変更）。

**親出願は別の場所にある。** g系ファイルの `abpa_parent_app_num`
（`build_applications` が既に読んでいる列）がそれ。

したがって:
- `applications.parent_application_number` ← `abpa_parent_app_num`（g系。取得済み）
- `na` 行を使うなら **newapp 側の出願に対して「親はこれ」と書き込む**形に反転させる。
  取り込み時は生の列名のまま `staging/_std/parent_application.parquet` へ置き、
  反転はマスターへ入れる段で行う

## 取り込み順（費用対効果順）

`standard_data_mapping_report.md` §15 より。行数は実測。

| 順 | 対象 | 行数 | 状態 |
|---|---|---:|---|
| 1 | `03` 申請人登録マスタ | 1.5M | **完了** |
| 2 | `01` の g系4本（案件の背骨） | 16M×4 | 次 |
| 3 | `01/upd_pmab_gr_appl_case_biblog` | **377M** | 本ドキュメントの設計で実装 |
| 4 | `05` 権利者＋管理情報 | 14M | |
| 5 | `08` 引用 | 72M | |
| 6 | `17` 審判 | 6M | 無効審判の請求人＝攻守関係が取れる |
| 7 | `05` 経過情報から移転コードだけ抽出 | 74M中の一部 | ★下記 |

## ★移転データは前提が崩れている

`05/upd_trnsfr_rcpt_info_p.tsv` は特許ぶん5,079行しかなく、実測した行は中身が空だった。
`transfers` は本プロジェクトの中心指標のひとつなので、設計をやり直す必要がある:

- 経過情報 `upd_prog_info_div_p` の登録中間コード **`R31311*`**（本権移転登録申請書。
  相続・合併／譲渡の別が取れる）をイベント源にする
- 権利者 `upd_right_person_art_p` の世代差分で from/to を再構成する

**要検証**。実装前に実データで確かめること。
