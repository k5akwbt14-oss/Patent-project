"""配信のための付随ファイル（robots / sitemap / 404 / _headers / favicon）。

記事本体とは関係ないが、これが無いと「公開した」ことにならない。
Cloudflare Pages はここに置いたファイルをそのまま配る。
"""
from __future__ import annotations

from pathlib import Path

from .config import SiteConfig

# ---- favicon ---------------------------------------------------------------
# 「Patent Compass」の印。方位磁針の針を、記事で使っている青（#0049e5）で
# 北東へ向けた。改称前は「地図の格子に1マスだけ色が入った」形だったが、
# 名前が地図から羅針盤に変わったので中身も入れ替えた（2026-08-18）。
# SVGにしているのは、タブの小さい表示でも滲まないのと、
# バイナリを1つ減らして生成物を全部テキストで説明できる状態に保つため。
# ★16pxまで縮むので、線は太めにして要素を増やさないこと。
FAVICON_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">
<rect width="32" height="32" rx="6" fill="#fcfcfb"/>
<circle cx="16" cy="16" r="10" fill="none" stroke="#c3c2b7" stroke-width="2"/>
<path d="M22.4 9.6 18.1 18.1 13.9 13.9Z" fill="#0049e5"/>
<path d="M9.6 22.4 13.9 13.9 18.1 18.1Z" fill="#c3c2b7"/>
</svg>
"""


def write_favicon(out: Path) -> None:
    (out / "favicon.svg").write_text(FAVICON_SVG, encoding="utf-8")


# ---- robots.txt ------------------------------------------------------------

def write_robots(out: Path, cfg: SiteConfig) -> None:
    """`indexable=false` のあいだは**全部 Disallow**。

    「まだ見せる段階ではないページ」を検索結果に載せてしまうと、
    後から消しても再クロールまで残る。出さない方を既定にする。
    """
    if not cfg.indexable:
        body = ("# 準備中のため、検索エンジンには拾わせない。\n"
                "# 公開するときは config/site.yaml の indexable を true にして組み直す。\n"
                "User-agent: *\nDisallow: /\n")
    else:
        body = "User-agent: *\nAllow: /\n"
        if cfg.has_url:
            body += f"\nSitemap: {cfg.abs_url('sitemap.xml')}\n"
    (out / "robots.txt").write_text(body, encoding="utf-8")


# ---- sitemap.xml -----------------------------------------------------------

def write_sitemap(out: Path, cfg: SiteConfig, pages: list[tuple[str, str]]) -> bool:
    """`pages` は `(サイトルートからの相対パス, 更新日 YYYY-MM-DD)`。

    `base_url` が無いときは**書かない**（相対URLのsitemapは無効）。
    `indexable=false` のときも書かない（拾わせないと言いながら地図を置くのは矛盾）。
    """
    if not cfg.has_url or not cfg.indexable:
        p = out / "sitemap.xml"
        if p.exists():
            p.unlink()
        return False
    items = "".join(
        f"<url><loc>{cfg.abs_url(path)}</loc><lastmod>{lastmod}</lastmod></url>"
        for path, lastmod in pages)
    (out / "sitemap.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        f"{items}</urlset>\n", encoding="utf-8")
    return True


# ---- _headers（Cloudflare Pages） ------------------------------------------
# 静的サイトなので守るものは少ないが、既定のままだと
# 「外部スクリプトを一切読まない」ことを宣言できない。CSPで明示しておく。
# ※Cloudflare Web Analytics を入れる場合は script-src に
#   https://static.cloudflareinsights.com を足す必要がある（下で分岐）。

def write_headers(out: Path, cfg: SiteConfig) -> None:
    script_src = "'self'"
    connect_src = "'self'"
    if cfg.analytics_token:
        script_src += " https://static.cloudflareinsights.com"
        connect_src += " https://cloudflareinsights.com"
    csp = ("default-src 'self'; "
           f"script-src {script_src}; "
           "style-src 'self' 'unsafe-inline'; "
           "img-src 'self' data:; "
           "font-src 'self'; "
           f"connect-src {connect_src}; "
           "frame-ancestors 'none'; base-uri 'self'; form-action 'none'")
    body = f"""/*
  X-Content-Type-Options: nosniff
  Referrer-Policy: strict-origin-when-cross-origin
  X-Frame-Options: DENY
  Content-Security-Policy: {csp}
  Permissions-Policy: geolocation=(), microphone=(), camera=(), interest-cohort=()

# 図とCSVは記事に紐づく実体で、内容が変わるときはファイル名ごと変える運用。
# 長めに持たせてよい。
/articles/*/figures/*
  Cache-Control: public, max-age=86400
/articles/*/data/*
  Cache-Control: public, max-age=86400
/assets/*
  Cache-Control: public, max-age=86400

# HTMLは記事を直すたびに変わるので、毎回確認させる。
/*.html
  Cache-Control: public, max-age=0, must-revalidate
"""
    (out / "_headers").write_text(body, encoding="utf-8")
