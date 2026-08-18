"""`content/` + `output/article/` → `site/` を組む。"""
from __future__ import annotations

import html
import shutil
from dataclasses import dataclass
from pathlib import Path

from ..config import repo_root
from . import assets, publish
from .config import SiteConfig, load_site_config
from .markdown import Figure, front_matter, render


@dataclass
class Article:
    slug: str
    title: str
    kicker: str
    lead: str
    updated: str
    body_html: str
    toc: list[tuple[int, str, str]]
    sources: list[str]
    figures: list[Figure]
    cta: dict | None = None
    thumb_key: str = ""
    # 記事が扱う会社のロゴ。**他社の商標**なので、置くときは必ず
    # `subject_logo_credit` に帰属を書く（`_article_html` が併記する）。
    # 掲載は「どの会社の記事か」を示す引用であって、提携や公認を示すものではない。
    # 読者がそう誤解しない大きさ・位置に留めること。★既定値ありの項目なので末尾に置く
    subject_logo: str = ""
    subject_logo_credit: str = ""

    @property
    def url(self) -> str:
        return f"articles/{self.slug}/"

    @property
    def thumb(self) -> str:
        """一覧に出す見本画像。写真のないメディアなので、記事の顔は図版にする。

        既定は図版キーの並び順で1枚目だが、それは**ファイル名の順**であって
        記事の中の順番ではない（`c01` が `g01` より先に来る）。
        front matter に `thumb: g02` と書けばその図を使う。
        """
        if not self.figures:
            return ""
        pick = next((f for f in self.figures if f.key == self.thumb_key),
                    self.figures[0])
        return f"{self.url}{pick.src}"


def _cta_html(cta: dict | None) -> str:
    """記事末尾の収益導線。

    **`disclosure` が無い CTA は出さない。** 2023年10月施行のステルスマーケティング
    規制（景品表示法の指定告示）で、広告であることを一般消費者が判別できる形で
    表示する義務がある。表示を書き忘れたまま公開する事故を、構造として防ぐ。

    `enabled: false` のときは丸ごと出さない。**リンク先が決まっていないのに
    ブロックだけ出すと、押せないボタンが本番に出る。** 本文はMarkdownに残したまま、
    出力だけ止められるようにしてある（URLが決まったら1行戻すだけ）。
    """
    if not cta or not cta.get("enabled", True):
        return ""
    disclosure = str(cta.get("disclosure") or "").strip()
    if not disclosure:
        raise ValueError("cta に disclosure（広告である旨の表示）が無い。"
                         "ステマ規制対応として必須なので、書くまで公開しない")
    btns = ""
    for b in (cta.get("buttons") or []):
        href = str(b.get("href", "")).strip()
        if not href or href == "#":
            raise ValueError(
                "cta のボタンに実URLが入っていない。押せないボタンを本番に出さない。"
                "URLが決まるまでは cta.enabled を false にしておくこと")
        btns += (f'<a class="cta-btn" href="{html.escape(href, quote=True)}"'
                 f' rel="sponsored nofollow noopener" target="_blank">'
                 f'{html.escape(str(b.get("text", "")))}</a>')
        if b.get("note"):
            btns += f'<span class="cta-note">{html.escape(str(b["note"]))}</span>'
    return (f'<aside class="cta">'
            f'<p class="cta-label">{html.escape(str(cta.get("label", "広告")))}</p>'
            f'<h2 class="cta-h">{html.escape(str(cta.get("heading", "")))}</h2>'
            f'<p>{html.escape(str(cta.get("body", "")))}</p>'
            f'<div class="cta-actions">{btns}</div>'
            f'<p class="cta-disclosure">{html.escape(disclosure)}</p></aside>')


# ---------------------------------------------------------------------------
# テンプレート
# ---------------------------------------------------------------------------

def _shell(cfg: SiteConfig, title: str, body: str, depth: int,
           description: str = "", path: str = "", ogp: str = "",
           abs_root: bool = False) -> str:
    """全ページ共通の外側。`depth` はサイトルートまでの階層数（相対パス用）。

    絶対URLが要る要素（canonical / og:url / og:image）は
    **`base_url` が設定されているときだけ**出す（`site/config.py` の理由）。

    `abs_root=True` はCSS・favicon・ナビのリンクを `/` 始まりで書く。**404専用**。
    404は `/articles/存在しない/` のような任意の深さのURLで返るので、相対パスだと
    `assets/style.css` を解決できず**素のHTMLが出る**（配信して初めて分かる事故）。
    """
    up = "/" if abs_root else "../" * depth
    # トップ自身では up が空になり `href=""` になる。ブラウザは同じURLとして扱うので
    # **押しても何も起きないリンク**に見える（点検スクリプトは `href="#"` しか見ない）。
    home = up or "./"
    e = lambda s: html.escape(s, quote=True)  # noqa: E731
    head = [f'<meta name="description" content="{e(description)}">' if description else ""]

    if not cfg.indexable:
        # 準備中は検索エンジンに拾わせない。robots.txt と二重にかける
        # （robots.txt はクロールを止めるだけで、既に知られたURLの索引は止まらない）
        head.append('<meta name="robots" content="noindex, nofollow">')
    if cfg.has_url and path:
        head.append(f'<link rel="canonical" href="{e(cfg.abs_url(path))}">')

    head += [
        '<meta property="og:type" content="article">',
        f'<meta property="og:title" content="{e(title)}">',
        f'<meta property="og:site_name" content="{e(cfg.name)}">',
        '<meta name="twitter:card" content="summary_large_image">',
    ]
    if description:
        head.append(f'<meta property="og:description" content="{e(description)}">')
    if cfg.has_url and path:
        head.append(f'<meta property="og:url" content="{e(cfg.abs_url(path))}">')
    if ogp:
        # og:image は絶対URLでないと多くのSNSが読まない。無ければ出さない
        if cfg.has_url:
            head.append(f'<meta property="og:image" content="{e(cfg.abs_url(ogp))}">')

    analytics = ""
    if cfg.analytics_token:
        # Cloudflare Web Analytics。Cookieを置かず個人を識別しない方式。
        # ★これ以外の外部スクリプトは入れない（_headers の CSP もそれ前提）
        analytics = ('<script defer src="https://static.cloudflareinsights.com/beacon.min.js"'
                     f' data-cf-beacon=\'{{"token": "{e(cfg.analytics_token)}"}}\'></script>')

    return f"""<!doctype html>
<html lang="ja">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title)}</title>
{chr(10).join(x for x in head if x)}
<link rel="icon" href="{up}favicon.svg" type="image/svg+xml">
<link rel="stylesheet" href="{up}assets/style.css">
<script src="{up}assets/app.js" defer></script>
</head>
<body>
<header class="masthead"><div class="wrap">
  <a class="logo" href="{home}">{html.escape(cfg.name)}</a>
  <span class="tag">{html.escape(cfg.tagline)}</span>
  <nav class="gnav">
    <a href="{home}">記事一覧</a>
    <a class="opt" href="{up}about/">このサイトについて</a>
    <a class="opt" href="{up}author/">運営者</a>
  </nav>
</div></header>
{body}
<footer><div class="wrap">
  <div class="fcols">
    <div class="fcol">
      <p class="h">ARTICLES</p>
      <a href="{home}">記事一覧</a>
    </div>
    <div class="fcol">
      <p class="h">ABOUT</p>
      <a href="{up}about/">このサイトについて</a>
      <a href="{up}author/">運営者</a>
      <a href="{up}contact/">お問い合わせ</a>
    </div>
    <div class="fcol">
      <p class="h">TERMS</p>
      <a href="{up}privacy/">プライバシーポリシー</a>
    </div>
    <div class="fcol">
      <p class="h">DATA</p>
      <span>特許庁「特許情報標準データ」</span>
      <span>特許庁「整理標準化データ」</span>
      <span>各社の有価証券報告書・決算資料</span>
    </div>
  </div>
  <div class="fine">
    <p>集計はローカルで行い、記事に載せた数字はすべて図の下のCSVから再現できます。</p>
    <p>本サイトの分析は公開データにもとづく独自の集計であり、取り上げた企業とは関係ありません。
       投資判断の材料として作成したものではありません。</p>
  </div>
  <p class="copy">{html.escape(cfg.name)}{f' ／ {html.escape(cfg.publisher)}' if cfg.publisher else ''}</p>
</div></footer>
{analytics}
</body>
</html>
"""


def _toc_html(toc: list[tuple[int, str, str]]) -> str:
    if len(toc) < 3:
        return ""
    items = "".join(f'<li><a href="#{hid}">{html.escape(t)}</a></li>' for _, hid, t in toc)
    return f'<nav class="toc"><p>この記事の内容</p><ol>{items}</ol></nav>'


def _subject_logo_html(a: Article) -> str:
    """記事が扱う会社のロゴ。**帰属の但し書きとセットでしか出さない。**

    他社の商標を記事の頭に置くと、提携や公認があるように読まれうる。とくにこの
    サイトはアフィリエイトを載せる前提なので、誤解の目を先に潰しておく必要がある。
    `subject_logo_credit` が空なら、ロゴ自体を出さない（書き忘れの事故を防ぐ）。
    """
    if not a.subject_logo or not a.subject_logo_credit:
        return ""
    # alt は空。直後の <span> に同じ但し書きが見える形で入っているので、
    # alt にも同文を入れると**読み上げが2回同じ文を読む**。
    return (f'<p class="subjectlogo">'
            f'<img src="{html.escape(a.subject_logo, quote=True)}" '
            f'alt="" loading="lazy">'
            f'<span>{html.escape(a.subject_logo_credit)}</span></p>\n')


def _article_html(cfg: SiteConfig, a: Article, ogp: str) -> str:
    src = ""
    if a.sources:
        lis = "".join(f"<li>{html.escape(s)}</li>" for s in a.sources)
        src = f'<h2 id="sources">出所とデータの作り方</h2><ul>{lis}</ul>'
    # 目次は広い画面では右の柱、狭い画面では本文の前に来る。
    # **DOM上は本文より後ろに置く**（読み上げとタブ移動で本文を先に届ける）。
    # 表示位置は CSS の grid で入れ替えている。
    toc = _toc_html(a.toc)
    # 読み進みのバー。**記事だけ**に置く（一覧や規約のページには要らない）。
    # 動かしているのは CSS のスクロールタイムラインだけで、JSは関わっていない。
    # 動きを止めている環境では scaleX(0) のまま＝出ない。
    body = f"""<div class="progress"></div>
<main><div class="wrap"><div class="layout">
<header class="ahead">
{_subject_logo_html(a)}<p class="label">{html.escape(a.kicker)}</p>
<h1>{html.escape(a.title)}</h1>
<p class="lead">{html.escape(a.lead)}</p>
<p class="byline"><span>特許庁 全出願データ分析</span><span>{html.escape(a.updated)}</span></p>
</header>
<article>
{a.body_html}
{_cta_html(a.cta)}
{src}
</article>
{f'<aside class="rail">{toc}</aside>' if toc else ''}
</div></div></main>"""
    return _shell(cfg, f"{a.title}｜{cfg.name}", body, depth=2,
                  description=a.lead, path=a.url, ogp=ogp)


def _sec_head(en: str, ja: str, count: str = "") -> str:
    """セクションの見出し。**英字を大きく、和文を小さく下に**。

    参照した通販サイト（Alpen Online）がこの形でセクションを立てていた。
    サイト名が英字になったので、こちらでも同じ作法が使える。
    `count` は右端に小さく出す補助情報（記事の本数など）。空なら出さない。
    """
    c = f'<span class="count">{html.escape(count)}</span>' if count else ""
    return (f'<div class="sec-head"><h2>'
            f'<span class="en">{html.escape(en)}</span>'
            f'<span class="ja">{html.escape(ja)}</span></h2>{c}</div>')


def _index_html(cfg: SiteConfig, arts: list[Article], ogp: str) -> str:
    """トップページ。

    構成は「帯 → 名乗り → 記事のカード → 読み方 → 運営者」。
    記事が1本しかない時期でも間が抜けないように、**先頭の記事だけカードを
    2列ぶんに広げる**（広い画面のみ。CSS の `.cards .feature`）。

    ★本数（「全1本」）は**3本たまるまで出さない**。一般の訪問者に見てもらったら
      「始めたばかりで止まったサイトに見える」と言われた。数は増えてから誇る。
    """
    cards = ""
    for i, a in enumerate(arts):
        thumb = (f'<img class="thumb" src="{a.thumb}" alt="" loading="lazy">'
                 if a.thumb else "")
        cls = "card feature" if i == 0 else "card"
        cards += (
            f'<a class="{cls}" href="{a.url}">{thumb}<div class="cbody">'
            f'<p class="label">{html.escape(a.kicker)}</p>'
            f'<h3>{html.escape(a.title)}</h3>'
            f'<p>{html.escape(a.lead[:110])}…</p>'
            f'<p class="meta">{html.escape(a.updated)}</p></div></a>')

    # 通販サイトが送料や返品条件を出している位置。
    # ★最初は「出所は公開データ／広告は広告と書く」と**約束**を並べていたが、
    #   一般の訪問者に見てもらったら「まだ何も読んでいないのに“怪しくないですよ”と
    #   先に言われている感じで身構えた」と言われたので、**やっていることの説明**に変えた。
    #   信頼の話は記事を読んだ後（下の HOW WE READ）で足りる。
    # ★ここに書けるのは実際にやっていることだけ。増やすときは中身を先に作ること。
    strip = ('<div class="strip"><div class="wrap">'
             '<span>特許庁の公開データを全件集計</span>'
             '<span>図にはCSVを添付</span>'
             '<span>個人で運営しています</span>'
             '</div></div>')

    # 「読み方」は content/pages/about.md の「気をつけていること」と同じ約束。
    # **片方だけ直すと食い違う**ので、直すときは両方を見ること。
    points = (
        '<div class="points">'
        '<div class="point"><span class="n">01</span><h3>数字を丸めない</h3>'
        '<p>集計の母集団と件数を、すべての図に書いています。'
        '図の下のCSVから同じ数字を出せます。</p></div>'
        '<div class="point"><span class="n">02</span><h3>無いものを無いと書く</h3>'
        '<p>手元のデータには限界があります。技術分類が付いていない期間は'
        'グラフを描かず、空白のまま出します。</p></div>'
        '<div class="point"><span class="n">03</span><h3>推測を事実と混ぜない</h3>'
        '<p>会社が言っていないことは「言っていない」と書きます。'
        '二次情報は、そうと分かるように書きます。</p></div>'
        '</div>')

    author = (
        '<div class="authorcard">'
        '<img src="favicon.svg" alt="" width="70" height="70">'
        '<div>'
        f'<h3>{html.escape(cfg.publisher)}</h3>'
        '<p>特許庁が公開しているバルクデータを手元のパソコンで全件集計して、'
        '図と記事にしています。個人で運営していて、特定の企業・団体からの'
        '依頼や資金提供は受けていません。</p>'
        '<p class="more"><a href="author/">運営者について</a></p>'
        '</div></div>')

    # 記事が1本しかない間は、2列ぶんに広げた1枚が右半分を空けたまま残る。
    # そのときだけ全幅にする（増えたら自動で通常のグリッドへ戻る）。
    solo = " solo" if len(arts) == 1 else ""

    body = f"""{strip}
<main class="home">
<div class="wrap">
<section class="hero">
  <h1>{html.escape(cfg.name)}</h1>
  <p>{html.escape(cfg.description)}</p>
</section>
{_sec_head("ARTICLES", "記事", f"全{len(arts)}本" if len(arts) >= 3 else "")}
<section class="cards{solo}">{cards}</section>
</div>
<section class="band"><div class="wrap">
{_sec_head("HOW WE READ", "このサイトの読み方")}
{points}
</div></section>
<div class="wrap">
{_sec_head("ABOUT", "運営者")}
{author}
</div>
</main>"""
    return _shell(cfg, cfg.name, body, depth=0,
                  description=cfg.description, path="", ogp=ogp)


def _page_html(cfg: SiteConfig, title: str, body_html: str, url: str,
               updated: str) -> str:
    """記事ではない固定ページ（このサイトについて／規約類）。

    記事と同じ版面だが、目次・図・CTAは持たない。**アフィリエイトの提携審査では
    この種のページの有無をほぼ必ず見られる**ので、記事より先に用意しておく。
    """
    stamp = f'<p class="byline"><span>最終更新 {html.escape(updated)}</span></p>' if updated else ""
    body = f"""<main><div class="wrap"><div class="layout">
<header class="ahead">
<h1>{html.escape(title)}</h1>
{stamp}
</header>
<article>
{body_html}
</article>
</div></div></main>"""
    return _shell(cfg, f"{title}｜{cfg.name}", body, depth=1,
                  description="", path=url)


def _404_html(cfg: SiteConfig) -> str:
    body = """<main><div class="wrap">
<section class="hero">
  <h1>そのページはありません</h1>
  <p>URLが変わったか、まだ公開していない記事かもしれません。
     <a href="/">記事の一覧</a>から探してください。</p>
</section>
</div></main>"""
    return _shell(cfg, f"ページが見つかりません｜{cfg.name}", body, depth=0,
                  abs_root=True)


# ---------------------------------------------------------------------------
# 図の収集
# ---------------------------------------------------------------------------

def _collect_figures(slug: str, captions: dict[str, str]) -> tuple[list[Figure], dict[str, Figure]]:
    import re

    src_dir = repo_root() / "output" / "article" / slug / "figures"
    csv_dir = repo_root() / "output" / "article" / slug / "csv"
    figs: list[Figure] = []
    if not src_dir.exists():
        return figs, {}
    for png in sorted(src_dir.glob("*.png")):
        key = png.stem.split("_")[0]           # "g01_segment_share" → "g01"
        svg = png.with_suffix(".svg")
        # CSVは図版キー（`G1` / `C1`）由来で 0 埋めなし（`g1_….csv`）。
        # 画像ファイル名は並び順のため 0 埋め（`g01_…`）。ここで橋渡しする。
        m = re.match(r"^([a-z]+)0*(\d+)$", key)
        pat = f"{m.group(1)}{m.group(2)}_*.csv" if m else f"{key}_*.csv"
        hits = sorted(csv_dir.glob(pat))
        # ★同じキーのCSVが2本以上あったら**止める**。
        #   図の題を変えるとファイル名も変わり、古い方が `output/` に残る。
        #   glob の先頭を黙って採ると、図に**古い集計のCSV**が紐づく。
        #   実際に C1 で起きた（記事本文は2018–22年の1,014件、リンク先は2013年で
        #   終わる別集計）。図の下のCSVで数字を再現できることがこのサイトの看板なので、
        #   静かに間違えるより公開を止める方を選ぶ。
        if len(hits) > 1:
            names = "、".join(p.name for p in hits)
            raise ValueError(
                f"図 {key} に対応するCSVが{len(hits)}本ある: {names}\n"
                f"  古い方を {csv_dir} から消すこと"
                f"（図の題を変えたときの残骸である可能性が高い）")
        csv = hits[0] if hits else None
        figs.append(Figure(
            key=key,
            src=f"figures/{png.name}",
            svg=f"figures/{svg.name}" if svg.exists() else "",
            csv=f"data/{csv.name}" if csv else "",
            title=captions.get(f"{key}_title", ""),
            caption=captions.get(key, ""),
        ))
    return figs, {f.key: f for f in figs}


def _copy_assets(slug: str, out: Path) -> None:
    """`output/article/<slug>/` の図とCSVを、記事のディレクトリへ**鏡写しにする**。

    ★足すだけでなく、**先に消してから入れる**。足すだけにしていたため、
    図の題を変えて名前が変わったCSVが `site/` に残り続けていた
    （`g2_利益構成と特許構成の対比.csv` は `output/` にもう無いのに配信されていた）。
    公開物に「どこからも参照されていない古い集計」が置かれるのは、
    数字の出所を売りにしている以上そのまま事故になる。
    """
    base = repo_root() / "output" / "article" / slug
    for sub, dst in (("figures", "figures"), ("csv", "data")):
        s = base / sub
        if not s.exists():
            continue
        d = out / dst
        if d.exists():
            shutil.rmtree(d)
        d.mkdir(parents=True, exist_ok=True)
        for f in s.iterdir():
            if f.is_file():
                shutil.copy2(f, d / f.name)


def _make_ogp(out_path: Path, **kw) -> str:
    """OGP画像を作る。作れなければ空を返す（記事の公開は止めない）。"""
    try:
        from . import ogp as ogp_mod
    except Exception:
        return ""
    try:
        if kw.get("site_only"):
            ogp_mod.generate_ogp_site(kw["site_name"], kw["tagline"], out_path)
        else:
            ogp_mod.generate_ogp(kw["title"], kw["kicker"], kw["site_name"], out_path)
    except Exception as e:  # noqa: BLE001
        print(f"[site] ⚠ OGP画像を作れなかった（記事は公開できる）: {e}")
        return ""
    return out_path.name


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------

def build_site(out_dir: Path | None = None, cfg: SiteConfig | None = None) -> Path:
    root = repo_root()
    out = out_dir or root / "site"
    cfg = cfg or load_site_config()
    content = root / "content" / "articles"
    if not content.exists():
        raise FileNotFoundError(f"記事が無い: {content}")

    (out / "assets").mkdir(parents=True, exist_ok=True)
    (out / "assets" / "style.css").write_text(assets.CSS, encoding="utf-8")
    # ★このサイト唯一のJS。目次の現在地と図の拡大だけで、演出には使っていない。
    #   CSPが `script-src 'self'` なので、インラインではなく**ファイルとして**置く。
    (out / "assets" / "app.js").write_text(assets.JS, encoding="utf-8")
    publish.write_favicon(out)

    arts: list[Article] = []
    pages: list[tuple[str, str]] = []
    for md in sorted(content.glob("*.md")):
        meta, body = front_matter(md.read_text(encoding="utf-8"))
        slug = meta.get("slug") or md.stem
        figs, fmap = _collect_figures(slug, meta.get("captions") or {})
        body_html, toc = render(body, fmap)
        # `updated: 2026-08-17` は YAML が date として読む。str に寄せてから使う
        # （html.escape に date を渡すと TypeError で落ちる）。
        a = Article(
            slug=slug,
            title=str(meta.get("title", slug)),
            kicker=str(meta.get("kicker", "")),
            lead=str(meta.get("lead", "")),
            updated=str(meta.get("updated", "")),
            body_html=body_html, toc=toc,
            sources=meta.get("sources") or [],
            figures=figs,
            cta=meta.get("cta"),
            thumb_key=str(meta.get("thumb", "")),
            subject_logo=str(meta.get("subject_logo", "")),
            subject_logo_credit=str(meta.get("subject_logo_credit", "")),
        )
        adir = out / "articles" / slug
        adir.mkdir(parents=True, exist_ok=True)
        _copy_assets(slug, adir)
        ogp = _make_ogp(adir / "ogp.png", title=a.title, kicker=a.kicker,
                        site_name=cfg.name)
        # og:image は**サイトルートからの相対パス**で渡す。ファイル名だけを渡すと
        # `base_url + "/ogp.png"` になり、記事ごとのOGP画像ではなく
        # トップの画像が共有されてしまう（base_url を入れるまで気づかなかった）。
        (adir / "index.html").write_text(
            _article_html(cfg, a, f"{a.url}{ogp}" if ogp else ""), encoding="utf-8")
        arts.append(a)
        pages.append((a.url, a.updated))
        print(f"[site] {a.url}  図{len(figs)}枚"
              + ("" if ogp else "  ※OGP画像なし"))

    # 固定ページ（このサイトについて／プライバシーポリシー／お問い合わせ）
    for md in sorted((root / "content" / "pages").glob("*.md")
                     if (root / "content" / "pages").exists() else []):
        meta, body = front_matter(md.read_text(encoding="utf-8"))
        slug = meta.get("slug") or md.stem
        body_html, _ = render(body, {}, contact=cfg.contact_email)
        title = str(meta.get("title", slug))
        updated = str(meta.get("updated", ""))
        url = f"{slug}/"
        d = out / slug
        d.mkdir(parents=True, exist_ok=True)
        (d / "index.html").write_text(
            _page_html(cfg, title, body_html, url, updated), encoding="utf-8")
        pages.append((url, updated))
        print(f"[site] {url}")
        if not cfg.contact_email and "@contact" in body:
            print("[site] ⚠ 連絡先（config/site.yaml の contact_email）が空。"
                  "お問い合わせページが「準備中」のまま出ている")

    arts.sort(key=lambda a: a.updated, reverse=True)
    site_ogp = _make_ogp(out / "ogp.png", site_only=True, site_name=cfg.name,
                         tagline=cfg.tagline)
    (out / "index.html").write_text(_index_html(cfg, arts, site_ogp), encoding="utf-8")
    (out / "404.html").write_text(_404_html(cfg), encoding="utf-8")
    pages.insert(0, ("", max((a.updated for a in arts), default="")))

    publish.write_robots(out, cfg)
    publish.write_headers(out, cfg)
    has_map = publish.write_sitemap(out, cfg, pages)

    print(f"[site] {out / 'index.html'}")
    if not cfg.has_url:
        print("[site] ※ ドメイン未設定（config/site.yaml の base_url）。"
              "canonical・og:url・sitemap は出していない")
    if not cfg.indexable:
        print("[site] ※ 検索エンジンには拾わせない設定（indexable: false）。"
              "全ページ noindex ＋ robots.txt 全Disallow")
    elif not has_map:
        print("[site] ※ sitemap.xml は出していない（base_url が無い）")
    return out
