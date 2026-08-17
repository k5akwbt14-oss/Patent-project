"""IR資料（PDF）の1ページを、記事に載せる画像として書き出す。

## なぜスクリプトにしてあるか

記事に他社の資料を引用するときは、**どのPDFの何ページか**が後から辿れないと
出所を書けない。手でスクリーンショットを撮ると、その対応が残らない。
ここを通せば、コマンドがそのまま出所の記録になる。

## 使い方

    python scripts/runcap.py scripts/ir_page_to_figure.py ^
        --pdf "…/2027年３月期_第１四半期決算短信〔IFRS〕（連結）決算説明資料.pdf" ^
        --page 25 --key ir01 --name segment_profit --slug nitto-denko

出力は2か所:
  data/ir/images/<key>_<name>.png                     … 原本（作り直しの起点）
  output/article/<slug>/figures/<key>_<name>.png      … 記事が読む場所

記事側からは `@fig <key>` で参照する。キャプションは記事のフロントマターに
`<key>_title` と `<key>` を書く。**出所（資料名・日付・ページ）は必ずキャプションに入れること。**

★図はベクターで描かれているので、埋め込み画像を抜き出しても取れない。
  ページごとラスタライズする（pymupdf）。
"""
from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

ROOT = Path(__file__).resolve().parents[1]
# 2.5倍 ≒ 180dpi。記事の版面（横900px前後）で文字が潰れない下限がこのあたり。
# 上げるとファイルが重くなるだけで、画面では変わらない。
DEFAULT_ZOOM = 2.5


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pdf", required=True, help="IR資料のPDF")
    ap.add_argument("--page", type=int, required=True, help="ページ番号（1始まり）")
    ap.add_argument("--key", required=True, help="図版キー。記事の @fig <key> と一致させる")
    ap.add_argument("--name", required=True, help="ファイル名の後半（内容が分かる語）")
    ap.add_argument("--slug", default="nitto-denko")
    ap.add_argument("--zoom", type=float, default=DEFAULT_ZOOM)
    a = ap.parse_args(argv)

    try:
        import pymupdf
    except ImportError:
        print("pymupdf が要ります: pip install pymupdf", file=sys.stderr)
        return 1

    pdf = Path(a.pdf)
    if not pdf.exists():
        print(f"PDFが無い: {pdf}", file=sys.stderr)
        return 1

    doc = pymupdf.open(pdf)
    if not 1 <= a.page <= len(doc):
        print(f"ページ範囲外: {a.page}（このPDFは{len(doc)}ページ）", file=sys.stderr)
        return 1

    fname = f"{a.key}_{a.name}.png"
    src = ROOT / "data" / "ir" / "images" / fname
    src.parent.mkdir(parents=True, exist_ok=True)
    pix = doc[a.page - 1].get_pixmap(matrix=pymupdf.Matrix(a.zoom, a.zoom))
    pix.save(src)
    doc.close()

    dst_dir = ROOT / "output" / "article" / a.slug / "figures"
    dst_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst_dir / fname)

    print(f"[IR] {pdf.name} p{a.page} -> {pix.width}x{pix.height}\n"
          f"     原本 {src}\n"
          f"     記事 {dst_dir / fname}\n"
          f"  ★記事のフロントマターに {a.key}_title と {a.key} のキャプションを書き、"
          f"出所（資料名・日付・ページ）を必ず入れること。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
