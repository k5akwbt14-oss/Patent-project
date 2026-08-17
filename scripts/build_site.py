"""記事サイトを組む（静的HTML。Cloudflare Pages にそのまま置ける）。

    python scripts/build_site.py             # site/ を作り直す
    python scripts/build_site.py --serve     # 作ってからブラウザで確認

前提: `python scripts/build_article_figures.py` で図とCSVが出ていること。
本文は `content/articles/<slug>.md`。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from patentpipe.site import build_site  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, default=None, help="出力先（既定 site/）")
    ap.add_argument("--serve", action="store_true", help="組んだあとローカルで配信")
    ap.add_argument("--port", type=int, default=8770)
    a = ap.parse_args(argv)

    out = build_site(a.out)
    if a.serve:
        import functools
        import http.server
        import socketserver

        handler = functools.partial(http.server.SimpleHTTPRequestHandler,
                                    directory=str(out))
        # SO_REUSEADDR を切る。付けたままだと Windows では**同じポートに2つ束ねられて**
        # 古いサーバが応答し続ける（このプロジェクトで実際に1時間溶かした）。
        socketserver.TCPServer.allow_reuse_address = False
        try:
            with socketserver.TCPServer(("127.0.0.1", a.port), handler) as srv:
                print(f"[site] http://127.0.0.1:{a.port}/  (Ctrl+C で終了)")
                srv.serve_forever()
        except OSError as e:
            print(f"[site] ポート {a.port} が使えない: {e}\n"
                  f"       既に別のサーバが動いていないか確認すること")
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
