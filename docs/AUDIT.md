# 監査可能性（この数字の根拠は？に機械で答える）

記事に載せた数字を後から疑われたとき、必要なのは
**「どのデータ版を・いつ抽出し・どの条件で絞った結果か」を出力物そのものから辿れること**。
人の記憶やチャット履歴に依存しないための仕組み。

## 3点セット

| 刻印 | どこに | 何を保証するか |
|---|---|---|
| `run_id` | **全CSVの最終列**（例 `rca6e487a873d`） | その行がどの実行で作られたか |
| `run_manifest.json` | CSVと同じディレクトリ | データ版・抽出日時・絞り込み条件・出力一覧(行数/列/SHA256) |
| `dataset_version` | `run_manifest.json` と `quality_report.json` の両方（例 `ds-73dbc9e4cb`） | 数字と**データ健診(doctor)**が同じデータを見ていること |

グラフPNGにも同じ刻印がフッター右下に入る（図だけ切り出して人に渡しても出所が残る）。
合成データのときは `【合成データ】` が付く＝**記事に出してはいけない図**が一目で分かる。

## 使い方

```bash
python -m patentpipe.cli analyze          # CSV + run_manifest.json（刻印は自動）
python -m patentpipe.cli doctor           # 健診。quality_report.json に同じデータ版を書く
python -m patentpipe.cli audit            # 来歴表示＋現物CSVとの照合
python -m patentpipe.cli audit --field secondary_battery   # 分野別出力を見る
```

`audit` の出力例:

```
 出力の来歴  run_id=rca6e487a873d
  データ版      : ds-73dbc9e4cb   出所: 合成データ（記事に出さないこと）
  抽出(extract) : 2026-07-28T13:19:42+00:00
  生成(analyze) : 2026-07-28T13:20:31+00:00
  コード版      : 8c8118f+dirty   設定: ad5487c99ccc
  絞り込み      : 分野=全分野(all) 判定=primary 期間=2011–2025 種別=patent
  対象企業      : 5社

  健診との突合  : ✓ 一致  quality_report(ds-73dbc9e4cb) 総合=WARN 2026-07-28T13:20:30

  ✓ applications_timeseries.csv             159 行  ok
  …
  ✓ すべて一致。この run_id の数字はマニフェストの条件で再現できます。
```

終了コードは **すべて一致かつ健診の版も一致で 0**、それ以外は 1（CIや記事化前チェックで使える）。

## 判定の意味

- `ok` … CSVがマニフェスト記録時から1バイトも変わっていない
- `modified` … 手で編集した／再生成が必要（**この数字は根拠を失っている**）
- `missing` … CSVが消えている
- `unstamped` … `run_id` 列なしで書かれた（`output_format.stamp_run_id: false`）
- `▲ 版ずれ` … CSVは無傷だが、健診が別のデータ版に対するもの → `doctor` を流し直す

## 設計上の決めごと

- **`dataset_version` は中身だけから作る**（正準Parquetの相対パス+バイト数、取込台帳の
  チャンクキー+行数+状態）。mtime は混ぜない＝同じデータを作り直しても版は変わらない。
- **`run_id` は実行ごとに変わる**（データ版＋絞り込み条件＋生成時刻のハッシュ）。
  同じデータでも条件を変えれば別IDになるので、「どのCSVがどの条件か」が衝突しない。
- **`code_version` / `config_digest`** も刻む。数字が変わった原因が
  「データが増えた」のか「コード/設定を変えた」のかを切り分けるため。
- 刻印はCSVを1列増やすだけ（最終列）。既存の読み手は列位置が動かないので壊れない。
- `viz` は直前の `analyze` の `run_manifest.json` を読み、データ版が一致していれば
  **同じ run_id を図にも使う**（CSVと図が別の数字を指す事故を防ぐ）。

## 記事を書く前のチェックリスト

1. `python -m patentpipe.cli doctor` → 総合が「要対応」でないこと
2. `python -m patentpipe.cli audit` → 終了コード0（版ずれ・改変なし）
3. `data_source` が `jpo_bulk` であること（`synthetic` の数字は絶対に出さない）
4. 原稿に使った数値は run_id とセットで記録（fact pack 側で自動化予定）
