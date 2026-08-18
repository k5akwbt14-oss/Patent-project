"""サイトの見た目。**技術系ニュースメディアの版面**に寄せてある。

参照したのは日経クロステック（xtech.nikkei.com）の 2025年版スタイルシート。
色・字送り・見出しの階層をそのまま真似たのではなく、**実際に配布されている
CSSカスタムプロパティを読んで**、この種のメディアが何を基準値にしているかを
確かめてから、こちらの版面に翻訳した:

- 地色は純白、文字は青みのある黒（#0f131a）。暖色系の生成りではない
- 本文は 16px / 行送り 1.8（**ウェイトは 2026-08-18 に 300→400 へ上げた**。下記）
- リンクと見出しの差し色は彩度の高い青（#0049e5）、注意は赤、CTAだけ橙
- 角丸は 8px / 4px、影はほぼ使わない。境界は 1px の淡いグレーで引く

図版（`viz/style.py`）の地色は #fcfcfb で、純白との差は視認できない範囲なので
図はそのまま載せている。**図の地色を変えるときはここも変えること。**

ダークモードは用意しない。図版が明るい地色で焼かれているので、
ページだけ暗くすると図が白い板として浮く。

2026-08-18 追記: **トップページと共通部分だけ**、通販サイト（Alpen Online /
store.alpen-group.jp）の見え方に寄せた。借りたのは版面の作法（英字の大見出し＋
和文の小見出し／全幅の帯でセクションを切る／カードのグリッド＋横長の「すべて見る」）で、
色も写真の使い方も持ち込んでいない。**記事本文の版面は触っていない**——
向こうは一覧から商品へ飛ばすための作りで、こちらは長文を読ませる作りだから。

2026-08-18 追記（フォントと動き）: 「もっと親しみやすく」「動きのあるサイトに」への答え。
- **書体は丸くせず、細さをやめた**（300→400）。本文の先頭を BIZ UDPGothic にしたのは、
  図版が既にこの書体で焼かれていて、寄せると図と地の文の食い違いが**減る**から。
  丸ゴシックは、件数と比率で信用を取る媒体では数字まで軽く見えるので本文には使わない。
- **動きは「触ったとき」と「画面に入った一度きり」だけ**。本文の段落は動かさない。
  数字のカウントアップはやらない（途中のフレームが全部“違う数字”になる）。
  全部 `prefers-reduced-motion: no-preference` の中と、`assets/app.js` が付ける
  `.js` クラスの下にある。**JSが落ちている・動きを止めている環境では、
  今までと同じ静的なページ**になる（隠したまま終わることは無い）。
"""
from __future__ import annotations

# --- 配色 -------------------------------------------------------------------
# 文字と罫線は上のメディア寄り、図と揃える必要がある値（アクセント等）は
# `viz/style.py` 側と役割で対応させている。
INK = "#0f131a"
INK_SECONDARY = "#596580"
# ★#8b93a3 から下げた（2026-08-18）。白地で 3.09:1、bg2 の上では 2.80:1 しかなく、
#   .74rem 前後の小さい文字（図の下のCSVリンク・日付・フッター）が
#   WCAG AA（4.5:1）に届いていなかった。#6e7789 は白地 4.61:1。
#   **これ以上明るくしないこと。** 一番効くのが図版リンクなので、薄さは信用に直結する。
INK_MUTED = "#6e7789"
LINE = "#dfe3eb"
BG_SECONDARY = "#f2f4f7"
ACCENT = "#0049e5"          # リンク・差し色
ACCENT_HOVER = "#000eb1"
ATTENTION = "#e62002"       # 警告・欠落
# ★#ed5300 から下げた。白抜き文字で 3.60:1 しかなく、
#   hover（#c74600 = 4.88:1）の方が読みやすいという逆転が起きていた。
CONVERSION = "#c74600"      # 収益導線のボタンだけに使う
MARKER = "#fff7ab"          # 本文中の数字のマーカー

CSS = f"""
@font-face {{
  /* 游ゴシックは Regular が細すぎて長文が読めない。**Medium を掴ませる**。
     ウェイト500として登録しておくと、body の font-weight:300 でも
     ブラウザは一番近いこの実体を選ぶ（Light に落ちない）。 */
  font-family: "Site Yu Gothic";
  font-weight: 500;
  src: local("Yu Gothic Medium"), local("YuGothic-Medium");
}}
@font-face {{
  font-family: "Site Yu Gothic";
  font-weight: bold;
  src: local("Yu Gothic Bold"), local("YuGothic-Bold");
}}

:root {{
  --ink: {INK};
  --ink2: {INK_SECONDARY};
  --muted: {INK_MUTED};
  --line: {LINE};
  --bg: #fff;
  --bg2: {BG_SECONDARY};
  --accent: {ACCENT};
  --accent-hover: {ACCENT_HOVER};
  --attention: {ATTENTION};
  --conversion: {CONVERSION};
  --marker: {MARKER};
  /* ★先頭は BIZ UDPGothic。**図版が既にこの書体で焼かれている**
     （`viz/__init__.py` のフォント候補の先頭）ので、本文を寄せると
     図と地の文の食い違いが減る。Windows 10 1809以降に標準搭載。
     字面が大きくふところが広い分、ヒラギノ/游ゴシックより柔らかく見える。
     Mac・iPhone には入っていないのでヒラギノに落ちる（後述の自前ホストは未実施）。 */
  --font-jp: "BIZ UDPGothic", "Hiragino Sans", "Site Yu Gothic", "Yu Gothic",
             "Noto Sans JP", system-ui, sans-serif;
  --font-en: system-ui, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
  --radius: .5rem;
  --radius-sm: .25rem;
  --content: 74rem;   /* ヘッダー・フッターの版面 */
  --main: 48rem;      /* 記事本体（図はここまで広げる） */
  --measure: 40rem;   /* 本文の一行の長さ */
  --rail: 17rem;      /* 目次の柱 */
}}
* {{ box-sizing: border-box; }}
html {{ -webkit-text-size-adjust: 100%; scroll-padding-top: 4.5rem; }}
body {{
  margin: 0;
  background: var(--bg);
  color: var(--ink);
  /* ★ウェイトを 300 → 400 に上げた（2026-08-18）。「もっと親しみやすく」への答えは
     書体を丸くすることではなく、**細さをやめること**だった。細い＋広い字間は
     「おしゃれで冷たい」方向にしか行かない。BIZ UDPGothic には 300 が無い。
     游ゴシックへ落ちたときも `@font-face` の Medium を掴む（下の経緯を参照）。 */
  font: 400 16px/1.8 var(--font-jp);
  letter-spacing: .02em;
  font-feature-settings: "palt" 1;
  overflow-wrap: anywhere;
  line-break: strict;
  -webkit-font-smoothing: subpixel-antialiased;
}}
a {{ color: var(--accent); text-underline-offset: 3px; }}
a:hover {{ color: var(--accent-hover); }}

/* ---- ヘッダー ------------------------------------------------------- */
.wrap {{ max-width: var(--content); margin: 0 auto; padding: 0 1.5rem; }}
.masthead {{
  position: sticky; top: 0; z-index: 200;
  background: var(--bg); border-bottom: 1px solid var(--line);
}}
.masthead .wrap {{
  display: flex; align-items: center; gap: 1rem;
  height: 3.5rem;
}}
.masthead .logo {{
  /* サイト名は英字のワードマーク（Patent Compass）。差し色の青で置く。
     通販サイトのロゴ（Alpen Online）と同じ扱いで、ここだけは色を持たせる。 */
  font-family: var(--font-en); font-weight: 800; font-size: 1.24rem;
  letter-spacing: .01em;
  color: var(--accent); text-decoration: none; white-space: nowrap;
}}
.masthead .logo:hover {{ color: var(--accent-hover); }}
.masthead .tag {{
  font-size: .75rem; color: var(--muted); line-height: 1.4;
  border-left: 1px solid var(--line); padding-left: 1rem;
}}
.masthead .gnav {{
  margin-left: auto; font-size: .8rem; white-space: nowrap;
  display: flex; gap: 1.3rem;
}}
.masthead .gnav a {{ text-decoration: none; font-weight: 600; color: var(--ink); }}
.masthead .gnav a:hover {{ color: var(--accent); }}
@media (max-width: 34rem) {{
  /* 狭い画面ではロゴと最小限のリンクだけ残す（横に流れて折り返すのを防ぐ） */
  .masthead .gnav a.opt {{ display: none; }}
}}
@media (max-width: 46rem) {{
  .masthead .tag {{ display: none; }}
}}

/* ---- 版面 ----------------------------------------------------------- */
main .wrap {{ padding-top: 2.4rem; padding-bottom: 4rem; }}
/* 記事は「見出し部（.ahead）／本文（article）／目次（.rail）」の3つ。
   狭い画面は 見出し→目次→本文 の縦並び、広い画面は目次を右の柱に立てる。
   HTMLの順番は 見出し→本文→目次（読み上げとタブ移動で本文を先に届ける）で、
   見え方だけを order と grid で入れ替えている。 */
.layout {{ display: flex; flex-direction: column; max-width: var(--main); }}
/* ★これが無いと**横スクロールが出る**。flex/grid の子は既定で min-width:auto の
   ため、`white-space:nowrap` の表を含む article が中身の幅まで広がってしまい、
   スマホで本文が画面からはみ出した（実際に切れた）。 */
.layout > * {{ min-width: 0; }}
.ahead {{ order: 0; }}
.rail {{ order: 1; }}
.layout article {{ order: 2; }}
@media (min-width: 68rem) {{
  .layout {{
    display: grid; max-width: none;
    grid-template-columns: var(--main) var(--rail);
    gap: 0 3.5rem; align-items: start;
  }}
  .ahead {{ grid-column: 1; grid-row: 1; }}
  .layout article {{ grid-column: 1; grid-row: 2; }}
  .rail {{ grid-column: 2; grid-row: 1 / span 2; position: sticky; top: 5rem; }}
}}

article > p, article > ul, article > ol, article > h2, article > h3,
article > h4, article > blockquote, article > .note, article > .missing {{
  max-width: var(--measure);
}}

/* ---- 記事の頭 ------------------------------------------------------- */
/* 記事が扱う会社のロゴ。★大きくしないこと。他社の商標なので、記事の主役の顔ではなく
   「どの会社の話か」の目印として置いている。帰属の但し書きを必ず横に添える
   （build.py の `_subject_logo_html` が、但し書きが無いときはロゴごと出さない）。 */
.subjectlogo {{
  margin: 0 0 1.6rem;
}}
.subjectlogo img {{
  height: 4.4rem; width: auto; max-width: 100%; display: block;
  margin: 0 0 .5rem;
}}
.subjectlogo span {{
  display: block;
  font-size: .68rem; color: var(--muted); line-height: 1.6;
  max-width: var(--measure);
}}
@media (max-width: 34rem) {{
  .subjectlogo img {{ height: 3.2rem; }}
}}

.label {{
  display: inline-block; margin: 0 0 1rem;
  padding: .18rem .6rem; border: 1px solid var(--accent);
  color: var(--accent); background: var(--bg);
  font-size: .74rem; font-weight: 600; line-height: 1.6;
  border-radius: var(--radius-sm); letter-spacing: .04em;
}}
h1 {{
  font-size: clamp(1.6rem, 3.6vw, 2rem); line-height: 1.5;
  margin: 0 0 1.2rem; font-weight: 700; letter-spacing: 0;
}}
.lead {{
  font-size: 1.06rem; color: var(--ink2); line-height: 1.85;
  margin: 0 0 1.6rem; max-width: var(--measure);
}}
.byline {{
  font-size: .78rem; color: var(--muted); font-family: var(--font-en);
  margin: 0 0 2.4rem; padding-bottom: 1.2rem;
  border-bottom: 2px solid var(--ink);
}}
.byline span + span::before {{ content: "／"; margin: 0 .5rem; color: var(--line); }}

/* ---- 目次 ----------------------------------------------------------- */
.toc {{
  background: var(--bg2); border-radius: var(--radius);
  padding: 1.1rem 1.3rem; margin: 0 0 2.6rem;
}}
.toc p {{
  margin: 0 0 .6rem; font-size: .72rem; color: var(--ink2);
  letter-spacing: .1em; font-weight: 700;
  padding-bottom: .5rem; border-bottom: 1px solid var(--line);
}}
.toc ol {{ margin: 0; padding: 0; list-style: none; counter-reset: toc; }}
.toc li {{
  font-size: .82rem; line-height: 1.6; margin-bottom: .55rem;
  counter-increment: toc; display: flex; gap: .5rem;
}}
.toc li::before {{
  content: counter(toc, decimal-leading-zero);
  font-family: var(--font-en); font-size: .7rem; color: var(--muted);
  padding-top: .12rem;
  /* 番号は絶対に折り返させない。flex の縮みに任せると
     2桁が縦に割れて「1 / 3」に見える（実際にそうなった）。 */
  flex: 0 0 auto; white-space: nowrap;
}}
.toc a {{ color: var(--ink); text-decoration: none; }}
.toc a:hover {{ color: var(--accent); }}
@media (min-width: 68rem) {{
  .toc {{ margin: 0; background: none; padding: 0; }}
  .toc p {{ font-size: .7rem; }}
}}

/* ---- 本文 ----------------------------------------------------------- */
h2 {{
  font-size: 1.4rem; line-height: 1.55; font-weight: 700;
  margin: 3.4rem 0 1.2rem; padding-left: .8rem;
  border-left: 4px solid var(--accent);
}}
h3 {{
  font-size: 1.12rem; line-height: 1.6; font-weight: 700;
  margin: 2.4rem 0 .8rem;
}}
p {{ margin: 0 0 1.6rem; }}
ul, ol {{ margin: 0 0 1.6rem; padding-left: 1.4rem; }}
li {{ margin-bottom: .5rem; }}
strong {{ font-weight: 700; }}
code {{
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
  font-size: .85em; background: var(--bg2); padding: .1em .36em;
  border-radius: var(--radius-sm);
}}
hr {{ border: 0; border-top: 1px solid var(--line); margin: 3rem 0; }}
blockquote {{
  margin: 0 0 1.6rem; padding: .2rem 0 .2rem 1.1rem;
  border-left: 3px solid var(--line); color: var(--ink2);
}}
blockquote p {{ margin: 0; }}

/* 本文中で強調したい数字 */
.num {{
  font-weight: 700;
  background: linear-gradient(transparent 60%, var(--marker) 60%);
  padding: 0 .1em;
}}

/* ---- 図 ------------------------------------------------------------- */
figure {{ margin: 2.6rem 0; }}
figure img {{
  width: 100%; height: auto; display: block;
  border: 1px solid var(--line); border-radius: var(--radius);
}}
figcaption {{
  font-size: .8rem; color: var(--ink2); line-height: 1.75; margin-top: .7rem;
}}
.figtitle {{
  display: block; font-weight: 700; color: var(--ink); margin-bottom: .25rem;
  font-size: .84rem;
}}
.figlinks {{
  display: block; margin-top: .5rem; font-size: .74rem; color: var(--muted);
  font-family: var(--font-en);
}}
.figlinks a {{ color: var(--muted); }}

/* ---- 表 ------------------------------------------------------------- */
.tablewrap {{ overflow-x: auto; margin: 0 0 2rem; }}
table {{ border-collapse: collapse; font-size: .86rem; min-width: 100%; }}
th, td {{
  padding: .5rem .9rem; border-bottom: 1px solid var(--line);
  line-height: 1.6; vertical-align: top;
  /* ★折り返しを許す。以前は全セル nowrap にしていて、会社概要のような
     文章のセルが**画面の外へ切れた**（横スクロールに逃げるので気づきにくい）。
     数字の列だけ下で nowrap に戻す。 */
  white-space: normal;
}}
thead th {{
  background: var(--bg2); color: var(--ink2);
  font-size: .76rem; font-weight: 700; text-align: left;
  border-bottom: 1px solid var(--line); white-space: nowrap;
}}
.ta-right {{ text-align: right; font-variant-numeric: tabular-nums;
             font-family: var(--font-en); white-space: nowrap; }}
.ta-center {{ text-align: center; white-space: nowrap; }}
/* markdown.py は左揃えにも `ta-left` を振る。既定と同じ見た目だが、
   クラスだけあってルールが無い状態にしない（表の揃えを直すときの探し先になる）。 */
.ta-left {{ text-align: left; }}
/* 1列目は見出し扱いの短い語が入る（「研究開発費」が2行に割れた）。
   長い語が来たときは .tablewrap の横スクロールに逃がす。 */
tbody td:first-child {{ white-space: nowrap; }}

/* ---- 但し書き ------------------------------------------------------- */
.note {{
  background: var(--bg2); border-radius: var(--radius);
  padding: 1rem 1.3rem; margin: 2rem 0;
  font-size: .84rem; color: var(--ink2); line-height: 1.8;
}}
.note p {{ margin: 0 0 .7rem; }}
.note p:last-child {{ margin: 0; }}
.missing {{ color: var(--attention); font-size: .86rem; }}

/* ---- 記事末尾の収益導線 ---------------------------------------------
   本文と地続きに見せない。「ここから先は広告」と分かる見た目にする。
   ステマ規制の要件は文言（disclosure）だが、見た目でも切っておく。 */
.cta {{
  max-width: var(--main);
  margin: 4rem 0 2rem; padding: 1.6rem 1.8rem;
  background: var(--bg2); border-radius: var(--radius);
  border-top: 3px solid var(--conversion);
}}
/* ★セレクタを `.cta p.cta-label` にしているのは、下の `.cta p` に色を
   上書きされて**濃い地色の上に濃い文字**になり、広告表示が消えたため（実際に消えた）。
   規制対応の表示なので、詳細度で確実に勝たせる。 */
.cta p.cta-label {{
  display: inline-block; margin: 0 0 .8rem; padding: .2rem .6rem;
  background: var(--ink); color: #fff; border-radius: var(--radius-sm);
  font-size: .72rem; font-weight: 700; letter-spacing: .1em; line-height: 1.6;
}}
.cta-h {{
  font-size: 1.15rem; line-height: 1.6; margin: 0 0 .8rem;
  border: 0; padding: 0; font-weight: 700;
}}
.cta p {{ font-size: .9rem; line-height: 1.85; margin: 0 0 1.2rem; color: var(--ink2); }}
.cta-actions {{ margin: 0 0 1.2rem; }}
.cta-btn {{
  display: inline-block; background: var(--conversion); color: #fff;
  padding: .75rem 1.6rem; border-radius: var(--radius); text-decoration: none;
  font-weight: 600; font-size: .95rem; line-height: 1.5;
}}
.cta-btn:hover {{ background: #9e3800; color: #fff; }}
.cta-note {{ display: block; margin-top: .6rem; font-size: .78rem; color: var(--ink2); }}
.cta p.cta-disclosure {{
  margin: 0; padding-top: .9rem; border-top: 1px solid var(--line);
  font-size: .76rem; line-height: 1.8; color: var(--ink2);
}}

/* ---- トップページ ---------------------------------------------------
   通販サイト（Alpen Online）の版面から借りたのは**3つだけ**:
     ① セクションを「英字の大見出し＋和文の小見出し」で立てる
     ② 全幅の帯でセクションを切る
     ③ 中身をカードのグリッドに並べ、下に横長の「すべて見る」を置く
   向こうは商品写真で押す作りだが、こちらの画像は図版なので、
   カードの顔は図版（記事の主役のグラフ）にしている。
   本文ページの版面（幅・行送り・見出し）はニュースメディア寄りのまま変えない。
   ★彩度の高い色は差し色（--accent）1色に留めること。図版が同じ青を使っているので、
     ページ側で色を増やすと図の青が「ただの装飾」に見える。 */
.hero {{ padding: 2.2rem 0 2.4rem; }}
.hero h1 {{
  font-family: var(--font-en); font-weight: 800; color: var(--accent);
  font-size: clamp(2.1rem, 6.5vw, 3.6rem); line-height: 1.1;
  letter-spacing: .01em; margin: 0 0 .9rem; max-width: none;
}}
.hero p {{ max-width: 42rem; color: var(--ink2); margin: 0; font-size: .95rem; }}

/* 帯。通販サイトが送料や返品条件を出している位置に、
   このサイトが読者に約束していること（出所・再現性・広告の扱い）を置く。 */
.strip {{ background: var(--accent); color: #fff; }}
.strip .wrap {{
  display: flex; flex-wrap: wrap; justify-content: center;
  gap: .4rem 2.2rem; padding-top: .75rem; padding-bottom: .75rem;
  font-size: .8rem; font-weight: 600; letter-spacing: .02em;
}}
.strip span {{ white-space: nowrap; }}

.sec-head {{
  display: flex; align-items: baseline; gap: .9rem;
  margin: 3.4rem 0 1.6rem; padding-bottom: .7rem;
  border-bottom: 2px solid var(--ink);
}}
.sec-head h2 {{
  margin: 0; padding: 0; border: 0; font-weight: 700;
  display: block; font-size: 1rem;
}}
.sec-head .en {{
  display: block; font-family: var(--font-en); font-weight: 800;
  color: var(--accent); font-size: clamp(1.5rem, 4.2vw, 2.1rem);
  line-height: 1.1; letter-spacing: .02em;
}}
.sec-head .ja {{
  display: block; margin-top: .3rem;
  font-size: .78rem; font-weight: 700; color: var(--ink2); letter-spacing: .08em;
}}
.sec-head .count {{
  margin-left: auto; font-size: .74rem; color: var(--muted);
  font-family: var(--font-en); white-space: nowrap;
}}

/* 記事のカード。図版が顔なので、画像は上に大きく取る。 */
.cards {{
  display: grid;
  /* ★min は min() で包む。素の minmax(19rem,1fr) は 19rem が**硬い下限**なので、
     320px の画面（.wrap の内側は 272px）でトラックがはみ出して横スクロールが出る。 */
  grid-template-columns: repeat(auto-fill, minmax(min(19rem, 100%), 1fr));
  gap: 1.8rem 1.6rem; margin: 0;
}}
.card {{
  display: flex; flex-direction: column; overflow: hidden;
  border: 1px solid var(--line); border-radius: var(--radius);
  background: var(--bg); text-decoration: none; color: inherit;
}}
.card:hover {{ border-color: var(--accent); }}
.card:hover h3 {{ color: var(--accent); }}
.card .thumb {{
  display: block; width: 100%; aspect-ratio: 16 / 10;
  object-fit: cover; object-position: top left;
  background: var(--bg2); border-bottom: 1px solid var(--line);
}}
.card .cbody {{ padding: 1.1rem 1.2rem 1.3rem; }}
/* ★色と字の大きさを**ここで書き直す**。`.card p`（下）は詳細度が同じで後ろにあるため、
   書かないとカード内の label だけ枠は青・文字は灰色という食い違いになる
   （`.cta p.cta-label` で同じ事故を踏んでいる）。 */
.card .label {{
  margin: 0 0 .55rem; color: var(--accent); font-size: .74rem; line-height: 1.6;
}}
.card h3 {{ font-size: 1.06rem; line-height: 1.55; margin: 0 0 .5rem; font-weight: 700; }}
.card p {{ font-size: .84rem; color: var(--ink2); margin: 0; line-height: 1.8; }}
.card .meta {{
  margin-top: .9rem; font-size: .72rem; color: var(--muted);
  font-family: var(--font-en);
}}
/* 記事が1本のときだけ全幅。2列ぶんの幅で右を空けたまま置くと、
   「まだ何も無いサイト」に見える。記事が増えたらこの class は付かない。 */
.cards.solo {{ grid-template-columns: 1fr; }}
@media (min-width: 52rem) {{
  /* 1本のときは図を横に寝かせた帯にする。全幅のまま上に図を敷くと、
     縦長のグラフが cover で拡大されて**軸も凡例も切れる**（実際に切れた）。 */
  .cards.solo .card {{ display: grid; grid-template-columns: 24rem 1fr; }}
  .cards.solo .thumb {{
    height: 100%; min-height: 13rem; aspect-ratio: auto;
    border-bottom: 0; border-right: 1px solid var(--line);
  }}
  .cards.solo .cbody {{ padding: 1.6rem 1.8rem; align-self: center; }}
  .cards.solo h3 {{ font-size: 1.3rem; }}
}}

/* 先頭の1本だけ2列ぶん使って「いま読ませたい記事」にする。
   ★狭い画面で span 2 を効かせると1列レイアウトを壊すので、広い画面だけ。 */
@media (min-width: 62rem) {{
  .cards .feature {{ grid-column: span 2; }}
  .cards .feature h3 {{ font-size: 1.3rem; }}
  .cards .feature .cbody {{ padding: 1.4rem 1.6rem 1.6rem; }}
}}

/* 横長のボタン。通販サイトの「すべて見る」と同じ位置・同じ幅の取り方。 */
.more {{ margin: 2.2rem 0 0; text-align: center; }}
.more a {{
  display: inline-block; min-width: 22rem; max-width: 100%;
  padding: .9rem 2rem; border: 1px solid var(--ink);
  border-radius: var(--radius-sm); background: var(--bg);
  color: var(--ink); text-decoration: none; font-weight: 700; font-size: .92rem;
}}
.more a:hover {{ background: var(--ink); color: #fff; }}

/* 全幅の帯で切るセクション（読み方・運営者）。 */
/* ★帯の上下は .wrap の余白と二重にかからないよう、トップページ側で詰めている
   （下の `main.home > .wrap`）。 */
.band {{
  margin-top: 0; background: var(--bg2);
  border-top: 1px solid var(--line); border-bottom: 1px solid var(--line);
}}
.band .wrap {{ padding-top: 2.6rem; padding-bottom: 3rem; }}
/* 記事本文のページは main .wrap の余白（上2.4/下4rem）のままでよいが、
   トップは帯で切るので下の余白を詰める。詰めないと帯の前に空白が2つ重なる。 */
main.home > .wrap {{ padding-bottom: 2.6rem; }}
.band .sec-head {{ margin-top: 0; }}

.points {{
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(15rem, 100%), 1fr));
  gap: 1.8rem;
}}
.point .n {{
  display: block; font-family: var(--font-en); font-size: .72rem;
  font-weight: 700; color: var(--accent); letter-spacing: .12em;
}}
.point h3 {{ font-size: 1rem; margin: .35rem 0 .5rem; font-weight: 700; }}
.point p {{ font-size: .85rem; color: var(--ink2); margin: 0; line-height: 1.85; }}

/* 運営者の紹介。顔写真は持っていないので、サイトの印（方位磁針）を置いている。 */
.authorcard {{
  display: grid; grid-template-columns: 4.4rem 1fr; gap: 1.4rem;
  align-items: start; background: var(--bg);
  border: 1px solid var(--line); border-radius: var(--radius);
  padding: 1.5rem 1.6rem;
}}
.authorcard img {{
  width: 4.4rem; height: 4.4rem; display: block;
  border: 1px solid var(--line); border-radius: 50%; background: var(--bg);
}}
.authorcard h3 {{ font-size: 1.02rem; margin: 0 0 .5rem; font-weight: 700; }}
.authorcard p {{ font-size: .87rem; color: var(--ink2); margin: 0 0 .8rem; line-height: 1.85; }}
.authorcard .more {{ margin: 0; text-align: left; }}
.authorcard .more a {{
  /* ★width も戻す。狭い画面用の `.more a {{ width: 100% }}` がここにも当たって、
     小さく置いたはずのボタンが全幅になる。 */
  min-width: 0; width: auto; padding: .55rem 1.3rem; font-size: .85rem;
}}
@media (max-width: 34rem) {{
  .authorcard {{ grid-template-columns: 1fr; gap: 1rem; }}
}}

@media (max-width: 46rem) {{
  .hero {{ padding: 2.2rem 0 1.8rem; }}
  .sec-head {{ margin-top: 2.6rem; }}
  .more a {{ min-width: 0; width: 100%; }}
}}

/* ---- フッター ------------------------------------------------------- */
footer {{
  border-top: 1px solid var(--line); background: var(--bg2);
  font-size: .78rem; color: var(--ink2); line-height: 1.85;
}}
footer .wrap {{ padding-top: 2.4rem; padding-bottom: 2.8rem; }}
footer p {{ max-width: 46rem; margin: 0 0 .6rem; }}
/* 通販サイトのフッターと同じ「用の分かれた列」にする。
   1本の帯にリンクを並べるより、何がある場所なのかが早く分かる。 */
footer .fcols {{
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(11rem, 100%), 1fr));
  gap: 1.6rem 2rem; padding-bottom: 1.8rem; border-bottom: 1px solid var(--line);
}}
footer .fcol .h {{
  margin: 0 0 .7rem; font-family: var(--font-en); font-size: .72rem;
  font-weight: 700; letter-spacing: .12em; color: var(--ink);
}}
footer .fcol a {{
  display: block; margin-bottom: .45rem; color: var(--ink2); text-decoration: none;
}}
footer .fcol a:hover {{ color: var(--accent); text-decoration: underline; }}
/* リンクではない項目（データの出所）も同じ行送りで並べる */
footer .fcol span {{ display: block; margin-bottom: .45rem; color: var(--ink2); }}
footer .fine {{ margin-top: 1.6rem; }}
footer .copy {{ color: var(--ink2); font-family: var(--font-en); margin-top: 1.2rem; }}
/* 問い合わせ先。押せることが分かるように大きめに出す */
.contact {{
  font-size: 1.05rem; font-weight: 700;
  background: var(--bg2); border-radius: var(--radius);
  padding: 1rem 1.3rem; margin: 1.6rem 0 2rem; max-width: var(--measure);
}}

@media (max-width: 46rem) {{
  main .wrap {{ padding-top: 1.8rem; }}
  h2 {{ margin-top: 2.6rem; font-size: 1.24rem; }}
}}

/* ---- 動き -----------------------------------------------------------
   4人（一般の訪問者・版面・実装・編集）で出した結論をそのまま実装している。

   動かすのは2種類だけ:
     ① 触ったときに返ってくるもの（hover / 押せる場所）
     ② 画面に入った瞬間に**一度きり**起きるもの
   本文の段落は動かさない。「スクロールしたのに文字がまだ薄くて読む速度を
   待たされる」のが、訪問者が挙げた**いちばん嫌いな動き**だった。

   ★数字のカウントアップはやらない。途中のフレームが全部“違う数字”になる。
     「数字を丸めない」と言っている媒体が、丸めるどころか偽の値を秒単位で
     出すことになる（スクリーンショットも撮られる）。

   ★動きは全部この `no-preference` の中にだけ書く。外に書いて後から打ち消す
     作りにすると、打ち消し忘れが必ず出る。 */
@media (prefers-reduced-motion: no-preference) {{
  html {{ scroll-behavior: smooth; }}
  .card, .card .thumb, .more a, .cta-btn, .masthead .gnav a, .toc a {{
    transition: transform .25s ease-out, box-shadow .25s ease-out,
                border-color .25s ease-out, background-color .25s ease-out,
                color .25s ease-out;
  }}
  .card:hover {{
    transform: translateY(-3px);
    box-shadow: 0 .6rem 1.5rem rgba(15, 19, 26, .10);
  }}
  /* サムネイルは `overflow: hidden` の中で少しだけ寄る。1.03 より大きくすると
     図の軸ラベルが枠から出ていくのが分かってしまう */
  .card:hover .thumb {{ transform: scale(1.03); }}
  .more a:hover {{ transform: translateY(-2px); }}

  /* ページ間の白い点滅を消す。対応していないブラウザは従来どおりの遷移で、
     劣化ではなく現状維持 */
  @view-transition {{ navigation: auto; }}
  ::view-transition-old(root), ::view-transition-new(root) {{
    animation-duration: .18s;
  }}

  /* 画面に入ったときの出現。
     ★スクロール駆動CSS（`animation-timeline: view()`）は**使わない**。
       実機の Chrome 151 で `CSS.supports()` は true を返すのに
       タイムラインが動かず、**何も起きないまま**になった（実測）。
       `@supports` は「対応している」と言うだけで「動く」ことは保証しない。
       動いていることをその場で確かめられる IntersectionObserver に寄せた。
     ★隠すのは `.js` が付いているときだけ。`.js` は `assets/app.js` が
       **自分で足す**ので、JSが落ちていれば最初から全部見えている。
     ★さらに app.js は「読み込み時点で画面内にある要素」には最初から `.in` を
       付ける。付けないと、表示済みのものが一瞬消えてから出るちらつきになる。 */
  .js .reveal {{
    opacity: 0; transform: translateY(14px);
    transition: opacity .5s ease-out, transform .5s ease-out;
  }}
  .js .reveal.in {{ opacity: 1; transform: none; }}

  /* 本文の強調数字。画面に入ると蛍光ペンが左から引かれる。
     このサイトの主役は数字なので、動かすならここだという判断。
     ★線が引かれるだけで、**数字そのものは最初から最終値**。 */
  .js .num {{
    background-repeat: no-repeat; background-size: 0 100%;
    transition: background-size .55s ease-out;
  }}
  .js .num.in {{ background-size: 100% 100%; }}
}}

/* 読み進みバー。伸び具合は app.js が `--sp`（0〜1）に入れる。
   スクロール位置をそのまま映すだけで、勝手に動くアニメーションではないので
   `prefers-reduced-motion` でも止めない。JSが無ければ `--sp` が無く 0 のまま＝出ない。 */
.progress {{
  position: fixed; top: 3.5rem; left: 0; z-index: 300;
  width: 100%; height: 2px; background: var(--accent);
  transform: scaleX(var(--sp, 0)); transform-origin: 0 50%; pointer-events: none;
}}

/* 目次の現在地。JSが無ければ付かないだけで、目次は普通に使える */
.toc a.current {{ color: var(--accent); font-weight: 700; }}

/* ---- 図の拡大 --------------------------------------------------------
   スマホだと軸の年も注記も潰れる、という訪問者の指摘への回答。
   演出ではなく可読性の投資。**JSが動かないときは触れないだけ**で、
   図の下のSVG/CSVリンクからいつでも原寸を開ける。 */
.js figure img {{ cursor: zoom-in; }}
dialog.figzoom {{
  width: 96vw; max-width: 96vw; max-height: 94vh; padding: 0; border: 0;
  background: var(--bg); border-radius: var(--radius); overflow: auto;
}}
dialog.figzoom::backdrop {{ background: rgba(15, 19, 26, .74); }}
dialog.figzoom .zbar {{
  position: sticky; top: 0; z-index: 1;
  display: flex; gap: 1rem; align-items: center; justify-content: space-between;
  padding: .6rem .9rem; background: var(--bg);
  border-bottom: 1px solid var(--line);
  font-size: .8rem; line-height: 1.6; color: var(--ink2);
}}
dialog.figzoom .zbar button {{
  flex: 0 0 auto; font: inherit; font-weight: 700; color: var(--ink);
  padding: .35rem .9rem; background: var(--bg);
  border: 1px solid var(--line); border-radius: var(--radius-sm); cursor: pointer;
}}
dialog.figzoom .zbar button:hover {{ background: var(--bg2); }}
dialog.figzoom img {{ display: block; width: 100%; height: auto; }}

@media print {{
  body {{ background: #fff; }}
  .masthead, .toc, .figlinks, .cta, .progress {{ display: none; }}
  figure {{ break-inside: avoid; }}
}}
"""

# ---------------------------------------------------------------------------
# JavaScript
# ---------------------------------------------------------------------------
# このサイトで**唯一の**JS。入れた理由は2つだけで、どちらも「読めるようにする」
# ためのもの（演出のためのJSは1行も入れない）:
#   1. 目次の現在地を示す
#   2. 図をタップで拡大する（スマホで軸ラベルが潰れて読めない、という指摘）
#
# ★CSP は `script-src 'self'`。**インラインの <script> は動かない**ので、
#   必ずこのファイルとして配信して `<script src>` で読む。
# ★JSが落ちても・切られても、ページは完全に読める状態でなければならない。
#   ここでやっているのは「class を足す」「dialog を開く」だけで、
#   本文・図・数字には一切触れていない。
# ★`/assets/*` は Cache-Control 1日。直したら反映まで最大1日かかる。
JS = """/* Patent Compass — 出現・読み進み・目次の現在地・図の拡大。
   落ちても・切られても記事は完全に読める（隠す指示はここでしか出さない）。

   ★出現の判定は **IntersectionObserver と、スクロールごとの座標チェックの二本立て**。
     片方が動かない環境でも、もう片方で必ず出る。隠したまま終わらせない。 */
(function () {
  "use strict";
  var doc = document.documentElement;
  var calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
  doc.classList.add("js");

  var waiting = [];          // まだ出していない要素
  var show = function (el) {
    el.classList.add("in");
    var i = waiting.indexOf(el);
    if (i >= 0) waiting.splice(i, 1);
  };

  var io = ("IntersectionObserver" in window) ? new IntersectionObserver(
    function (entries) {
      entries.forEach(function (e) {
        if (!e.isIntersecting) return;
        show(e.target);          // 一度出したら戻さない
        io.unobserve(e.target);
      });
    }, { rootMargin: "0px 0px -8% 0px" }) : null;

  /* `cls` を付けた瞬間にCSSが隠す。だから**今見えているものには同時に `in` も
     付ける**（付けないと、表示済みのものが一瞬消えてから出直す）。 */
  var arm = function (sel, cls) {
    Array.prototype.forEach.call(document.querySelectorAll(sel), function (el) {
      el.classList.add(cls);
      var r = el.getBoundingClientRect();
      if (calm || (r.top < innerHeight && r.bottom > 0)) {
        el.classList.add("in");
        return;
      }
      waiting.push(el);
      if (io) io.observe(el);
    });
  };
  arm(".cards .card, main figure, .point, .authorcard", "reveal");
  // 数字のマーカーは `.num` が元から付いているので、足すのは `in` だけでよい
  arm("article .num", "num");

  /* ---- 目次の現在地 ---- */
  var heads = Array.prototype.map.call(
    document.querySelectorAll('.toc a[href^="#"]'),
    function (a) {
      var el = document.getElementById(
        decodeURIComponent(a.getAttribute("href").slice(1)));
      return el ? { a: a, el: el } : null;
    }).filter(Boolean);

  var bar = document.querySelector(".progress");

  /* スクロールのたびに走る処理はこの1つだけ（rAFで1フレーム1回に間引く）。
     読み進み・現在地・出し忘れの拾い直しをまとめてやる。 */
  var pending = false;
  var frame = function () {
    pending = false;

    if (bar) {
      var max = doc.scrollHeight - innerHeight;
      doc.style.setProperty(
        "--sp", String(max > 0 ? Math.min(1, Math.max(0, scrollY / max)) : 0));
    }

    if (heads.length) {
      var cur = null;
      heads.forEach(function (h) {
        // 見出しがヘッダーの下を通り過ぎたら「そこを読んでいる」とみなす
        if (h.el.getBoundingClientRect().top < 120) cur = h;
      });
      heads.forEach(function (h) { h.a.classList.toggle("current", h === cur); });
    }

    // IntersectionObserver が動かない環境の受け皿
    for (var i = waiting.length - 1; i >= 0; i--) {
      var r = waiting[i].getBoundingClientRect();
      if (r.top < innerHeight * 0.92 && r.bottom > 0) show(waiting[i]);
    }
  };
  var queue = function () {
    if (pending) return;
    pending = true;
    requestAnimationFrame(frame);
  };
  addEventListener("scroll", queue, { passive: true });
  addEventListener("resize", queue, { passive: true });
  addEventListener("load", queue);
  frame();

  /* ---- 図の拡大 ----
     スマホだと軸の年も注記も潰れる、という訪問者の指摘への回答。
     演出ではなく可読性のため。JSが無いときは figcaption のSVGリンクが残る。 */
  var figs = Array.prototype.slice.call(document.querySelectorAll("figure img"));
  if (!figs.length || !window.HTMLDialogElement) return;

  var dlg = null, big = null, cap = null;
  var build = function () {
    dlg = document.createElement("dialog");
    dlg.className = "figzoom";
    var zbar = document.createElement("div");
    zbar.className = "zbar";
    cap = document.createElement("span");
    var close = document.createElement("button");
    close.type = "button";
    close.textContent = "閉じる";
    close.addEventListener("click", function () { dlg.close(); });
    zbar.appendChild(cap);
    zbar.appendChild(close);
    big = document.createElement("img");
    big.alt = "";
    dlg.appendChild(zbar);
    dlg.appendChild(big);
    // 背景（dialog本体）を押しても閉じる
    dlg.addEventListener("click", function (e) {
      if (e.target === dlg) dlg.close();
    });
    document.body.appendChild(dlg);
  };

  figs.forEach(function (img) {
    img.addEventListener("click", function () {
      if (!dlg) build();
      // ベクタ（SVG）があればそちらを開く。拡大しても軸ラベルが潰れない
      big.src = img.getAttribute("data-zoom") || img.currentSrc || img.src;
      var fc = img.closest("figure");
      var t = fc ? fc.querySelector(".figtitle") : null;
      cap.textContent = t ? t.textContent : "";
      dlg.showModal();
    });
  });
})();
"""
