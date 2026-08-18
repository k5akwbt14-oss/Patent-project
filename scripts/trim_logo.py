"""ロゴ画像の余白を落として、記事に載せる形にする。

会社のロゴは正方形の中に小さく置かれた形で配布されていることが多い。そのまま
記事に載せると、高さを指定しても実物が小さく見え、上下に無駄な空きが出る。
四辺の余白（地色と同じ画素）を検出して切り落とし、透過PNGにして書き出す。

    python scripts/runcap.py scripts/trim_logo.py ^
        --src "…/日東電工ロゴ.jpg" --name logo_nitto --slug nitto-denko

出力は2か所（`ir_page_to_figure.py` と同じ置き方）:
    data/ir/images/<name>.png                       … 原本
    output/article/<slug>/figures/<name>.png        … 記事が読む場所
"""
from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# 地色とみなす差の許容。JPEGは圧縮で白が完全な255にならないので少し緩める。
TOL = 12


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--src", required=True)
    ap.add_argument("--name", required=True)
    ap.add_argument("--slug", default="nitto-denko")
    ap.add_argument("--pad", type=int, default=0, help="切り落としたあとに残す余白(px)")
    ap.add_argument("--keep-white", action="store_true",
                    help="地色を透過にせず白のまま残す")
    a = ap.parse_args(argv)

    from PIL import Image, ImageChops

    src = Path(a.src)
    if not src.exists():
        print(f"元画像が無い: {src}", file=sys.stderr)
        return 1

    im = Image.open(src).convert("RGB")
    # 四隅の色を地色とみなす（4隅が一致しない画像は余白が無いとみなして触らない）
    corners = [im.getpixel(p) for p in
               [(0, 0), (im.width - 1, 0), (0, im.height - 1), (im.width - 1, im.height - 1)]]
    bg = corners[0]
    if max(max(abs(c[i] - bg[i]) for i in range(3)) for c in corners) > TOL:
        print("四隅の色がそろっていない。余白の切り落としは行わない")
        box = None
    else:
        diff = ImageChops.difference(im, Image.new("RGB", im.size, bg))
        box = diff.convert("L").point(lambda v: 255 if v > TOL else 0).getbbox()

    if box:
        l, t, r, b = box
        l, t = max(0, l - a.pad), max(0, t - a.pad)
        r, b = min(im.width, r + a.pad), min(im.height, b + a.pad)
        print(f"余白を切り落とし: {im.width}x{im.height} -> {r-l}x{b-t}")
        im = im.crop((l, t, r, b))
    else:
        print("切り落とす余白が見つからなかった")

    out = im.convert("RGBA")
    if not a.keep_white:
        # 地色を透過に。記事の地色が白でないので、白い長方形が浮くのを避ける。
        px = out.load()
        for y in range(out.height):
            for x in range(out.width):
                r_, g_, b_, _ = px[x, y]
                if all(abs(v - c) <= TOL for v, c in zip((r_, g_, b_), bg)):
                    px[x, y] = (r_, g_, b_, 0)

    dst = ROOT / "data" / "ir" / "images" / f"{a.name}.png"
    dst.parent.mkdir(parents=True, exist_ok=True)
    out.save(dst)
    fig = ROOT / "output" / "article" / a.slug / "figures" / f"{a.name}.png"
    fig.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(dst, fig)
    print(f"  {out.width}x{out.height}  {dst.stat().st_size/1024:.0f}KB\n"
          f"  原本 {dst}\n  記事 {fig}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
