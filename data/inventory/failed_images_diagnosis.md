# 失敗4イメージの診断報告（2026-08-15）

15時間バッチ（整理標準化1,135本）で失敗した4イメージの原因調査。結論から書く。

## 結論（まとめ）

- **ディスクは4本とも完全に健全。データは1バイトも失われていない。**
- 直接原因は **2026-08-14 22:44:11（JST）に D: の HDD で発生した一過性のディスクI/Oエラー**
  （Windowsイベントログ System / disk / Event ID 51 が同時刻に86件）。
  並列4ワーカーの読み出しが同じ瞬間に全部失敗した。
- `KeyError('ISO内に見つからない: …')` は**誤診メッセージ**。
  `_PyCdlibBackend.open()` が `except Exception` で I/O エラーを握り潰し、
  「見つからない」に読み替えてしまうのが読み口側のバグ。
- 台帳（build_manifest.json）は4本を `failed` として記録しており、
  `build()` は failed を次回再挑戦する設計なので、**再実行するだけで全件回収できる**。

## 症状

| イメージ | 失敗ファイル | 記録時刻(UTC) |
|---|---|---|
| P2004-02(01-01)20040428-XML | /patent/appm/contents/data0108/0108.xml | 2026-08-14T13:44:13 |
| P2004-02(01-01)20040428 | /patent/appm/contents/data0152/0152.sgm | 2026-08-14T13:44:13 |
| P2004-03(01-01)20040519-XML | /patent/appm/contents/data0115/0115.xml | 2026-08-14T13:44:13 |
| P2004-03(01-01)20040519 | /patent/registrm/contents/data0003/0003.sgm | 2026-08-14T13:44:13 |

イメージの所在: `D:\【整理標準化データ】\【特許整理標準化XML・SGMLデータ】\整理標準化データ特2002-2019\2004\`

## 質問への回答

### 1. ファイルは本当に無いのか、読み口の欠陥か → **どちらでもない。「一過性のI/O不調」**

翌日（2026-08-15）にバッチとまったく同じ経路（pycdlib → UDFファサード →
`get_file_from_iso_fp`）で再試行したところ、**4ファイルとも素のパスで一発で開けた**。

```
get_file_from_iso_fp('/patent/appm/contents/data0108/0108.xml') OK size=8115771
get_file_from_iso_fp('/patent/appm/contents/data0152/0152.sgm') OK size=6481065
get_file_from_iso_fp('/patent/appm/contents/data0115/0115.xml') OK size=7557716
get_file_from_iso_fp('/patent/registrm/contents/data0003/0003.sgm') OK size=4754322
```

- `members()` の `get_record()` も**全メンバで成功**（size == -1 は0件）。
- ISO9660ファサード（大文字8.3 + `;1`）でも同じファイルが引けた（LBA・サイズも正常値）。
- Windowsマウント（ReadOnly、finallyでDismount）でも読め、**pycdlib読みとMD5が完全一致**:

| 対象 | MD5 (pycdlib) | MD5 (Windowsマウント) | 一致 |
|---|---|---|---|
| 0108.xml | 27bc584b3bc9c3412510b37b04a798ee | 同左 | ✓ |
| 0152.sgm | 4f11c0552f9c5329053c716f9cd2eaba | 同左 | ✓ |
| 0115.xml | ddf6cf938a4a9dc1ff978925ceae963a | 同左 | ✓ |
| 0003.sgm | e5cdeaea6aa111ff98dba620e1137cff | 同左 | ✓ |

補足（前提の訂正）: この4本は Joliet ではなく **UDF ファサード**で開いている
（`has_joliet()=False, has_rock_ridge()=False, has_udf()=True`）。
UDF の名前空間に `;1` サフィックスは存在しないので、`open()` の2候補目
（`path + ";1"`）は**この種のイメージでは絶対に成功しない**。つまり1候補目が
一時的なI/Oエラーで落ちた瞬間、確定的に KeyError へ落ちる構造だった。

### 2. 開けないメンバは1ファイルか、複数か → **今日は0件。全メンバが全量読める**

4イメージの全メンバを先頭から末尾まで実読（MD5計算、レコード長との突合つき）した結果:

| イメージ | メンバ数 | 全量読み失敗 | 総読出量 |
|---|---|---|---|
| P2004-02(01-01)20040428-XML | 644 | **0** | 2,191,482,219 B |
| P2004-02(01-01)20040428 | 668 | **0** | 1,870,698,743 B |
| P2004-03(01-01)20040519-XML | 518 | **0** | 1,717,461,078 B |
| P2004-03(01-01)20040519 | 547 | **0** | 1,483,563,023 B |

読み出しサイズはすべてディレクトリレコードのサイズと一致。ショートリードもゼロ。

### 3. `.ctg` は当該ファイルにレコードがあると主張しているか → **1,000件、そして実物も1,000件ある**

`catalog_counts()`（`src/patentpipe/parsers/seiri_iso.py`）と、実ファイル内の
レコード境界タグ数の突合:

| 対象 | ctg件数 | ファイル内レコード境界数 | 境界タグ |
|---|---|---|---|
| appm data0108 (XML) | 1,000 | 1,000 | `<jp:infdoc ` |
| appm data0152 (SGML) | 1,000 | 1,000 | `<fundamental-article-info>` |
| appm data0115 (XML) | 1,000 | 1,000 | `<jp:infdoc ` |
| registrm data0003 (SGML) | 1,000 | 1,000 | `<registration-article-info>` |

**カタログと実体が完全一致。実データの欠損はない。**

### 4. 根本原因 → **D: HDD の一過性I/Oエラー ＋ 読み口が例外種別を区別しない設計**

タイムラインが決定的:

```
22:38:41 JST  前回実行の最後のOK (P2004-01)                    ← build_manifest.json
22:42:08 JST  15時間バッチ開始（残り1,079本、workers並列）      ← full_build.err 作成時刻
22:44:11 JST  disk Event ID 51 ×86件
              "An error was detected on device \Device\Harddisk1\DR2
               during a paging operation."                      ← Windows System イベントログ
22:44:13 JST  4イメージ全部が failed として同一秒に記録         ← build_manifest.json
22:44:14 JST  Ntfs Event 98 "Volume D: is healthy"              ← 同イベントログ
以降 15時間   1,075本すべて成功。disk イベントはゼロ
```

- `Get-Partition` で **Harddisk1 = D:**（6TB HDD）を確認済み。
- 4本はバッチ再開後の**先頭4本＝その瞬間に並列で in-flight だった全ワーカー**。
  各ワーカーは失敗時点までに同じイメージから数百ファイル（appm data0001〜0107 等、
  数百MB）を正常に読めていた。つまり「途中まで読めていて、同じ瞬間に4本全部が落ち、
  直後から15時間無傷」— ディスク内容起因では説明がつかず、時刻起因でのみ説明がつく。
- 例外の変換経路: `get_file_from_iso_fp()` 内部の読み出しが OSError を出す
  → `open()` の `except Exception` が握り潰して `;1` 候補へ → UDFに `;1` は無いので
  `PyCdlibInvalidInput` → `KeyError('ISO内に見つからない')` として報告。
  **真の原因（I/Oエラー）が台帳に残らない。**

検証して**棄却した**仮説:

| 仮説 | 検証 | 結果 |
|---|---|---|
| Joliet/ISO9660/RR ファサード不一致 | `has_*()` を確認 | 棄却。4本とも Joliet/RR 無しの UDF。UDF・ISO9660 両ファサードで同ファイルが引ける |
| pycdlib の bisect 探索 vs 未整列ディレクトリ（walkでは見えるが名前引きで失敗） | 全メンバで `get_record()` | 棄却。失敗0件。パス各段（/patent → … → 末端）も全段OK |
| 大文字小文字・`;1`・パス長 | ISO9660大文字+`;1`、UDF素のパス両方 | 棄却。どちらの名前空間でも正しく引ける |
| 焼き不良・トランケーション | 全メンバ全量読み＋レコード長突合＋マウントMD5突合 | 棄却。7.26GB全量が2経路で一致 |

なお D: のディスクイベントは直近2日で4回起きている（8/13 23:13 controller error、
8/13 23:17 Event51×132、8/14 04:54 controller error、8/14 22:44 Event51×86）。
デバイス名が DR1/DR2/DR5 と変わっている＝**再列挙が繰り返されており、USBブリッジ/
ケーブル/電源管理の不調が疑わしい**。原本HDDなので、次の長時間バッチ前に
ケーブル・ポート・USBセレクティブサスペンド設定の点検を推奨。

### 5. 読み口の修正案

**(a) `_PyCdlibBackend.open()` で例外種別を区別する**（`src/patentpipe/iso_reader.py`）。
「パスが無い」(`PyCdlibInvalidInput`) だけを次候補へ進む条件にし、
I/Oエラーはそのまま上へ通す。原因も `from` で残す:

```python
from pycdlib import pycdlibexception

def open(self, path: str) -> IO[bytes]:
    last: Exception | None = None
    for candidate in (path, f"{path};1"):
        buf = io.BytesIO()
        try:
            self._facade.get_file_from_iso_fp(buf, candidate)
            buf.seek(0)
            return buf
        except pycdlibexception.PyCdlibInvalidInput as e:
            last = e          # 本当に「無い」ときだけ次候補へ
        except OSError:
            raise             # I/O不調を「見つからない」に化けさせない
    raise KeyError(f"ISO内に見つからない: {path}") from last
```

**(b) 一過性I/Oエラーの短いリトライ**。今回の不調は3秒後に「healthy」へ戻っている。
`ingest_image()`（`src/patentpipe/build_master.py`）またはその呼び出し側で、
OSError 時のみ数秒待って**イメージを開き直して**再試行（2〜3回）する。
エラー後の pycdlib ハンドルは状態が信用できないので、必ず `IsoImage` ごと開き直す。
`ingest_image()` は冒頭で当該イメージの古い断片を消すので、途中失敗→再試行は安全。

**(c) （任意）バッチ末尾で failed を同一実行内でもう一周**。現状も「次回実行で
failed を再挑戦」する設計なので必須ではないが、夜間バッチを1回で完結させたいなら有効。

**回復の検証手順**:
1. `build()` を同じ設定で再実行（failed 4本だけが todo に入る）。
2. `E:\patent-master\logs\build_manifest.json` で4本が `status: ok` になり、
   行数が近傍イメージ並み（P2004-01: 約383〜385万行、P2004-04: 約447〜450万行）で
   あることを確認。
3. 統合後、`check_build_coverage.py` 相当で appm の ctg 合計
   （P2004-02: 372,412件 / P2004-03: 294,212件、registrm P2004-03: 124,766件）と
   突合して取り込み漏れゼロを確認。

## 影響（データは失われたか）

**恒久的な損失はゼロ。** ディスク・カタログ・実体すべて健全で、台帳上 failed の
4イメージは次回実行で自動的に再取込される。放置した場合にのみ、この2週分
（P2004-02 / P2004-03、SGML・XML両版）の更新スナップショット
（appm 372,412＋294,212件、registrm 124,766件ほか、行数にして約1,500万〜1,700万行）
がマスターに入らないままになるので、**修正(a)(b)を入れた上で再実行すること**。

## 使用した主な証跡コマンド

- 再現・全量検証スクリプト（scratchpad、リポジトリ外）: pycdlib UDF/ISO9660 両ファサードでの
  `get_record` / `get_file_from_iso_fp` 全件試行、全メンバMD5、`catalog_counts()` 突合、
  `Mount-DiskImage -Access ReadOnly` → MD5 → `finally: Dismount-DiskImage`。
- タイムライン: `E:\patent-master\logs\full_build.log` / `build_manifest.json`、
  `Get-WinEvent -FilterHashtable @{LogName='System'; ProviderName='disk'}`、
  `Get-Partition`（Harddisk1 = D: の確認）。
