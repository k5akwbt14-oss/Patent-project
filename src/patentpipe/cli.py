"""コマンドラインインタフェース。

使い方:
  python -m patentpipe.cli sample                 # 合成サンプル(初回フル)生成
  python -m patentpipe.cli sample --with-diff      # 差分サンプルも生成
  python -m patentpipe.cli extract                 # 生データ→正準Parquet(初回フル)
  python -m patentpipe.cli extract --mode diff      # 差分だけ取り込み upsert マージ
  python -m patentpipe.cli extract --resume         # 中断した初回構築を続きから再開
  python -m patentpipe.cli tag                     # 正準Parquet→企業タグ付きParquet
  python -m patentpipe.cli analyze [--field <id>]  # タグ付き→分析CSV（分野で絞れる）
  python -m patentpipe.cli viz [--field <id>]      # 分析結果→確認用グラフPNG
  python -m patentpipe.cli all [--field <id>]      # sample→extract→tag→analyze→viz 通し
  python -m patentpipe.cli doctor [--strict]       # データ健診（欠損/矛盾/名寄せ/分野判定）
  python -m patentpipe.cli audit [--field <id>]    # 出力の来歴表示＋CSV改変チェック
  python -m patentpipe.cli houjin-import --source <csv|zip>  # 法人番号 全件データを索引化
  python -m patentpipe.cli houjin-match            # 対象社の法人番号候補を出す
  python -m patentpipe.cli list-fields             # 定義済み分野(技術セグメント)の一覧
  python -m patentpipe.cli fetch-text              # ウォッチリストの本文取得(スタブ)
  python -m patentpipe.cli list                    # 登録済み指標の一覧

データフロー: extract(重いHDDスキャン/company非依存/差分upsert) → tag(企業付与)
              → analyze(全社1パス集計)。会社追加時は tag+analyze の再実行のみでよい。
分野軸: --field <field_id> で fields.yaml の分野に絞り、出力を output/fields/<id>/ に隔離。
"""
from __future__ import annotations

import argparse
import importlib.util
import sys

from .config import Settings, repo_root
from .extract import extract
from .tag import tag
from . import analyze as analyze_pkg
from .output import write_all, field_output_dir


def _run_sample(with_diff: bool = False) -> None:
    script = repo_root() / "scripts" / "make_sample_data.py"
    spec = importlib.util.spec_from_file_location("make_sample_data", script)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    mod.main(with_diff=with_diff)


def cmd_analyze(
    settings: Settings, metrics: list[str] | None = None, field_id: str | None = None
) -> None:
    from . import provenance

    results = analyze_pkg.run_metrics(settings, metrics, field_id=field_id)
    prov = provenance.build(settings, field_id=field_id, metrics=list(results.keys()))
    write_all(results, settings, out_dir=field_output_dir(settings, field_id), prov=prov)


def cmd_viz(settings: Settings, field_id: str | None = None) -> None:
    """分析結果からグラフPNGを生成（output[/fields/<id>]/figures/）。

    直前の analyze が残した run_manifest.json があれば、その run_id を図にも刻む
    （CSVと図が同じ数字を指していることを保証するため）。無ければ新たに組み立てる。
    """
    from .viz import generate_figures
    from .config import get_field
    from . import provenance

    results = analyze_pkg.run_metrics(settings, field_id=field_id)
    fobj = get_field(field_id) if (field_id and field_id != "all") else None
    out_base = field_output_dir(settings, field_id)

    man = provenance.load_run_manifest(out_base)
    prov = provenance.build(settings, field_id=field_id, metrics=list(results.keys()))
    if man and man.get("dataset_version") == prov.dataset_version:
        prov = provenance.RunProvenance(**{
            k: man[k] for k in (
                "run_id", "dataset_version", "data_source", "extracted_at",
                "generated_at", "code_version", "config_digest", "filters",
                "companies", "metrics",
            ) if k in man
        })

    generate_figures(
        results,
        settings,
        out_base=out_base,
        field_id=(field_id or "all"),
        field_name=(fobj.name if fobj else "全分野"),
        prov=prov,
    )


def cmd_audit(settings: Settings, field_id: str | None = None) -> int:
    """出力の来歴を表示し、現物CSVと run_manifest.json を突き合わせる。

    「この数字の根拠は？」に答えるための入口。改変・版ずれがあれば終了コード1。
    """
    from . import provenance

    out_dir = field_output_dir(settings, field_id)
    man, results = provenance.verify(out_dir)
    if man is None:
        print(f"[audit] {out_dir} に run_manifest.json がありません。"
              "先に analyze を実行してください。")
        return 1
    print(provenance.render_audit(man, results))
    bad = [r for r in results if r["status"] != "ok"]
    stale = (man.get("quality_report") or {}).get("stale")
    return 1 if (bad or stale) else 0


def cmd_doctor(settings: Settings, strict: bool = False) -> int:
    """データ健診。欠損・矛盾・名寄せ・分野判定を診断し、監査用JSONを残す。

    strict=True で「要対応」が1つでもあれば終了コード1（定期実行/CIで使う）。
    """
    from .quality import FAIL, render, run_doctor, write_report

    rep = run_doctor(settings)
    write_report(rep, settings)
    print(render(rep, settings))
    return 1 if (strict and rep.worst == FAIL) else 0


def cmd_houjin_import(settings: Settings, source: str | None) -> int:
    """国税庁 法人番号の全件データ（CSV/zip）をローカル索引に取り込む。"""
    from .houjin import import_master

    try:
        import_master(settings, source)
    except (FileNotFoundError, ValueError) as e:
        print(f"[houjin] {e}")
        return 1
    return 0


def cmd_houjin_match(settings: Settings) -> int:
    """対象社の法人番号候補を出す（自動採用はしない）。"""
    from .houjin import match_companies, to_yaml_snippet
    import polars as pl

    try:
        cands = match_companies(settings)
    except FileNotFoundError as e:
        print(f"[houjin] {e}")
        return 1
    if not cands:
        print("[houjin] 候補が見つかりませんでした。索引の列位置と社名を確認してください。")
        return 1

    df = pl.DataFrame([vars(c) for c in cands])
    settings.output.mkdir(parents=True, exist_ok=True)
    csv_path = settings.output / "houjin_candidates.csv"
    with csv_path.open("w", encoding=settings.encoding, newline="") as f:
        f.write(df.write_csv())
    snippet = settings.output / "houjin_candidates.yaml"
    snippet.write_text(to_yaml_snippet(cands), encoding="utf-8")

    print(f"[houjin] 候補 {df.height} 件 -> {csv_path}")
    print(f"[houjin] 反映用のYAML断片 -> {snippet}")
    print("[houjin] 同名法人・関連会社が並ぶのが普通です。所在地を見て人が選んでください。")
    return 0


def cmd_build_master(settings: Settings, limit: int = 0, masters: str = "appm",
                     keep_staging: bool = False, workers: int = 1) -> int:
    """整理標準化ISO → 正規化Parquet（P4）。

    夜間バッチ想定。台帳に載っているイメージは飛ばすので、
    途中で電源が落ちても同じコマンドで続きから走る。

        set PATENTPIPE_SETTINGS=config\\settings.real.yaml
        python -m patentpipe.cli build-master --limit 5             # まず数本で確かめる
        python -m patentpipe.cli build-master --workers 4          # 全1,135本を4並列
    """
    from .build_master import build

    if not settings.hdd_raw.exists():
        print(f"[build-master] 原本が見つかりません: {settings.hdd_raw}")
        print("  HDDを接続し、PATENTPIPE_SETTINGS=config/settings.real.yaml を設定してください")
        return 2

    res = build(settings, settings.hdd_raw,
                masters=[m.strip() for m in masters.split(",") if m.strip()],
                limit=limit, merge=True, keep_staging=keep_staging,
                workers=workers)
    print(f"\n[build-master] 取込 {res['images']}本 / 失敗 {res['failed']} / "
          f"{res['rows']:,}行")
    for key, n in sorted(res["merged"].items()):
        if n:
            print(f"  {key}: {n:,}行")
    return 1 if res["failed"] else 0


def cmd_schema(table: str | None = None) -> int:
    """マスタースキーマを表示する。

    「この列はどこ由来で、いつからいつまでデータがあるのか」を毎回コードを読まずに
    確かめられるようにする。特に**有効期間**は、指標が「データ無し」と「実績ゼロ」を
    取り違えないための一次情報。
    """
    from . import schema as sch

    if table:
        try:
            t = sch.get(table)
        except KeyError as e:
            print(e)
            return 2
        print(f"# {t.name} — {t.grain}\n{t.doc}\n")
        print(f"主キー: {', '.join(t.primary_key)}")
        print(f"パーティション: {'/'.join(t.partition_by) or '（分割なし）'}")
        print("データのある期間:")
        for cv in t.coverage:
            print(f"  {cv.source}: {cv.start or '(制限なし)'} 〜 {cv.end or '(制限なし)'}"
                  + (f"  … {cv.note}" if cv.note else ""))
        print("列:")
        for c in t.columns:
            print(f"  {c.name:<28} {str(c.dtype):<10} {c.doc}")
        return 0

    print("マスタースキーマ（詳細は --table <名前>）\n")
    for t in sch.TABLES:
        span = " / ".join(
            f"{cv.source}:{cv.start or '…'}〜{cv.end or '…'}" for cv in t.coverage
        )
        print(f"  {t.name:<20} {t.grain:<16} 列{len(t.columns):>3}  {span}")
    return 0


def cmd_list() -> None:
    from .analyze.registry import all_metrics

    print("登録済み指標:")
    for name in all_metrics():
        print(f"  - {name}")


def cmd_list_fields(settings: Settings) -> None:
    """定義済み分野(技術セグメント)の一覧。将来のWebはこの一覧をドロップダウンにする想定。"""
    from .config import load_fields

    fields = load_fields()
    print(f"定義済み分野（判定方式 field_match={settings.field_match}）:")
    print("  - all  全分野（既定・従来どおり output/ 直下）")
    for f in fields:
        print(f"  - {f.field_id}  {f.name}  [{f.scheme}] codes={f.codes}")


def cmd_fetch_text(settings: Settings) -> None:
    """ウォッチリストの公開番号について本文を取得（スタブ）。

    output/watchlist.csv を読み、DocumentStore(既定=NullDocumentStore)へ番号を渡す。
    既定では本文は取得されない（type=null）。将来 settings.docstore.type を hdd/api に
    すると、本文を取得して cache_dir にキャッシュする流れになる。
    """
    from .docstore import get_document_store
    import polars as pl

    store = get_document_store(settings)
    wl = settings.output / "watchlist.csv"
    if not wl.exists():
        print("[fetch-text] watchlist.csv がありません。先に analyze を実行してください。")
        return
    df = pl.read_csv(wl)
    numbers = df.get_column("publication_number").drop_nulls().to_list() if "publication_number" in df.columns else []
    fetched = 0
    for num in numbers:
        if store.has(num):
            _ = store.get_text(num)  # 将来: cache_dir へ保存
            fetched += 1
    print(
        f"[fetch-text] 対象 {len(numbers)} 件 / 取得 {fetched} 件 "
        f"(docstore.type={settings.docstore.get('type', 'null')})。"
        "type=null のため本文は取得されません（スタブ）。"
    )


def _ensure_utf8_stdout() -> None:
    """Windows既定コンソール(cp932)で記号や一部文字が UnicodeEncodeError になるのを防ぐ。

    処理が全部終わってから表示だけで落ちるのが最悪なので、入口で必ず UTF-8 にする。
    """
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


_COMMAND_HELP = [
    ("sample", "合成サンプルデータを作る（実データが無くても通しで試せる）"),
    ("extract", "生データ→正準Parquet。--mode diff で差分だけ upsert、--resume で再開"),
    ("tag", "正準Parquet→企業タグ付きParquet（会社を足したらここから再実行）"),
    ("analyze", "分析CSVを作る。--field で分野に絞る、--metrics で指標を選ぶ"),
    ("viz", "分析結果→確認用グラフPNG＋一覧 index.html"),
    ("all", "sample→extract→tag→analyze→viz を通しで実行"),
    ("doctor", "データ健診（欠損/矛盾/名寄せ/分野判定）。--strict でCI用の終了コード"),
    ("audit", "出力の来歴表示＋CSV改変チェック（この数字の根拠は？に答える）"),
    ("houjin-import", "国税庁 法人番号の全件データを索引化（--source でCSV/zip指定）"),
    ("houjin-match", "対象社の法人番号候補を出す（採用は人が決める）"),
    ("fetch-text", "ウォッチリストの本文取得（既定は無効のスタブ）"),
    ("list", "登録済み指標の一覧"),
    ("list-fields", "定義済み分野(技術セグメント)の一覧"),
    ("schema", "マスタースキーマと有効期間を表示（--table で1テーブル詳細）"),
    ("build-master", "整理標準化ISO→正規化Parquet（P4・夜間バッチ。--limit で本数制限）"),
]


def _epilog() -> str:
    lines = ["コマンド:"]
    lines += [f"  {name:<14}{desc}" for name, desc in _COMMAND_HELP]
    lines += [
        "",
        "はじめての人はこれだけ:",
        "  python -m patentpipe.cli all      # 合成データで一式作る（約20秒）",
        "  python -m patentpipe.cli doctor   # データの健診",
        "  python -m patentpipe.cli audit    # 出た数字の来歴を確認",
        "  output/figures/index.html をブラウザで開くと全グラフを一覧できます。",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    _ensure_utf8_stdout()
    parser = argparse.ArgumentParser(
        prog="patentpipe",
        description="特許メタデータ分析パイプライン",
        epilog=_epilog(),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "command",
        choices=[
            "sample", "extract", "tag", "analyze", "viz", "all",
            "doctor", "audit", "houjin-import", "houjin-match",
            "fetch-text", "list", "list-fields", "schema", "build-master",
        ],
        help="実行するコマンド",
    )
    parser.add_argument(
        "--table", default=None,
        help="schema で1テーブルだけ詳しく見る（例 --table applicants）",
    )
    parser.add_argument(
        "--limit", type=int, default=0,
        help="build-master で取り込むイメージ本数（0=全1,135本）",
    )
    parser.add_argument(
        "--masters", default="appm",
        help="build-master の対象マスタ（カンマ区切り。例 appm,searchm）",
    )
    parser.add_argument(
        "--workers", type=int, default=1,
        help="build-master のプロセス並列数。HDDの読み出しが律速なので3〜4が目安",
    )
    parser.add_argument(
        "--keep-staging", action="store_true",
        help="build-master で統合後も断片を残す（調査用。数十GB残るので通常は不要）",
    )
    parser.add_argument(
        "--source", default=None,
        help="houjin-import で読み込む全件CSV/zipのパス（既定=settings.yaml の houjin.master_csv）",
    )
    parser.add_argument(
        "--strict", action="store_true",
        help="doctor で「要対応」があれば終了コード1（定期実行/CI向け）",
    )
    parser.add_argument("--mode", choices=["full", "diff"], default="full", help="extract のモード")
    parser.add_argument(
        "--resume", action="store_true",
        help="extract full を中断地点から再開（既存の正準Parquetと台帳を消さない）",
    )
    parser.add_argument("--with-diff", action="store_true", help="sample で差分サンプルも生成")
    parser.add_argument("--metrics", nargs="*", default=None, help="analyze で実行する指標名（既定=全て）")
    parser.add_argument("--field", default=None, help="分野ID(fields.yaml)。省略/all で全分野")
    parser.add_argument(
        "--debug", action="store_true",
        help="想定内のエラーでもトレースバックを出す（不具合の切り分け用）",
    )
    args = parser.parse_args(argv)

    try:
        return _dispatch(args)
    except KeyboardInterrupt:
        # 実データは数時間走る。Ctrl-C を「異常終了」に見せない（台帳があるので再開できる）。
        print("\n[patentpipe] 中断しました。"
              "extract は `--resume` で続きから再開できます（取込済みは飛ばします）。")
        return 130
    except (FileNotFoundError, LookupError, ValueError, NotImplementedError) as e:
        # 想定内のユーザーエラー（順番間違い・IDのtypo・設定不足）。
        # 20行のトレースバックを出しても何も伝わらないので、要点だけ1〜2行で返す。
        if args.debug:
            raise
        print(f"\n[patentpipe] エラー: {e}")
        print("  詳しい原因を見るには --debug を付けて再実行してください。")
        return 1


def _dispatch(args) -> int:
    settings = Settings.load()

    if args.command == "sample":
        _run_sample(with_diff=args.with_diff)
    elif args.command == "extract":
        extract(settings, mode=args.mode, resume=args.resume)
    elif args.command == "tag":
        tag(settings)
    elif args.command == "analyze":
        cmd_analyze(settings, args.metrics, field_id=args.field)
    elif args.command == "viz":
        cmd_viz(settings, field_id=args.field)
    elif args.command == "all":
        _run_sample(with_diff=False)
        extract(settings, mode="full")
        tag(settings)
        cmd_analyze(settings, field_id=args.field)
        cmd_viz(settings, field_id=args.field)
    elif args.command == "doctor":
        return cmd_doctor(settings, strict=args.strict)
    elif args.command == "audit":
        return cmd_audit(settings, field_id=args.field)
    elif args.command == "houjin-import":
        return cmd_houjin_import(settings, args.source)
    elif args.command == "houjin-match":
        return cmd_houjin_match(settings)
    elif args.command == "fetch-text":
        cmd_fetch_text(settings)
    elif args.command == "list":
        cmd_list()
    elif args.command == "list-fields":
        cmd_list_fields(settings)
    elif args.command == "schema":
        return cmd_schema(args.table)
    elif args.command == "build-master":
        return cmd_build_master(settings, args.limit, args.masters,
                                args.keep_staging, args.workers)
    return 0


if __name__ == "__main__":
    sys.exit(main())
