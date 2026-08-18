"""記事本文（Markdownの部分集合）→ HTML。

## なぜ自前で書くのか
外部のMarkdownライブラリを入れない。理由は2つ:

1. **本番でLLMを叩かないのと同じ理屈で、配信物の生成に読めない依存を挟みたくない。**
   記事のHTMLは「何がどう変換されたか」を全部説明できる状態にしておく
2. 使う記法は**この記事のために決めた分だけ**でよい。汎用Markdownの全機能は要らないし、
   生HTMLの通し（`allow_html`）は事故のもとなので最初から塞いでおく

## 対応する記法
    # 見出し1 / ## 見出し2 / ### 見出し3
    段落（空行区切り）
    - 箇条書き / 1. 番号付き
    > 引用
    | 表 | ヘッダ |    （2行目が |---|---| の形なら表として扱う）
    ---                （区切り線）
    **強調** / `コード` / [リンク](url)
    @fig g01           （図を挿入。図のメタは呼び出し側が渡す）
    @note …            （但し書きのボックス。データの限界を書く場所）
    @lead …            （リード文。1本だけ）

**生のHTMLは通さない。** 入力の `<` `>` `&` は必ずエスケープする。
"""
from __future__ import annotations

import html
import re
from dataclasses import dataclass


@dataclass
class Figure:
    """本文に差し込む図。`@fig <key>` で参照する。"""

    key: str          # "g01"
    src: str          # 画像のパス（サイトルートからの相対）
    svg: str = ""     # ベクタ版のパス
    csv: str = ""     # 元データのパス
    title: str = ""
    caption: str = "" # 図の下に出る説明（母集団・期間・読み方）


_INLINE_CODE = re.compile(r"`([^`]+)`")
_BOLD = re.compile(r"\*\*([^*]+)\*\*")
_LINK = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")
# 本文中の数字を目立たせる。`{{42%}}` のように書く
_HILITE = re.compile(r"\{\{([^}]+)\}\}")


def _inline(text: str) -> str:
    """行内の記法。**エスケープしてから**置換する（順序を逆にすると生HTMLが通る）。"""
    out = html.escape(text, quote=False)
    out = _INLINE_CODE.sub(lambda m: f"<code>{m.group(1)}</code>", out)
    out = _BOLD.sub(lambda m: f"<strong>{m.group(1)}</strong>", out)
    out = _HILITE.sub(lambda m: f'<span class="num">{m.group(1)}</span>', out)
    # リンク先は http(s) と相対パスだけ許す（javascript: を通さない）
    def link(m):
        label, url = m.group(1), m.group(2)
        if not re.match(r"^(https?://|/|\./|\.\./|#)", url):
            return label
        return f'<a href="{html.escape(url, quote=True)}">{label}</a>'
    return _LINK.sub(link, out)


def _url(path: str) -> str:
    """相対パスをhref/srcに入る形にする。

    CSVのファイル名に日本語が入る（`g1_セグメント別….csv`）。素で書くと
    ブラウザは開けても、配信側やリンクチェッカで壊れることがあるので
    パーセントエンコードしておく。`/` は残す。
    """
    from urllib.parse import quote

    return html.escape(quote(path, safe="/._-"), quote=True)


def _figure_html(f: Figure) -> str:
    links = []
    if f.svg:
        links.append(f'<a href="{_url(f.svg)}">SVG</a>')
    if f.csv:
        links.append(f'<a href="{_url(f.csv)}">元データ(CSV)</a>')
    tail = f'<span class="figlinks">{" ／ ".join(links)}</span>' if links else ""
    title = f'<span class="figtitle">{html.escape(f.title)}</span>' if f.title else ""
    cap = html.escape(f.caption) if f.caption else ""
    # `data-zoom` は拡大表示（`assets/app.js`）が開く実体。ベクタがあれば
    # そちらを渡す。スマホで軸ラベルが潰れて読めない、という指摘への回答で、
    # **JSが動かないときは何も起きない**（figcaption の SVG リンクが残っている）。
    zoom = f' data-zoom="{_url(f.svg)}"' if f.svg else ""
    return (f'<figure id="{html.escape(f.key, quote=True)}">'
            f'<img src="{_url(f.src)}"{zoom} alt="{html.escape(f.title)}" loading="lazy">'
            f'<figcaption>{title}{cap}{tail}</figcaption></figure>')


def _table_html(rows: list[str]) -> str:
    def cells(line: str) -> list[str]:
        return [c.strip() for c in line.strip().strip("|").split("|")]

    head = cells(rows[0])
    # 3行目以降が本体（2行目は |---|---| の区切り）
    body = [cells(r) for r in rows[2:]]
    # 区切り行の `:` で寄せを決める（数字の列は右寄せにしたい）
    aligns = []
    for spec in cells(rows[1]):
        if spec.endswith(":") and spec.startswith(":"):
            aligns.append("center")
        elif spec.endswith(":"):
            aligns.append("right")
        else:
            aligns.append("left")

    def td(tag: str, vals: list[str]) -> str:
        out = []
        for i, v in enumerate(vals):
            a = aligns[i] if i < len(aligns) else "left"
            out.append(f'<{tag} class="ta-{a}">{_inline(v)}</{tag}>')
        return "<tr>" + "".join(out) + "</tr>"

    return ('<div class="tablewrap"><table><thead>' + td("th", head) + "</thead><tbody>"
            + "".join(td("td", r) for r in body) + "</tbody></table></div>")


def render(text: str, figures: dict[str, Figure] | None = None,
           contact: str = "") -> tuple[str, list[tuple[int, str, str]]]:
    """Markdown（部分集合）→ (HTML, 見出しの目次)。

    目次は `[(レベル, id, 見出し文字列), ...]`。h2 だけを拾って記事の頭に置く用途。

    contact : `@contact` を置き換えるメールアドレス。**空なら「準備中」と出す**。
              本文にアドレスを直接書かせないのは、変えるときの直し漏れを防ぐため
              （設定は `config/site.yaml` の1箇所だけにする）。
    """
    figures = figures or {}
    lines = text.replace("\r\n", "\n").split("\n")
    out: list[str] = []
    toc: list[tuple[int, str, str]] = []
    para: list[str] = []
    listbuf: list[str] = []
    listtag = ""
    quotebuf: list[str] = []
    used_ids: set[str] = set()

    def flush_para():
        nonlocal para
        if para:
            out.append("<p>" + _inline(" ".join(para)) + "</p>")
            para = []

    def flush_list():
        nonlocal listbuf, listtag
        if listbuf:
            items = "".join(f"<li>{_inline(x)}</li>" for x in listbuf)
            out.append(f"<{listtag}>{items}</{listtag}>")
            listbuf, listtag = [], ""

    def flush_quote():
        nonlocal quotebuf
        if quotebuf:
            out.append("<blockquote><p>" + _inline(" ".join(quotebuf)) + "</p></blockquote>")
            quotebuf = []

    def flush_all():
        flush_para(); flush_list(); flush_quote()

    def heading_id(t: str) -> str:
        base = re.sub(r"[^\w぀-ヿ一-鿿-]+", "-", t).strip("-").lower() or "s"
        hid, i = base, 2
        while hid in used_ids:
            hid, i = f"{base}-{i}", i + 1
        used_ids.add(hid)
        return hid

    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()

        if not stripped:
            flush_all()
            i += 1
            continue

        # 表: 次の行が |---|---| なら表の開始
        if (stripped.startswith("|") and i + 1 < len(lines)
                and re.match(r"^\|[\s:|-]+\|$", lines[i + 1].strip())):
            flush_all()
            block = [stripped, lines[i + 1].strip()]
            i += 2
            while i < len(lines) and lines[i].strip().startswith("|"):
                block.append(lines[i].strip())
                i += 1
            out.append(_table_html(block))
            continue

        if stripped.startswith("@fig "):
            flush_all()
            key = stripped[5:].strip()
            f = figures.get(key)
            # 図が無いのに参照している＝生成に失敗している。黙って消さず、見える形で残す
            out.append(_figure_html(f) if f else
                       f'<p class="missing">［図 {html.escape(key)} が生成されていません］</p>')
            i += 1
            continue

        if stripped.startswith("@note "):
            flush_all()
            body = [stripped[6:].strip()]
            i += 1
            while i < len(lines) and lines[i].strip() and not lines[i].strip().startswith("@"):
                body.append(lines[i].strip())
                i += 1
            out.append('<aside class="note">' + "".join(
                f"<p>{_inline(b)}</p>" for b in " ".join(body).split("  ")) + "</aside>")
            continue

        if stripped == "@contact":
            flush_all()
            if contact:
                url = html.escape(f"mailto:{contact}", quote=True)
                out.append(f'<p class="contact"><a href="{url}">'
                           f'{html.escape(contact)}</a></p>')
            else:
                # 連絡先が無いまま「お問い合わせ」ページを出すと、
                # 問い合わせられないお問い合わせページになる。
                # **読者には落ち着いた文面**を出し、書き手には build のログで強く警告する
                # （赤いエラー文が本番に出たままになるほうが事故として大きい）。
                out.append('<aside class="note"><p>現在、問い合わせ先のメール'
                           'アドレスを準備しています。もうしばらくお待ちください。'
                           '</p></aside>')
            i += 1
            continue

        if stripped.startswith("@lead "):
            flush_all()
            out.append(f'<p class="lead">{_inline(stripped[6:].strip())}</p>')
            i += 1
            continue

        if stripped == "---":
            flush_all()
            out.append("<hr>")
            i += 1
            continue

        m = re.match(r"^(#{1,4})\s+(.*)$", stripped)
        if m:
            flush_all()
            level = len(m.group(1))
            title = m.group(2).strip()
            hid = heading_id(title)
            out.append(f'<h{level} id="{hid}">{_inline(title)}</h{level}>')
            if level == 2:
                toc.append((level, hid, title))
            i += 1
            continue

        m = re.match(r"^[-*]\s+(.*)$", stripped)
        if m:
            flush_para(); flush_quote()
            if listtag and listtag != "ul":
                flush_list()
            listtag = "ul"
            listbuf.append(m.group(1))
            i += 1
            continue

        m = re.match(r"^\d+[.)]\s+(.*)$", stripped)
        if m:
            flush_para(); flush_quote()
            if listtag and listtag != "ol":
                flush_list()
            listtag = "ol"
            listbuf.append(m.group(1))
            i += 1
            continue

        if stripped.startswith(">"):
            flush_para(); flush_list()
            quotebuf.append(stripped.lstrip("> ").strip())
            i += 1
            continue

        flush_list(); flush_quote()
        para.append(stripped)
        i += 1

    flush_all()
    return "\n".join(out), toc


def front_matter(text: str) -> tuple[dict, str]:
    """先頭の `---` で囲まれたYAMLを設定として切り出す。"""
    import yaml

    t = text.replace("\r\n", "\n")
    if not t.startswith("---\n"):
        return {}, t
    end = t.find("\n---\n", 4)
    if end < 0:
        return {}, t
    return yaml.safe_load(t[4:end]) or {}, t[end + 5:]
