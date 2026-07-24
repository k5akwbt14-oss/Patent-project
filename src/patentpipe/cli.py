"""コマンドラインインタフェース。

使い方:
  python -m patentpipe.cli sample                 # 合成サンプル(初回フル)生成
  python -m patentpipe.cli sample --with-diff      # 差分サンプルも生成
  python -m patentpipe.cli extract                 # 生データ→正準Parquet(初回フル)
  python -m patentpipe.cli extract --mode diff      # 差分だけ取り込み upsert マージ
  python -m patentpipe.cli tag                     # 正準Parquet→企業タグ付きParquet
  python -m patentpipe.cli analyze [--field <id>]  # タグ付き→分析CSV（分野で絞れる）
  python -m patentpipe.cli viz [--field <id>]      # 分析結果→確認用グラフPNG
  python -m patentpipe.cli all [--field <id>]      # sample→extract→tag→analyze→viz 通し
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
    results = analyze_pkg.run_metrics(settings, metrics, field_id=field_id)
    write_all(results, settings, out_dir=field_output_dir(settings, field_id))


def cmd_viz(settings: Settings, field_id: str | None = None) -> None:
    """分析結果からグラフPNGを生成（output[/fields/<id>]/figures/）。"""
    from .viz import generate_figures
    from .config import get_field

    results = analyze_pkg.run_metrics(settings, field_id=field_id)
    fobj = get_field(field_id) if (field_id and field_id != "all") else None
    generate_figures(
        results,
        settings,
        out_base=field_output_dir(settings, field_id),
        field_id=(field_id or "all"),
        field_name=(fobj.name if fobj else "全分野"),
    )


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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="patentpipe", description="特許メタデータ分析パイプライン")
    parser.add_argument(
        "command",
        choices=[
            "sample", "extract", "tag", "analyze", "viz", "all",
            "fetch-text", "list", "list-fields",
        ],
        help="実行するコマンド",
    )
    parser.add_argument("--mode", choices=["full", "diff"], default="full", help="extract のモード")
    parser.add_argument("--with-diff", action="store_true", help="sample で差分サンプルも生成")
    parser.add_argument("--metrics", nargs="*", default=None, help="analyze で実行する指標名（既定=全て）")
    parser.add_argument("--field", default=None, help="分野ID(fields.yaml)。省略/all で全分野")
    args = parser.parse_args(argv)

    settings = Settings.load()

    if args.command == "sample":
        _run_sample(with_diff=args.with_diff)
    elif args.command == "extract":
        extract(settings, mode=args.mode)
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
    elif args.command == "fetch-text":
        cmd_fetch_text(settings)
    elif args.command == "list":
        cmd_list()
    elif args.command == "list-fields":
        cmd_list_fields(settings)
    return 0


if __name__ == "__main__":
    sys.exit(main())
