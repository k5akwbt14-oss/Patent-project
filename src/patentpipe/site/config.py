"""サイトの識別情報（`config/site.yaml`）。

サイト名・ドメイン・検索エンジンへの露出可否を**1箇所に集める**。
HTMLの中に名前やURLを散らすと、名前を変えたときに直し漏れが出る
（title だけ変わって OGP が古いまま、という事故になる）。

## `base_url` が空のときの挙動
canonical と sitemap.xml と OGP の `og:url` を**出さない**。
絶対URLが要る要素なので、間違ったドメインを書くくらいなら出さない方が安全。
検索エンジンに誤ったURLを覚えられると、後から直すのに時間がかかる。

## `indexable` は既定 false
ドメインを繋いで中身を目で確認するまで、検索エンジンに拾わせない。
`robots.txt` が全 Disallow になり、各ページに `noindex` が入る。
**公開の準備ができたら true にして組み直す。**
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml

from ..config import config_dir


@dataclass(frozen=True)
class SiteConfig:
    name: str
    tagline: str
    description: str
    base_url: str          # 末尾スラッシュ無し。空なら絶対URLを出さない
    indexable: bool
    publisher: str
    analytics_token: str
    # 問い合わせ先。**空のままだと問い合わせページが「準備中」になる**。
    # ASP（アフィリエイト）の提携審査では、連絡先の有無をほぼ必ず見られる。
    contact_email: str = ""

    @property
    def has_url(self) -> bool:
        return bool(self.base_url)

    def abs_url(self, path: str) -> str:
        """サイトルートからの相対パス → 絶対URL。`base_url` が無ければ空。"""
        if not self.has_url:
            return ""
        return f"{self.base_url.rstrip('/')}/{path.lstrip('/')}"


def load_site_config(path: Path | None = None) -> SiteConfig:
    p = path or (config_dir() / "site.yaml")
    raw = yaml.safe_load(p.read_text(encoding="utf-8")) if p.exists() else {}
    raw = raw or {}
    return SiteConfig(
        name=str(raw.get("name") or "").strip(),
        tagline=str(raw.get("tagline") or "").strip(),
        description=" ".join(str(raw.get("description") or "").split()),
        base_url=str(raw.get("base_url") or "").strip().rstrip("/"),
        indexable=bool(raw.get("indexable", False)),
        publisher=str(raw.get("publisher") or "").strip(),
        analytics_token=str(raw.get("cloudflare_analytics_token") or "").strip(),
        contact_email=str(raw.get("contact_email") or "").strip(),
    )
