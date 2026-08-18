# メトリクス・ロードマップ

オーナー提示の4分類メトリクスと、今回データでの実装可否を記録する。
凡例: ◎=今のデータで可 / △=部分的に可 / ✕=別データが必要。
指標は全てプラグイン方式（`analyze/` に1指標=1モジュール追加）で後付けできる。

## 実装状況（round-1）
| 指標 | 状態 | モジュール |
|---|---|---|
| 出願件数の時系列（出願年/公開年・単独/共同内訳） | 実装済 | `applications_timeseries.py` |
| IPC/FI構成比（出願年/公開年 × 筆頭/全分類 × セクション/サブクラス/FI） | 実装済 | `ipc_composition.py` |
| 出願→公開リードタイム（中央値/平均/分布） | 実装済 | `lead_time.py` |
| **権利化リードタイム（出願→登録）＋権利化率＋打ち切り扱い＋事業別** | 実装済 | `grant_lead_time.py` / [docs/GRANT_LEAD_TIME.md](GRANT_LEAD_TIME.md) |
| 個人依存度（top1/top5・1位/2-3/4-5/その他内訳・CR3・HHI＋パレート分布） | 実装済 | `inventor_concentration.py` |
| 技術ポートフォリオ（count/社内構成比/CAGR/**RTA**・技術強みマップ・伸び率×規模バブル） | 実装済 | `portfolio.py` |
| ウォッチリスト（本文取得の入口） | 実装済 | `watchlist.py` |
| 分野(技術セグメント)フィルタ軸（fields.yaml・`--field`・output/fields/隔離） | 実装済 | `config/fields.yaml`, analyze入口 |

### 技術ポートフォリオ / RTA について
「その会社がどの技術に強みを持つか」を俯瞰する量ベースの強み指標。
- **RTA（相対技術優位, Revealed Technology Advantage）**
  = (company_count_T / company_total) / (all_count_T / all_total)
  = 自社のその技術への特化度 ÷ 全対象社での当該技術の普及度。**RTA>1 で平均より突出＝強み**。
- **share_in_company**（社内構成比）, **cagr**（直近N年の年平均成長率）と併せて、
  「規模×伸び×相対優位」で注力領域と"次の柱"候補を見る。技術軸は fields.yaml の分野、
  および IPCサブクラス(4桁)。`--field` 配下ではその分野内の IPCサブクラスで細分。
- **質の強みは将来データ待ち**: 被引用(citations_examiner)/ファミリー(family_size)が入ったら、
  RTA とは別列（例 impact_rta）で掛け合わせる設計（`docs/DATA_WISHLIST.md` 参照）。量ベースの
  RTA を土台に、質フィルタを重ねて「量×質×相対優位」に拡張できる。
- **1社のみ**だと相対比較が成立しないため RTA は null（全社比較が本質）。

## 4分類メトリクス表（指標／必要メタデータ／今回可否／備考）
### A. 規模・時系列（R&D投資と本気度）
| 指標 | 必要メタデータ | 今回可否 | 備考 |
|---|---|---|---|
| 出願件数の年推移 | application_date, applicant | ◎ | 実装済 |
| 公開件数の年推移 | publication_date | ◎ | 実装済 |
| 出願→公開リードタイム | application_date, publication_date | ◎ | 実装済。短い=本気度 |
| 出願→登録リードタイム（権利化スピード） | application_date, registration_date | ◎ | 実装済 `grant_lead_time.py`。**打ち切り(近年出願の未登録)に要注意** → docs/GRANT_LEAD_TIME.md |
| 登録率（権利化率） | registration_date 有無 | ◎ | 実装済（`grant_rate`）。母数=出願、分子=登録。打ち切り年は過小評価 |
| 放棄率 | リーガルステータス(消滅事由) | △ | 今回データに経過情報の一部のみ。将来リーガルステータスで精緻化 |
| 分割出願率 | parent_application_number, is_divisional | ✕(枠あり) | 予約列で受け。原出願番号データが要 |

### B. 技術ポートフォリオ（注力領域とシフト）
| 指標 | 必要メタデータ | 今回可否 | 備考 |
|---|---|---|---|
| IPC/FI構成比・シフト | ipc_codes, fi_codes | ◎ | 実装済（筆頭/全分類 両基準）|
| IPC100%積み上げ推移 | 同上 | ◎(プラグインで追加可) | ipc_composition の可視化違い |
| 伸び率×規模バブル | 件数の年次差分 | 実装済 | `portfolio.py`＋バブル図。x=規模,y=CAGR,色=RTA |
| 技術強みマップ(RTA) | ipc/fi + 全社比較 | 実装済 | `portfolio.py`。RTA>1=強み。RTAヒートマップ |
| Fタームベース分析 | Fターム全件 | △ | 今回はPCT移行分のみ。MEDIUM要望 |

### C. 関係性・ネットワーク（提携・競合ブロック）
| 指標 | 必要メタデータ | 今回可否 | 備考 |
|---|---|---|---|
| 共同出願（企業ペア×件数×IPC） | applicant_names(複数) | ◎(プラグインで追加可) | 有力候補。**企業ノードのネットワーク**（個人ではない）|
| 権利移転追跡 | 出願人の時系列変化 | △ | 差分upsertで prior_applicant_names/rights_transfer に布石済 |
| 他社ブロックマトリクス | JP審査官引用/被引用 | ✕(枠あり) | citations_examiner 予約列で受け。**HIGH: 今回未発注** |
| パテントファミリー/海外展開 | family_size, designated_states | ✕(枠あり) | 予約列で受け。**HIGH: 今回はinboundのみ** |

### D. 人的資本（個人依存度＝キーパーソンリスク）
| 指標 | 必要メタデータ | 今回可否 | 備考 |
|---|---|---|---|
| 上位N発明者シェア(top1/top5/1位/2-3/4-5/その他) | inventor_names | ◎ | 実装済(100%積み上げ棒) |
| CR3(上位3集中) / HHI | inventor_names | ◎ | 実装済(CR3横棒ランキング) |
| 発明者パレート図(匿名ランク・累積・80%線) | inventor_names | ◎ | 実装済(`inventor_distribution`) |
| 発明者数の推移 | inventor_count | ◎(プラグインで追加可) | inventor_names から派生済 |

> **プライバシー配慮**: 発明者名(inventor_names)は内部処理に限定して使用する。
> 将来の公開Web出力では個人名を一切出さず、集中度スコア(集約値=top_share/hhi)のみ表示する。
> 社内分析(オーナー閲覧)向けは実名ベースで集中度を算出してよいが、出力CSVも個人名列は持たない。
> **エース発明者の個人ノードのネットワーク図は作らない**（集約値のみ）。

## 不足データ（✕/△の理由）と次回の射程拡大
- **JP引用・被引用（審査官引用/被引用）**: 他社ブロックマトリクス・強特許判定に必須。今回は中国引用のみでJP未発注。→ 次回HDD発注候補(HIGH)。
- **パテントファミリー・PCT指定国(outbound)**: 海外出願国タイムライン・質×量に必須。今回の国内移行PCTはinboundのみ。→ 次回HDD発注候補(HIGH)。
- **明細書本文/高精度公報テキスト**: 実施例数・クレーム全文に必須。今回HDDに本文なし。→ `docstore` 本文バックエンドで将来接続（本番索引には混ぜない）。

> **次回HDD発注でこの3種（JP引用被引用 / ファミリー・PCT指定国 / 本文）を足すと、C(競合ブロック・海外展開)とD/Bの質分析まで射程が広がる。**

詳細な入手優先度は `docs/DATA_WISHLIST.md` を参照。
