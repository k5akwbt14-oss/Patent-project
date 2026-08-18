# 特許情報標準データ → 正規化マスタ 対応表（設計提案）

作成: 2026-08-14 / 対象: `E:\patent-master\raw\standard_data\【出願マスタ・出願マスタ（20260228版）】\Daily_Update_To_20260228\*.tar.gz`（15本・192 TSV）

**入力**: `data/inventory/standard_data_map.csv`（列名の実測）、`data/inventory/standard_data_verify.csv`（行数の実測）、`src/patentpipe/schema.py`（14テーブル定義）。

**仕様書の根拠**: `E:\patent-master\raw\specs\03_特許情報標準データ仕様書_2025.3.24\特許情報標準データ_仕様書（2025.3.24版）\`
- 第3章（別添3.3）ファイル仕様書_1.13版.xlsx — **全192ファイルの列ごとの論理名（日本語）・主キー・コード表INDEXが載っている。本レポートの列対応はすべてこれで裏取りした**
- 第4章 コード表: 4-01出願マスタ（特実）／4-03申請人登録マスタ／4-05登録マスタ／4-06サーチマスタ／4-07引用文献マスタ／4-18共有データベース（審判）の各PDF（1.13版）
- 実データの覗き見: 03／05／08／17 の各tar.gzから先頭数行を `tar_reader.iter_rows`（QUOTE_NONE強制）で取得。例値は本文に記載

---

## 0. 横断的な前提と罠（全テーブル共通）

### 0-1. キー体系が3系統ある
| 系統 | tar | キー | 例（実測） |
|---|---|---|---|
| 出願マスタ系 | 01 | `law_cd`(1桁) + `app_num`(10桁=西暦4+連番6) | law_cd=1, app_num=2000005267 |
| 登録マスタ系 | 05 | `law_cd` + `reg_num`(7桁) + `split_num`(31桁) が主キー。**`app_num` も全ファイルに併記**されるので出願番号で繋げる | reg_num=1240180, app_num=1980022560 |
| サーチ/引用系 | 06/07/08 | `isn`(10桁) + `app_num`＝**「四法コード1桁＋出願番号10桁」の連結**（仕様書 別添3.3 シート137・192の備考に明記） | app_num='12000005267' → 特許・2000005267 |

正規化キー `application_number` に落とすとき、07/08 は**先頭1桁を law_cd に分離**する変換が必須。06 は出願番号ですらなく `doc_key_num`（文献キー番号、コード08010）なので後述の別扱い。

### 0-2. g / gr 構造と「記事ID」
01 の `*_g_*` は 1出願=1行、`*_gr_*` は繰返グループ。**gr の1行は `article_id`（記事ID、コード01840）が示す記事の列だけが埋まり、他の記事の列は空**。4-01のコード01840で確認した記事IDの主なもの:

| article_id | 記事 | 使うテーブル |
|---|---|---|
| `aa` | 出願人・代理人記事 | applicants / agents |
| `ae` | 住所・氏名記事（出願人・代理人の名前の実体） | applicants / agents |
| `ii` | 発明者記事 | inventors |
| `de` | 考案者記事（実用のみ） | inventors |
| `pp` | パリ条約に基づく優先権記事 | priorities |
| `ip` | 国内優先権記事 | priorities |
| `ap` | 審判記事（西暦審判番号） | appeals へのリンク |
| `ui`/`ri` | 公開・公表IPC／登録IPC | classifications |
| `uf`/`rf` | 公開・公表FI／登録FI | classifications |
| `ds` | 指定国属性記事 | applications.designated_states |
| `na`/`li`/`pa` | 新出願／後の国内優先権／原出願 | applications 系 |

読み込み時は article_id でフィルタしてから列を拾う（全列を舐めると 377M行×55列を無駄に読む）。

### 0-3. 削除・差分の意味論
- 01系: `*_delete_flg` が "Y" の場合「該当記事の情報は空白又は0となる」（別添3.3 各シート備考）。**行ごと消えるのではなく中身が空になる**
- 05系: 先頭列 `processing_type`（コード05330）= 0:追加／更新, 1:削除
- 17系: 先頭列 `skbt_flg`（識別フラグ、コード18380）が同役割
- diff-upsert の勝ち負けは `*_update_dttm` / `mstr_updt_year_month_day` / `kusn_ntz_bat`（更新日時）で判定できる

### 0-4. 日付・数値
日付はすべて `YYYYMMDD` の8桁文字列（未設定は空 or 0埋め）。`pl.Date` への変換で `00000000` を null に落とす処理が要る。17 の `kusn_ntz_bat` は14桁（日時）。

### 0-5. ★最大の罠: 01 の IPC/FI は 2020年1月以降 付与停止
別添3.3 シート006/007 の備考に明記: 「公開・公表IPC記事 … **2020年1月以降、付与停止**」「登録IPC記事 … 2020年1月以降、基本的に付与停止（2023年5月までは審判由来の付与あり）」。
→ **2020年以降の分類は 07（サーチマスタ）と 06（送付済IPC）で取るしかない。** classifications の coverage 設計に直結する（schema.py の coverage は現状 std:07 を含めており方向は正しい）。

### 0-6. 列名の見かけに騙されない実例
- `08/upd_intnl_citation_doc_mstr*.tsv` — `intnl_` だが中身は**国内**審査官引用（既知・仕様書の論理名も「国内引用文献マスタ」）
- `pmjb_gr` の `jbuf_fi_*` / `jbrf_fi_*` — 列名は FI だが、別添3.3の備考は各要素を「公開公表ＩＰＣの『セクション』」等と説明する。展開記号・分冊識別・ファセットを持つのは FI なので**実体は FI（IPC互換部分＋FI固有要素）**と解釈するのが自然。ただし `jbui_pub_ipc`（IPC本体36桁）との重複格納の可能性があるため、連結ロジック確定前に**実データで `jbui_pub_ipc` と `jbuf_*` 連結値を数百件突合すること（要確認）**
- `05/upd_trnsfr_rcpt_info_p.tsv`（移転受付情報）— **後述の通りほぼ空**。transfers の主供給源にはならない

---

## 1. applications（1出願=1行）

### 供給ファイル（law_cd=1/2 とも同構造）
| 役割 | 特許 | 実用 | 行数（verify） |
|---|---|---|---|
| 背骨（出願日・公開・登録・最終処分） | `01/upd_pmac_g_app_case.tsv` | `01/upd_umac_g_app_case.tsv` | 16,003,844 / 4,329,306 |
| ステータス（審査種別・最終処分日） | `01/upd_pmcs_g_case_stat.tsv` | `01/upd_umcs_g_case_stat.tsv` | 16,003,844 / 4,329,306 |
| 出願人発書誌（名称・請求項数・原出願） | `01/upd_pmab_g_appl_case_biblog.tsv` | `01/upd_umab_g_appl_case_biblog.tsv` | 16,003,843 / 4,329,306 |
| 庁発書誌（担当官） | `01/upd_pmjb_g_jpo_case_biblog.tsv` | `01/upd_umjb_g_jpo_case_biblog.tsv` | 16,003,766 / 4,329,306 |
| 公告番号（旧法） | `01/upd_pmoa_g_old_app_case.tsv` | `01/upd_umoa_g_old_app_case.tsv` | 13,275,877 / 4,271,109 |

すべて 1出願=1行。join キーは `(law_cd, app_num)`。行数がわずかに揃わない（pmac 16,003,844 vs pmab 16,003,843 vs pmjb 16,003,766）ので **left join（pmac が親）**にする。

### 列対応
| schema列 | 供給元列 | 備考 |
|---|---|---|
| law_cd | `law_cd` | 1=特許/2=実用（コード01290） |
| application_number | `app_num` | 10桁=西暦4+連番6。正規化ルールは既存に合わせる |
| application_year | 導出 | `acai_app_dt` 先頭4桁を正とし、空なら `app_num` 先頭4桁 |
| application_date | `acai_app_dt`（pmac） | |
| publication_number | `acup_pub_num`（pmac、公開番号 コード01340） | ★PCT経由の案件は公開番号が無く `actp_trnsl_pub_num`（公表番号）に入る。両方拾って優先順位 公開＞公表 にするか、列追加するか要判断 |
| publication_date | `acup_pub_dt`（同上、公表は `actp_trnsl_pub_dt`） | |
| registration_number | `acrg_reg_num`（pmac） | |
| registration_date | `acrg_reg_dt` | 設定登録日。公報発行日は別列 `acrb_reg_bul_publish_dt`（混同禁止・schema docの注記と整合） |
| invention_title | `abin_invent_title`（pmab_g） | ★実用は列名が違う: `abdn_device_title`（考案の名称、umab_g） |
| kind_of_application | `acai_app_typ_1`〜`_5`（pmac、コード01360: 01=通常/04=分割/05=変更/07=実用基礎…） | ★5枠ある繰返。第1枠を代表にし、全枠は別途保持を推奨 |
| claim_count | `abcn_app_claim_cnt`（pmab_g） | |
| claim_count_registered | `abcn_reg_claim_cnt`（pmab_g） | 公告時は `abcn_exam_pub_claim_cnt` |
| parent_application_number | `abpa_parent_app_num`（pmab_g） | `abpa_parent_app_law_cd` も保持しないと法跨ぎ変更（実→特）で壊れる |
| is_divisional | `abpa_parent_app_typ` = '04'（原出願種別、コード01100: 04=分割） | 出願種別 `acai_app_typ_*`='04' とどちらを正にするか要確認（両方 04=分割。原出願記事がある方が確実） |
| final_disposition | `acld_final_dspst_typ`（pmac、コード01270） | A01=登録/A02=拒絶/A04=取下/A05=放棄/A09=未審査請求みなし取下/A11=国内優先みなし取下 等。**登録率はこれで出せる** |
| final_disposition_date | `acld_final_dspst_dt`（pmac） | pmcs の `cscs_final_dspst_dt` と二重供給。仕様上どちらも「最終処分日」— 差異の有無は取込時に突合（要確認）。schema doc の「査定発送日」という説明は正確には「最終処分日」なので直したい |
| kind_of_examination | `cscs_exam_typ`（pmcs、コード01470） | |
| request_for_examination_number | **見つからない** | 構造化列は存在しない。審査請求の事実は `cscs_exam_claim_cnt`（審査請求数）と、`pmap_g_app_doc` の中間書類コード（01640）＝審査請求書の受付日から**日付として**導出可能。「番号」をやめ「審査請求日」に設計変更することを提案 |
| examiner_code | `jboi_staff_id`（pmjb_g、担当官IDコード01440） | 論理名は「担当官」。審査官と限らない点に注意（内部処理限定の方針と整合） |
| designated_states | `abds_design_state_cd`（**pmab_gr**、article_id='ds' の繰返） | ここだけ gr 由来。List化して格納 |

### 罠
- 最終処分コード01270には「現在は付与されない」旧コードが多数（A08/A12/A21/A31…）。集計時は登録=A01、拒絶=A02、みなし取下=A09/A11/A13 のグルーピング表を持つ
- 公告番号（旧法時代の審査公告）は pmoa の `oaep_exam_pub_num`。1990年代以前の分析には必要

---

## 2. applicants（1出願×1出願人）

### 供給ファイル
- `01/upd_pmab_gr_appl_case_biblog.tsv`（377,038,283行・30.5GB）＋ `01/upd_umab_gr_appl_case_biblog.tsv`（18,592,981行）
- 補助: `01/upd_abc_cd_info.tsv`（ABC情報、45,452行）— コード付き出願人の定型住所・氏名

### 取り方（重要）
1. article_id='aa'（出願人・代理人記事）かつ **`abaa_appl_atty_class`='1'**（出願人代理人識別、コード01370: 1=出願人/2=代理人）で絞る
2. **名前は 'aa' 行には無い。** article_id='ae'（住所・氏名記事）の `abae_appl_atty_name`/`abae_appl_atty_addr` を、**対応番号 `abaa_crrspnd_num` = `abae_crrspnd_num`（コード01600）で突合**して得る
3. ID保持者（`abaa_appl_atty_id` あり）は 03 の申請人登録マスタからも名称が引ける

| schema列 | 供給元列 | 備考 |
|---|---|---|
| application_number / law_cd | `app_num` / `law_cd` | |
| seq | `repeat_num`（'aa'行内） | 'ae' 行の repeat_num とは独立採番の可能性 → 対応番号で繋ぐのが正、repeat_num の一致に依存しない（要確認） |
| applicant_id | `abaa_appl_atty_id`（コード01520） | 古い出願ほど欠ける（既知: SGML期50.5%） |
| applicant_name | `abae_appl_atty_name`（'ae'行） | ★'ae'記事が全出願人に存在するかは未検証（**要確認**: コード保持者は省略され ABC情報/03マスタ参照になっている可能性）。フォールバック順: ae → abc_cd_info(appl_atty_cd+change_num) → 03 appl_reg_info |
| applicant_name_norm | 導出 | |
| is_representative | `abaa_rep_appl_id`（代表出願人識別、コード01610） | |
| profile/source | 'std:01' 固定 | |

### 罠
- **'aa' 行は出願人と代理人が同居**。class 未フィルタで数えると共同出願人数が壊れる
- 03 マスタの名称は「現在名」。**出願当時の名称は ae 記事／ABC情報側**。社名変更を跨ぐ時系列分析では ae を優先しないと過去が現在名で上書きされる
- `abaa_change_num`（変更番号）があるので同一出願人の名称変更履歴が同一出願内に複数行あり得る → (seq) 一意にする際は最新 change_num を採る（要確認）

---

## 3. applicant_master（1申請人=1行）

### 供給ファイル
- `03/upd_appl_reg_info.tsv`（1,544,185行）
- `03/upd_under_integ_appl_info_mgt.tsv`（28,785行）— 統合の逆引き（統合先→被統合コード）
- 補助: `01/upd_sinseinin.tsv`（1,543,983行）— 国コード・都道府県コード・個法官識別・抹消理由マーク・統合申請人コード（別添3.3 シート033）

| schema列 | 供給元列 | 備考 |
|---|---|---|
| applicant_id | `appl_cd` | |
| applicant_name | `appl_name` | 実測例: `000000022 赤井電機株式会社` |
| applicant_kana | `appl_cana_name` | |
| applicant_addr | `appl_addr` | ★実測では**市区まで**しか入らない（例「東京都渋谷区」「岐阜県大垣市」）。名寄せの住所突合は市区レベルと割り切る |
| applicant_postcode | `appl_postcode` | |
| applicant_name_en | `wes_join_name` | ★実測で `wes_join_addr` に**リテラル文字列「（省略）」**が入る行が多数。「（省略）」を null 扱いにする正規化が必須 |
| integrated_applicant_id | `integ_appl_cd` | under_integ… と対で使う。実測例: 伊藤忠商事(000000147)←391053571 等3コード統合 |
| corporate_number | **見つからない** | 標準データに法人番号は無い。国税庁法人番号APIで外部突合（既定方針どおり） |

罠: `data_id_cd` は固定値 520010（コード03010）で情報量ゼロ。`dbl_reg_integ_mgt_srl_num`（二重登録統合管理通番）>0 は二重登録が統合された印なので名寄せの信頼度フラグに使える。01 の `sinseinin.tsv` は**四法共通の属性補完**（抹消理由マーク=倒産・抹消検知の種）として applicant_master に left join する価値がある。

---

## 4. agents（1出願×1代理人）

### 供給ファイル（2段階ある）
- 出願・審査段階: `01/upd_pmab_gr_appl_case_biblog.tsv` article_id='aa' かつ `abaa_appl_atty_class`='2'（＋'ae' 行の名前、applicants と同じ突合）
- 登録段階: `05/upd_atty_art_p.tsv`（11,517,871行）／`05/upd_atty_art_u.tsv`（390,201行）

| schema列 | 供給元列（01系） | 供給元列（05系） |
|---|---|---|
| application_number | `app_num` | `app_num`（reg_num も保持推奨） |
| seq | `repeat_num` | `rec_num` |
| agent_id | `abaa_appl_atty_id` | `atty_appl_id`（コード05150） |
| agent_name | `abae_appl_atty_name`（'ae'行） | `atty_name`（直接入っている） |
| agent_kind | `abaa_atty_typ_cd`（コード01630）＋`abaa_atty_qualify_cd`（資格、01620） | `atty_typ`（コード05170） |

罠: 05系は `pe_num`（順序番号）で履歴を持つ。source 列で 'std:01'/'std:05' を区別しておけば重複しても追える。`atty_name_len` はレングス列なので捨ててよい。

---

## 5. classifications（1出願×1分類）

### 供給ファイル
| scheme/kind | ファイル | 行数 | 期間 |
|---|---|---|---|
| ipc・unexamined | `01/upd_pmjb_gr_jpo_case_biblog.tsv` article_id='ui' `jbui_pub_ipc`（36桁、コード01130） | gr全体 122,854,614 | 〜2020-01 で停止 |
| ipc・registered | 同 article_id='ri' `jbri_reg_ipc` | 〃 | 〜2020-01（審判由来は2023-05まで） |
| fi・unexamined | 同 article_id='uf' `jbuf_fi_*`（セクション〜サブグループ＋展開記号+分冊識別+ファセットを連結） | 〃 | 〜2020-01 |
| fi・registered | 同 article_id='rf' `jbrf_fi_*` | 〃 | 〜2020-01 |
| ipc・search | `07/upd_search_mstr_search_ipc.tsv` `ipc` | 99,593,325 | 現行 |
| fterm・search | `07/upd_search_mstr_f_term.tsv` `f_term` | 374,104,373 | 現行 |
| fterm(テーマ)・search | `07/upd_search_mstr_theme.tsv` `theme` | 52,716,757 | 現行 |
| facet・search | `07/upd_search_mstr_facet.tsv` `facet` | 99,593,325 | 現行 |
| ipc・公報発行時 | `06/upd_dsptch_fin_ipc.tsv` `ipc` | 61,915,299 | 現行（送付済IPC＝IPCマスタ） |

### join キー
- 01系: `(law_cd, app_num)` + article_id
- 07系: `isn` → `07/upd_search_mstr.tsv`（21,639,755行）の `app_num`（**四法1桁+出願番号10桁**）で出願へ。`isn` 単独では出願に届かない
- 06系: **`doc_key_num`（文献キー番号、コード08010）でキーが「文献」**。出願番号が無いので、公開番号/公告番号→出願番号の対応（applications の `acup_pub_num` 等）または search_mstr の `rep_doc_num_pub_exam_pub_num` を橋にする。**08010の番号構成を4-08ＩＰＣマスタPDFで確認してから設計（要確認）**

| schema列 | 対応 |
|---|---|
| scheme | 供給元で固定（ipc/fi/fterm/facet） |
| code | 上記の分類列。IPC分解格納（01のFI）は連結して1本の文字列へ |
| kind | 'ui'→unexamined / 'ri'→registered / 07→search / 06→published（kind の語彙追加を提案） |
| is_primary | 01系: `jbui_seq_num`=1 を筆頭とみなす（コード01390、**要確認**: 筆頭フラグそのものは無い）。06: `first_class_flg`（第1分類フラグ、コード08030）が**明示的にある** |
| version | 01: `jbui_ver_num`（版コード01710）。07 検索IPC: **`ipc` の先頭に版コードが含まれる**（別添3.3 シート139 備考「検索ＩＰＣの『版コード〜サブグループ』」）★剥がしてから code に入れる |

### 罠
- **0-5 の付与停止**により、時系列で scheme=ipc を単純カウントすると 2020 年で崖ができる。coverage を kind 別に持つこと
- Fターム `f_term` はテーマ5桁+ターム。theme ファイルと重複するのでテーマ集計はどちらか一方で
- `search_mstr` の `doc_typ`（資料型、コード06050）で公開系/公告系文献を区別してから使う

---

## 6. progress_events（1出願×1イベント）

### 供給ファイル
- 出願・審査段階: `01/upd_pmap_g_app_doc.tsv`（**124,874,738行・21.6GB**）／`01/upd_umap_g_app_doc.tsv`（25,554,170行）
  - 1行に3記事が同居（article_id）: `apad`=申請書類（受付）／`apdd`=発送書類／`apjd`=庁内書類
- 登録段階: `05/upd_prog_info_div_p.tsv`（**73,878,407行**）／`05/upd_prog_info_div_u.tsv`（3,283,432行）

| schema列 | 01系（apad/apdd） | 05系 |
|---|---|---|
| event_date | 受付: `apad_rcpt_dt`（差出は `apad_submit_dt`）／発送: `apdd_dsptch_dt`（起案は `apdd_draft_dt`） | `rcpt_pymnt_dsptch_ymd`（受付又は納付又は発送年月日） |
| event_code | `apad_intrmd_doc_cd` / `apdd_intrmd_doc_cd`（中間書類コード、**コード01640**） | `reg_intrmd_cd`（登録中間コード、**コード05200・別紙59頁**） |
| direction | article_id='ad'系→accept、'dd'系→dispatch（'jd' 庁内は internal を追加提案） | 05200 の各コードに「受付／発送／納付」属性が別紙に明記されているのでコード表から引く |
| document_number | `apad_rcpt_num`（受付番号）/ `apdd_dsptch_doc_num`（発送書類番号） | `rcpt_num_common_use`（受付番号（共用）） |

### 罠
- **主キー不足**: 現行PK `(law_cd, application_number, event_date, event_code, direction)` は同日同コード複数書類（例: 意見書と手続補正書の同日提出、同種書類の再提出）で衝突し得る。**document_number（または storing_seq_num）を PK に足すことを提案**
- 拒絶理由通知は `apdd_rjct_reason_art_cd`（拒絶理由条文コード）が発送記事に付く。拒絶理由分析の種として列を残す価値あり
- 05 の prog_info_div_p には**移転申請の受付イベントも入る**（→ transfers 参照）
- 件数が全ファイル中最大級。取り込みは中間コードのホワイトリスト（審査請求書・拒絶理由通知・意見書・補正書・査定 等）で絞る運用から始めるのが現実的

---

## 7. right_persons（1登録×1権利者）

### 供給ファイル
- `05/upd_right_person_art_p.tsv`（7,424,976行）／`05/upd_right_person_art_u.tsv`（1,569,942行）
- 補助: `05/upd_mgt_info_p.tsv`（6,838,210行）— 権利の生死（抹消識別・消滅日）

| schema列 | 供給元列 | 備考 |
|---|---|---|
| registration_number | `reg_num` | `split_num`（分割番号31桁）も保持しないと分割移転後の権利を潰す |
| application_number | `app_num` | |
| seq | `rec_num`（レコード番号） | |
| right_person_id | `right_person_appl_id`（権利者申請人ＩＤ、コード05150） | 申請人コードと同じ体系 → applicant_master に繋がる |
| right_person_name | `right_person_name` | `*_len` 列は捨てる |
| share | **直接列は見つからない** | `mgt_info_p.share_rate`（持分の割合、コード05340）は「国と国以外の共有」の案件単位の値で、権利者ごとの持分ではない。権利者単位の持分は標準データに無いと判断（要確認: 05200の持分移転イベントから推定は可能） |

### 罠（重要）
- **`pe_num`（ＰＥ番号、コード05360=順序番号）は履歴の世代**。同一 reg_num に複数 pe_num の権利者行が積まれる。「現在の持ち主」= 各 reg_num の**最大 pe_num 世代**、という仮説を取り込み前に数十件（移転実績のある登録番号）で検証すること（**要確認**）。ここを誤ると「移転前の持ち主が現在の持ち主」に見える
- 権利の生死は mgt_info_p の `right_ersr_id`（抹消識別、コード05310: 00=生存/01=年金不納/02=存続期間満了/03=放棄/04=無効審判確定…）と `right_disppr_year_month_day`（消滅日）。**存続中フィルタに必須**なので right_persons と同時に取り込み、applications 側に持たせる列追加も検討

---

## 8. transfers（1移転=1行）— ★設計変更が必要

### 実測に基づく結論
schema.py が想定していた `05/upd_trnsfr_rcpt_info_p.tsv`（移転受付情報）は**特許でわずか5,079行**、しかも先頭8行の実測で `trnsfr_rcpt_info`（全半角48桁の自由記述）が**すべて空**だった（reg_num=1240180 ほか、mu_num=000 のみ）。これは欄外情報の残骸であり、**移転追跡の主供給源にならない**。

### 提案する構成
1. **移転イベントの検出**: `05/upd_prog_info_div_p.tsv` の `reg_intrmd_cd`（コード05200 別紙1）
   - `Ｒ３１３１１１` 本権移転登録申請書（相続・合併）→ transfer_kind='general'（一般承継）
   - `Ｒ３１３１１３` 本権移転登録申請書（譲渡）→ 'specific'（特定承継）
   - `Ｒ３１３１１４`〜`Ｒ３１３１２２`（共有・持分系）、`Ｒ３１３１９９`（種別不明の本権移転）
   - transfer_date ← `rcpt_pymnt_dsptch_ymd`（受付日）
   - ※専用実施権移転（Ｒ３１４２＊）・質権移転（Ｒ３１４３＊）は権利者が変わらないので対象外
2. **from/to の復元**: 標準データに「誰から誰へ」の構造化列は**見つからない**。`right_person_art_p` の pe_num 世代差分（イベント受付日を挟んだ前後の権利者集合の差）で from/to を再構成する。**世代とイベントの対応付けは要検証（要確認）** — pe_num がイベント単位で増えるのか、原簿更新単位なのかで精度が変わる
3. 出願段階の譲渡フラグ `abrt_right_trf`（pmab_g、コード01850: 1=権利譲渡あり）は「あり/なし」しか無いが、検出の網羅性チェックに使える

| schema列 | 対応 |
|---|---|
| registration_number / application_number | prog_info_div_p の `reg_num` / `app_num` |
| transfer_date | `rcpt_pymnt_dsptch_ymd` |
| transfer_kind | `reg_intrmd_cd` → コード05200のグルーピング表で変換 |
| from_person_id / from_person_name | **見つからない（直接列なし）** — right_person_art_p 世代差分から導出（要確認） |
| to_person_id / to_person_name | 同上 |

罠: 移転申請には却下・取下もあり得る。受付イベントだけで「移転成立」と断定せず、権利者記事の実変化と突合して成立分だけを transfers に入れる。

---

## 9. citations（1引用ペア=1行）

### 供給ファイル
- 主: `08/upd_intnl_citation_doc_mstr_data.tsv`（**71,841,134行**）
- 親: `08/upd_intnl_citation_doc_mstr.tsv`（19,732,818行、= app_num×citation_typ×draft_dt のヘッダ＋del_flg）
- 非特許の書誌: `08/upd_non_p_bib.tsv`（2,539,241行、isn+reg_srl_num キー）、`08/upd_intnl_citation_doc_det_mstr.tsv`（12,689,073行、関連箇所・カテゴリ・請求項）

### 実測例
`{'isn': '0000000040', 'app_num': '12000005267', 'citation_typ': '19', 'draft_dt': '20001122', 'reg_srl_num': 'EX2000010000201', 'doc_num': 'JPA 403253776'}`
→ 特許(1)・出願2000-005267 の拒絶理由(19)で JP公開公報 平成(4)03-253776 を引用。

| schema列 | 供給元列 | 備考 |
|---|---|---|
| law_cd + application_number | `app_num` 先頭1桁 + 残り10桁 | 別添3.3 シート192 備考「四法＋出願番号」で裏取り済み |
| cited_doc_number | `doc_num`（コード07020） | 「JPA 403253776」「JPU1403116776」形式 = 国+種別+元号コード1桁+年2桁+番号。**元号コードを西暦へ正規化するルータが必要**（4-01 コード01380 の注記: 2020-01-01 以降は令和） |
| citation_type | `citation_typ`（コード07010） | 19=拒絶理由/22=拒絶査定/31=特許査定時参考/07-09=異議/77-79=無効審判/93=前置報告/R2=審査官引用/R1=出願人提示/R0=SR提示… schema の「審査官/出願人」区別は 07010 のグルーピングで表現（R1・80番台の一部が出願人系） |
| cited_kind | 導出 | doc_num 先頭 `JPA/JPB/JPU` 等→patent、`JPN*`/CS番号→non_patent。non_p_bib に (isn, reg_srl_num) が載っていれば non_patent、が確実（要確認: 両判定の一致率を実測） |
| drafted_date | `draft_dt` | |

罠: citation_typ には国際段階（41-47）や商標異議も混ざる。特実スコープでは law フィルタ（app_num 先頭桁 1/2）が必須。`del_flg` は親 mstr 側で判定。

---

## 10. appeals（1審判=1行）

### 供給ファイル（17 = 共有データベース（審判））
- 主: `17/upd_snpn_zkn.tsv`（審判事件、1,150,951行）
- 補助: `17/upd_snkt.tsv`（審決、679,610行: 確定ステータス18180）、`17/upd_snpn_tuzsy.tsv`（審判当事者、3,956,175行: **`snsinn_cd`=申請人コード** → 無効審判を誰が請求したかが取れる）、`17/upd_ig_mustt.tsv`（異議申立、109,023行）
- 逆リンク: `01/upd_pmac_gr_app_case_repeat_data.tsv`（787,361行、article_id='ap' の `acap_appeal_num` 西暦審判番号）

### 実測例
`{'snpn_bngu': '1967007228', 'sytgn_bngu': '1965026812', 'ynpu_kbn': '1', 'turk_bngu': '1144900', 'snpn_sybt': '80', 'snpn_sikyu_dt': '19671018', 'snpn_zkn_sisyu_sybn_cd': '01', 'sisyu_sybn_kkti_dt': '19821218'}`
→ 特許・出願1965-026812 の査定不服審判(80)、請求成立(01)。

| schema列 | 供給元列 | 備考 |
|---|---|---|
| appeal_number | `snpn_bngu`（10桁、コード18440） | |
| law_cd | `ynpu_kbn`（四法区分、コード18120） | 実測で 1/2/4 を確認。特実スコープは 1/2 でフィルタ |
| application_number | `sytgn_bngu`（＋`sytgn_bngu_kbn` 出願番号区分18060） | 登録番号 `turk_bngu` も入る行あり |
| appeal_type | `snpn_sybt`（審判種別区分、コード18170） | 80=査定不服/11x=全部無効/12x=一部無効/41=訂正/65x=異議…★Ｃ３で**末尾スペース**の定義（'８０△'）。TSVでは '80' で来るので trim 前提の突合に |
| request_date | `snpn_sikyu_dt` | |
| result | `snpn_zkn_sisyu_sybn_cd`（審判事件終了ステータス、コード18160） | 01=請求成立/02=不成立/03=一部成立/07=前置登録査定/09=請求取下… |
| result_date | `sisyu_sybn_kkti_dt`（最終処分確定日） | |

罠: **17 の列名は母音を落としたローマ字略記**（snpn=審判, sytgn=出願, sisyu_sybn=最終処分, kusn_ntz=更新日時）で推測が効かない。必ず別添3.3 シート201〜247 の対応表で読み替えること（本表はシート201/232/234 で裏取り済み）。当事者ファイル（snpn_tuzsy: 当事者種別18210 + snsinn_cd）は「企業Aが企業Bの特許に無効審判を請求」という**攻守関係の一次資料**なので、appeals 本体に請求人 applicant_id を持たせる列追加を提案。

---

## 11. inventors（1出願×1発明者）

- 供給: `01/upd_pmab_gr_appl_case_biblog.tsv` article_id='ii' → `abii_inventor_name`/`abii_inventor_addr`
- 実用は article_id='de'（考案者記事）→ `abde_device_creator_name`/`abde_device_creator_addr`（umab_gr）
- seq ← `repeat_num`

罠: 発明者に ID は無い（同姓同名は住所併用でも完全には切れない）。列名が特実で違うだけで意味は同じなので、ローダで inventor_name に寄せる。

## 12. priorities（1出願×1優先権）

供給: `01/upd_pmab_gr_appl_case_biblog.tsv`（umab_gr も同様）

| priority_kind | article_id | 列 |
|---|---|---|
| paris | 'pp' | `abpp_pri_app_num`（番号・コード01810）/ `abpp_pri_claim_dt`（優先日）/ `abpp_pri_cntry_cd`（国、01200） |
| internal（国内優先） | 'ip' | `abip_intnl_pri_app_num`＋`abip_intnl_pri_law_cd` / `abip_claim_dt` / （PCT経由の基礎は `abip_intl_app_num`） |
| international | — | **単独の記事は見つからない**。PCT出願自体は applications 側 `acia_intl_app_num`（国際出願番号）で表現される。kind='international' は「abip_intl_app_num が埋まっている ip 行」または acia 由来とするか、paris/internal の2値に整理するか要判断（要確認） |

補助: 'li'（後の国内優先権記事）= この出願を基礎に後の出願が優先権主張した逆リンク（`abli_later_pri_app_num`）。「基礎出願→後続出願」の系譜が順方向で取れるので、分割系譜（abpa/abna）と合わせて出願ファミリー構築に使える。

罠: priority_country は paris のみ。internal は国内なので 'JP' 固定で埋めるか null か、ローダ規約を決める。

## 13. fulltext（1公報=1行）

**標準データ（01〜17）には本文・請求項は入っていない。** 供給元は既存の本文データ（2016-05〜2020-04）のみで、本調査範囲では追加供給なし＝**全列 見つからない（対象外）**。標準データから貢献できるのは publication_number→application_number の対応表（applications 経由）だけ。

## 14. houjin（1法人=1行）

**標準データに法人番号は存在しない**（03 の全10列を確認済み）。国税庁法人番号データ（外部）で構築し、applicant_master.corporate_number への突合に使う。標準データ側の突合キーは `appl_name`＋`appl_addr`（市区レベル）＋カナ。

---

## 15. 取り込み順の提案（価値/行数コスト順）

行数は `standard_data_verify.csv` の実測。「価値」は企業単位の特許分析（件数推移・IPC構成・登録率・移転・引用・審判）への寄与で判断した。

| 順 | 対象 | 行数 | 費用対効果の理由 |
|---|---|---|---|
| 1 | `03/upd_appl_reg_info.tsv` ほか03全部 + `01/upd_sinseinin.tsv` | 1.5M+0.03M+1.5M | **最小コストで名寄せの根幹**（applicant_master）。全テーブルの ID 解決が先に立つ |
| 2 | `01/upd_pmac_g_app_case.tsv`・`pmcs`・`pmab_g`・`pmjb_g`（＋um版4本） | 16.0M×4＋4.3M×4 | applications の背骨。1行=1出願で処理も軽い。登録率・出願推移がここだけで出る |
| 3 | `01/upd_pmab_gr_appl_case_biblog.tsv`（＋umab_gr） | **377.0M / 18.6M** | applicants/inventors/priorities/designated_states を1回の通し読みで全部拾える（gz は巻き戻せないので**1パスで article_id 別に振り分ける**設計に）。最重量だが企業×出願の紐付けはこれ無しに始まらない |
| 4 | `05/upd_right_person_art_p.tsv`＋`mgt_info_p`（＋u版） | 7.4M+6.8M | 現在の権利者と権利の生死。移転分析の前提。行数のわりに価値が大きい |
| 5 | `08/upd_intnl_citation_doc_mstr_data.tsv`＋`non_p_bib`＋`intnl_citation_doc_mstr` | 71.8M+2.5M+19.7M | citations。引用マトリクスは本プロジェクトの中心指標 |
| 6 | `17/upd_snpn_zkn.tsv`＋`snkt`＋`snpn_tuzsy` | 1.2M+0.7M+4.0M | appeals。小さくて攻守関係（無効審判の請求人）まで取れる。費用対効果は最上位級 |
| 7 | `05/upd_prog_info_div_p.tsv`（移転コードのみ先行抽出） | 73.9M（うち移転関連はごく一部） | transfers のイベント源。**全行入れず reg_intrmd_cd の R3131* だけ先に抜く**二段構え |
| 8 | `01/upd_pmjb_gr_jpo_case_biblog.tsv`（＋umjb_gr） | 122.9M / 10.6M | classifications の 〜2019 分（IPC/FI）。IPC構成比の過去分に必要 |
| 9 | `07/upd_search_mstr.tsv`→`search_mstr_search_ipc`→`f_term` | 21.6M→99.6M→374.1M | classifications の現行分。f_term 374M は最後（Fターム指標を作る段になってから） |
| 10 | `06/upd_dsptch_fin_ipc.tsv` | 61.9M | 2020年以降の公報IPCの穴埋め。doc_key_num の橋渡し設計（要確認）が済んでから |
| 11 | `01/upd_pmap_g_app_doc.tsv`＋`umap`、`05/upd_atty_art_p` | 124.9M+25.6M、11.5M | progress_events / agents。指標（審査ラグ・事務所分析）を作る段まで後回し可 |
| 対象外（今回） | 02（意商案件）、05 の `*_d/_t/_hague`、09/10（意匠公知資料）、11（意匠引用）、12（商標基本）、13/14/16（ハーグ・マドプロ・国際意匠）、17 の商標系行 | — | 意匠=03系・商標=04系を足す日が来たら、01/05/17 と同型なのでローダはそのまま流用できる（yonpo_code/law_cd フィルタを開けるだけ）。02 の `jiken_c_t/_d` は列名がローマ字読みの日本語（shutugan_no 等）で体系が違う点だけ注意 |

### 実装上の一言
- tar 1本は**1回の通し読みで必要メンバー全部**（`tar_reader.iter_selected`）。特に 01.tar.gz は pmab_gr(30.5GB)・pmap(21.6GB)・pmjb_gr(10.7GB) が同居しており、別々に開くと同じ 60GB を何度も解凍することになる
- 全ファイル ragged=0（verify 実測）なので列ズレの心配は当面ないが、QUOTE_NONE 必須（non_p_bib で16%消えた実測既知）は 08 に限らず全ファイルに適用する

---

## 16. 要確認リスト（取り込み前に必ず潰す）

| # | 要確認事項 | 決着方法 |
|---|---|---|
| 1 | applicants: 'ae'（住所・氏名記事）が**全**出願人に存在するか、ID保持者では省略されるか | pmab_gr を数千件サンプルし、'aa'行の crrspnd_num に対する 'ae'行の被覆率を実測 |
| 2 | right_persons: `pe_num` の世代意味論（最大値=現在か） | 移転実績が既知の登録番号（prog_info_div_p の R31311* がある reg_num）で権利者行の並びを目視 |
| 3 | transfers: pe_num 世代と移転イベントの1:1対応 | 同上のサンプルで受付日と `right_psn_art_upd_ymd` の対応を確認 |
| 4 | classifications: `jbuf_*`（FI記事）と `jbui_pub_ipc`（IPC）の内容重複の有無 | pmjb_gr 数百件で連結値を突合 |
| 5 | classifications: 06 `doc_key_num`（コード08010）の構成と出願への橋 | 4-08ＩＰＣマスタ_1.13版.pdf のコード08010 を読む＋06 先頭行の実測 |
| 6 | applications: `acld_final_dspst_dt`（pmac）と `cscs_final_dspst_dt`（pmcs）の一致率 | 取込時に両方保持して突合レポートを出す |
| 7 | citations: doc_num 先頭種別と non_p_bib 存在判定の一致率（cited_kind の決め方） | 08 を1パスで数えるだけ |
| 8 | priorities: kind='international' の定義（abip_intl_app_num 行 vs applications.acia 由来） | 設計判断。ip 行のうち intl_app_num 充足率を実測してから決める |
| 9 | progress_events: PK に document_number（or storing_seq_num）を足すスキーマ変更 | schema.py 側の変更提案として P1 レビューへ |
| 10 | applicants: 同一 seq に複数 `abaa_change_num` がある場合の採用規則 | サンプル実測（変更番号の分布） |

以上。
