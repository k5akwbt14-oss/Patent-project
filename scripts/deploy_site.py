"""`site/` を Cloudflare Pages へ出す。

    python scripts/deploy_site.py --check      # 出す前の点検だけ（何も送らない）
    python scripts/deploy_site.py              # 本番へ出す
    python scripts/deploy_site.py --preview    # プレビュー用のブランチへ出す

## 先に必要なもの（人がやること）
1. `npx wrangler login`（ブラウザが開く。このスクリプトからは実行しない）
2. ドメインを取る場合は Cloudflare のダッシュボードから（**お金がかかるので自動化しない**）

## 出す前に必ず通す点検（`--check` と本番の両方で走る）
- `site/index.html` があるか（`build_site.py` を回し忘れていないか）
- **押せないリンク（`href="#"`）が残っていないか**
- `config/site.yaml` の `indexable` と `base_url` の組み合わせが矛盾していないか
- 図とCSVが実在するか（`img src` の参照切れ）

「とりあえず出して後で直す」をやると、検索エンジンとSNSのキャッシュに
壊れた状態が残る。**出す前に止める**方を選ぶ。
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from patentpipe.site.config import load_site_config  # noqa: E402

# Pages のプロジェクト名。ダッシュボードとURL（<name>.pages.dev）に出る。
# **一度作ると簡単には変えられない**ので、サイト名に合わせておく。
PROJECT = "hatsumei-map"
# 本番として扱うブランチ。ここ以外へ出すとプレビューURL扱いになる。
PRODUCTION_BRANCH = "main"


def _npx() -> str:
    """`npx` の実体を解決する。

    Windows の `npx` は `npx.cmd` で、`subprocess`（shell=False）からは
    拡張子まで書かないと見つからない（`WinError 2`）。`shell=True` にすると
    引数のクォート事故が起きるので、実体を引く方で解決する。
    """
    import shutil

    for name in ("npx.cmd", "npx.exe", "npx"):
        p = shutil.which(name)
        if p:
            return p
    raise FileNotFoundError(
        "npx が見つからない。Node.js が入っているか確認すること（node -v）")


def _run(args: list[str], capture: bool = False) -> subprocess.CompletedProcess:
    if args and args[0] == "npx":
        args = [_npx(), *args[1:]]
    return subprocess.run(args, cwd=ROOT, text=True, shell=False,
                          capture_output=capture, encoding="utf-8", errors="replace")


def check(site: Path) -> list[str]:
    """出せない理由を集めて返す（空なら出してよい）。"""
    problems: list[str] = []
    if not (site / "index.html").exists():
        problems.append(f"{site}/index.html が無い。先に python scripts/build_site.py")
        return problems

    cfg = load_site_config()
    if not cfg.name or "未決定" in cfg.name:
        problems.append("config/site.yaml の name が未設定")
    if cfg.indexable and not cfg.base_url:
        problems.append("indexable: true なのに base_url が空。"
                        "canonical も sitemap も出ないまま検索に載る")

    pages = list(site.rglob("*.html"))
    for p in pages:
        t = p.read_text(encoding="utf-8")
        rel = p.relative_to(site)
        # 押せないリンク。CTAを無効化していれば出ないはずだが、番人として残す
        if 'href="#"' in t:
            problems.append(f"{rel}: 押せないリンク href=\"#\" が残っている")
        # 図の参照切れ。相対パスのみ確認する（絶対URLは対象外）
        for m in re.finditer(r'(?:src|href)="([^"#:]+\.(?:png|svg|csv))"', t):
            ref = unquote(m.group(1))
            # `/favicon.svg` のようなルート始まりは**サイトの根**から見る。
            # `p.parent / "/favicon.svg"` は Windows だとドライブの根（C:\）を
            # 指してしまい、実在するファイルを「無い」と言う（404.html で踏んだ）。
            base = site if ref.startswith("/") else p.parent
            target = (base / ref.lstrip("/")).resolve()
            if not target.exists():
                problems.append(f"{rel}: 参照先が無い {m.group(1)}")

    if not (site / "robots.txt").exists():
        problems.append("robots.txt が無い")
    return problems


def deploy(site: Path, branch: str | None) -> int:
    who = _run(["npx", "wrangler", "whoami"], capture=True)
    if "not authenticated" in (who.stdout + who.stderr).lower():
        print("Cloudflare にログインしていません。**あなたの手で**次を実行してください:\n"
              "    ! npx wrangler login\n"
              "（ブラウザが開いて認証します。このスクリプトからは実行しません）")
        return 2

    # プロジェクトが無ければ作る。初回だけ通る道なので、
    # 「無いと言われたら作る」ではなく**先に一覧で確かめる**
    # （エラーメッセージの文言に依存させると、wranglerの更新で静かに壊れる）。
    ls = _run(["npx", "wrangler", "pages", "project", "list"], capture=True)
    if PROJECT not in (ls.stdout or ""):
        print(f"[deploy] Pages プロジェクト '{PROJECT}' が無いので作る")
        rc = _run(["npx", "wrangler", "pages", "project", "create", PROJECT,
                   "--production-branch", PRODUCTION_BRANCH]).returncode
        if rc != 0:
            return rc

    args = ["npx", "wrangler", "pages", "deploy", str(site),
            "--project-name", PROJECT,
            "--branch", branch or PRODUCTION_BRANCH]
    print("[deploy] " + " ".join(args))
    return _run(args).returncode


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--site", type=Path, default=ROOT / "site")
    ap.add_argument("--check", action="store_true", help="点検だけして終わる")
    ap.add_argument("--preview", action="store_true",
                    help="プレビュー用ブランチへ出す（本番URLは変わらない）")
    a = ap.parse_args(argv)

    # Windowsの既定は cp932。「✗」が変換できず、**点検が失敗を報告する場所で
    # UnicodeEncodeError を出して落ちる**（何が悪いのか出ないまま止まる）。
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

    problems = check(a.site)
    if problems:
        print("出せません。先に直すこと:")
        for x in problems:
            print(f"  ✗ {x}")
        return 1

    cfg = load_site_config()
    n = len(list(a.site.rglob("*")))
    print(f"点検OK: {cfg.name} ／ {n}ファイル ／ "
          f"検索エンジン: {'許可' if cfg.indexable else '拒否(準備中)'} ／ "
          f"ドメイン: {cfg.base_url or '未設定'}")
    if a.check:
        return 0

    rc = deploy(a.site, "preview" if a.preview else None)
    if rc == 0:
        print(f"\n次にやること:\n"
              f"  1. https://{PROJECT}.pages.dev/ を開いて中身を確認\n"
              f"  2. 独自ドメインを繋ぐ（Cloudflare ダッシュボード → Pages → "
              f"{PROJECT} → Custom domains）\n"
              f"  3. config/site.yaml の base_url にそのURLを入れ、"
              f"indexable を true にして組み直す\n"
              f"  4. もう一度このスクリプトを実行（sitemap と canonical がここで出る）")
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
