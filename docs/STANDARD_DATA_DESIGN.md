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

## 1パスで書ける

`app_num` でソート済みかつ**同一出願の行が連続している**ことを実測で確認
（1964002632 → 1964004683 → 1964013037 と単調増加、同一 app_num の行は隣接）。

したがって **app_num が変わったところで1出願ぶんを確定して吐く**、
という逐次グループ化で足りる。377M行を2回読む必要はない。
バッファに載るのは1出願ぶん（数十行）だけなのでメモリも平坦。

    行を読む → app_num が変わったら
      aa 行 → 識別番号があれば applicants/agents をそのまま作る
             無ければ同じ出願の ae 行を crrspnd_num で引いて名前を補う
      ii 行 → inventors
      pp 行 → priorities
      ds 行 → applications.designated_states
      na 行 → applications.parent_application_number / is_divisional

## 副産物: 分割出願が埋まる

`na` 行（`abna_newapp_app_num`、実測12,378件で100%充足）は
`applications.parent_application_number` と `is_divisional` の供給元。
どちらも列だけ宣言して **ずっと NULL** だった項目。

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
