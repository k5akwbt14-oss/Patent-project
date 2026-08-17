"""記事サイトの生成（`site/`）のテスト。

守りたいのは3点:
1. **生HTMLを通さない**（本文は人が書くが、貼り付けたタグが素で出ると事故になる）
2. **広告表示の無いCTAを公開しない**（ステマ規制。書き忘れを構造で止める）
3. **図の参照が外れたら見える形で残す**（黙って消えると、無い図に言及した本文だけが残る）
"""
from __future__ import annotations

import pytest

from patentpipe.site import build as sb
from patentpipe.site.markdown import Figure, front_matter, render


# --- 記法 -------------------------------------------------------------------

def test_headings_and_toc():
    h, toc = render("# 題\n\n## 節A\n\n本文\n\n## 節B\n")
    assert "<h1" in h and h.count("<h2") == 2
    assert [t for _, _, t in toc] == ["節A", "節B"]
    assert "<p>本文</p>" in h


def test_raw_html_is_escaped():
    h, _ = render('<script>alert(1)</script> と <b>太字</b>')
    assert "<script>" not in h and "&lt;script&gt;" in h
    assert "<b>" not in h


def test_link_scheme_is_restricted():
    """`javascript:` を通さない。ラベルだけ残す。"""
    h, _ = render("[押す](javascript:alert(1)) と [外](https://example.com)")
    assert "javascript:" not in h
    assert 'href="https://example.com"' in h


def test_inline_marks():
    h, _ = render("**強い** と `code` と {{42%}}")
    assert "<strong>強い</strong>" in h
    assert "<code>code</code>" in h
    assert '<span class="num">42%</span>' in h


def test_table_with_alignment():
    h, _ = render("| 事業 | 件数 |\n|---|---:|\n| テープ | 100 |\n")
    assert "<table>" in h and "ta-right" in h
    assert "<td class=\"ta-left\">テープ</td>" in h


def test_lists_do_not_merge():
    h, _ = render("- a\n- b\n\n1. c\n2. d\n")
    assert h.count("<ul>") == 1 and h.count("<ol>") == 1


def test_figure_is_inserted_with_links():
    f = Figure(key="g01", src="figures/g01.png", svg="figures/g01.svg",
               csv="data/g1_あ.csv", title="図1", caption="説明")
    h, _ = render("@fig g01", {"g01": f})
    assert 'src="figures/g01.png"' in h and "図1" in h and "説明" in h
    # 日本語のファイル名はパーセントエンコードする
    assert "data/g1_%E3%81%82.csv" in h


def test_missing_figure_is_visible_not_silent():
    """生成に失敗した図を黙って消さない。本文だけが残ると読者に嘘をつく。"""
    h, _ = render("@fig g99")
    assert "g99" in h and "missing" in h


def test_note_block():
    h, _ = render("@note 分類は2019年で切れる")
    assert 'class="note"' in h and "2019年" in h


def test_front_matter_split():
    meta, body = front_matter("---\ntitle: あ\n---\n本文\n")
    assert meta["title"] == "あ" and body.strip() == "本文"


def test_no_front_matter_is_fine():
    meta, body = front_matter("本文だけ")
    assert meta == {} and body == "本文だけ"


# --- CTA（広告表示） ---------------------------------------------------------

def test_cta_without_disclosure_is_refused():
    """広告表示（ステマ規制）の書き忘れをビルドで止める。"""
    with pytest.raises(ValueError, match="disclosure"):
        sb._cta_html({"heading": "見出し", "buttons": [{"text": "見る", "href": "#"}]})


def test_cta_renders_label_and_rel():
    h = sb._cta_html({
        "label": "広告", "heading": "見出し", "body": "説明",
        "buttons": [{"text": "見る", "href": "https://example.com", "note": "補足"}],
        "disclosure": "本記事にはアフィリエイト広告を含みます。"})
    assert "広告" in h and "アフィリエイト広告" in h
    # 検索エンジン向けにも広告リンクだと申告する
    assert 'rel="sponsored nofollow noopener"' in h


def test_no_cta_renders_nothing():
    assert sb._cta_html(None) == ""


def test_disabled_cta_renders_nothing():
    """URLが決まるまでは出さない。本文はMarkdownに残したまま止められること。"""
    assert sb._cta_html({"enabled": False, "heading": "見出し",
                         "disclosure": "広告です"}) == ""


def test_placeholder_href_is_refused():
    """押せないボタンを本番に出さない。`#` のまま有効化したら止める。"""
    with pytest.raises(ValueError, match="実URL"):
        sb._cta_html({"heading": "h", "disclosure": "広告です",
                      "buttons": [{"text": "見る", "href": "#"}]})


# --- サイト設定と配信用ファイル ---------------------------------------------

def cfg(**kw):
    from patentpipe.site.config import SiteConfig

    base = dict(name="発明の地図", tagline="t", description="d",
                base_url="", indexable=False, publisher="", analytics_token="")
    base.update(kw)
    return SiteConfig(**base)


def test_real_site_config_loads():
    from patentpipe.site.config import load_site_config

    c = load_site_config()
    assert c.name, "config/site.yaml にサイト名が無い"


def test_noindex_while_not_indexable():
    h = sb._shell(cfg(), "題", "<main></main>", depth=0, path="")
    assert 'content="noindex, nofollow"' in h


def test_absolute_urls_are_omitted_without_base_url():
    """ドメイン未設定のうちは canonical / og:url を出さない。

    間違ったURLを検索エンジンに覚えられると、後から直すのに時間がかかる。
    """
    h = sb._shell(cfg(), "題", "<main></main>", depth=0, path="articles/x/", ogp="ogp.png")
    assert "canonical" not in h and "og:url" not in h and "og:image" not in h


def test_absolute_urls_appear_with_base_url():
    h = sb._shell(cfg(base_url="https://example.com", indexable=True),
                  "題", "<main></main>", depth=0, path="articles/x/", ogp="ogp.png")
    assert 'href="https://example.com/articles/x/"' in h
    assert 'content="https://example.com/ogp.png"' in h
    assert "noindex" not in h


def test_robots_blocks_everything_while_preparing(tmp_path):
    from patentpipe.site import publish

    publish.write_robots(tmp_path, cfg())
    assert "Disallow: /" in (tmp_path / "robots.txt").read_text(encoding="utf-8")


def test_sitemap_is_not_written_without_domain(tmp_path):
    from patentpipe.site import publish

    assert publish.write_sitemap(tmp_path, cfg(indexable=True), [("", "2026-08-17")]) is False
    assert not (tmp_path / "sitemap.xml").exists()


def test_sitemap_is_written_when_public(tmp_path):
    from patentpipe.site import publish

    c = cfg(base_url="https://example.com", indexable=True)
    assert publish.write_sitemap(tmp_path, c, [("", "2026-08-17"),
                                               ("articles/x/", "2026-08-01")]) is True
    xml = (tmp_path / "sitemap.xml").read_text(encoding="utf-8")
    assert "https://example.com/" in xml and "https://example.com/articles/x/" in xml


def test_csp_allows_analytics_only_when_configured(tmp_path):
    from patentpipe.site import publish

    publish.write_headers(tmp_path, cfg())
    assert "cloudflareinsights" not in (tmp_path / "_headers").read_text(encoding="utf-8")
    publish.write_headers(tmp_path, cfg(analytics_token="abc"))
    assert "cloudflareinsights" in (tmp_path / "_headers").read_text(encoding="utf-8")


# --- 記事の本体 -------------------------------------------------------------

def test_real_article_builds(tmp_path):
    """同梱の記事が最後まで組めること（図が無い環境でも落ちない番人）。"""
    out = sb.build_site(tmp_path)
    page = (out / "articles" / "nitto-denko" / "index.html").read_text(encoding="utf-8")
    assert "日東電工" in page
    for f in ("index.html", "404.html", "robots.txt", "_headers", "favicon.svg",
              "assets/style.css"):
        assert (out / f).exists(), f"{f} が出ていない"
