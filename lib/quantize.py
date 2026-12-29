#!/usr/bin/env python3
# /// script
# dependencies = ["pillow", "numpy"]
# ///
"""quantize.py - 4色化とNESパレット合わせ。

使い方:
  uv run lib/quantize.py input.png -o output.png --pillow [--size 256x240]
  uv run lib/quantize.py input.png -o output.png --halftone
  uv run lib/quantize.py input.png -o output.png --error-diffusion

出力は4色のインデックスPNG。パレットはNESマスターへ丸めた色。
--pillow はカラー、--halftone と --error-diffusion は白黒。
"""
import argparse
import io
import sys

from PIL import Image

import nes4

HALFTONE = [
    [24, 10, 12, 26, 35, 47, 49, 37],
    [8, 0, 2, 14, 45, 59, 61, 51],
    [22, 6, 4, 16, 43, 57, 63, 53],
    [30, 20, 18, 28, 33, 41, 55, 39],
    [34, 46, 48, 36, 25, 11, 13, 27],
    [44, 58, 60, 50, 9, 1, 3, 15],
    [42, 56, 62, 52, 23, 7, 5, 17],
    [32, 40, 54, 38, 31, 21, 19, 29],
]
MONO = [(0x30, (236, 238, 236)), (0x10, (152, 152, 152)),
        (0x00, (84, 84, 84)), (0x0F, (0, 0, 0))]


def snap(colors):
    return nes4.snap(colors)


def indexed_image(indexed, palette):
    h, w = len(indexed), len(indexed[0])
    im = Image.new("P", (w, h))
    flat = []
    for _, rgb in palette:
        flat += list(rgb)
    im.putpalette(flat + [0] * (768 - len(flat)))
    im.putdata([indexed[y][x] for y in range(h) for x in range(w)])
    return im


def convert(img, method, target="nes"):
    """最終サイズのRGB画像を4色化する。戻り値: (indexed, palette)。

    リサイズは手法と切り離せない。pillowはリサイズと減色を一括で行う
    前提で呼び出し側が最終サイズへ合わせ、monoは最終サイズで
    網点・誤差を打つ。
    """
    w, h = img.size
    if method == "pillow":
        q = img.quantize(colors=4, method=Image.MEDIANCUT,
                         dither=Image.FLOYDSTEINBERG)
        pal = q.getpalette()[:12]
        colors = [tuple(pal[i:i + 3]) for i in range(0, 12, 3)]
        indexed = [[q.getpixel((x, y)) for x in range(w)] for y in range(h)]
        palette = snap(colors)
        if target == "nes":
            # 色0は画面全体の背景色になるため、暗い順に並べ替える
            order = sorted(range(4), key=lambda i: sum(palette[i][1]))
            remap = {old: new for new, old in enumerate(order)}
            indexed = [[remap[v] for v in row] for row in indexed]
            palette = [palette[i] for i in order]
        return indexed, palette
    if method == "halftone":
        gray = img.convert("L")
        indexed = []
        for y in range(h):
            row = []
            for x in range(w):
                v = gray.getpixel((x, y)) / 255
                t = (HALFTONE[y % 8][x % 8] + 0.5) / 64
                # 網点: 閾値との比較で白黒、境界付近は中間2階調
                level = v * 3 + (t - 0.5)
                row.append(3 - max(0, min(3, round(level))))
            indexed.append(row)
        return indexed, MONO
    gray = [[float(img.convert("L").getpixel((x, y)))
             for x in range(w)] for y in range(h)]
    levels = [236, 152, 84, 0]
    indexed = [[0] * w for _ in range(h)]
    for y in range(h):
        for x in range(w):
            i = min(range(4), key=lambda i: abs(gray[y][x] - levels[i]))
            indexed[y][x] = i
            err = gray[y][x] - levels[i]
            for dx, dy, f in ((1, 0, 7 / 16), (-1, 1, 3 / 16),
                              (0, 1, 5 / 16), (1, 1, 1 / 16)):
                nx, ny = x + dx, y + dy
                if 0 <= nx < w and 0 <= ny < h:
                    gray[ny][nx] += err * f
    return indexed, MONO


def save_indexed(indexed, palette, out):
    im = indexed_image(indexed, palette)
    if out == "-":
        im.save(sys.stdout.buffer, format="PNG")
        print("palette:", " ".join(f"${i:02X}" for i, _ in palette),
              file=sys.stderr)
    else:
        im.save(out)
        print("palette:", " ".join(f"${i:02X}" for i, _ in palette))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("input", nargs="?")
    ap.add_argument("-o", "--out")
    ap.add_argument("--size", default="256x240", help="最終サイズ WxH（既定256x240）")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--pillow", action="store_true")
    g.add_argument("--halftone", action="store_true")
    g.add_argument("--error-diffusion", action="store_true")
    ap.add_argument("--target", choices=["nes", "gb"], default="nes",
                    help="対象機種（既定nes）。gbは白黒4階調の割り当てで出す")
    ap.add_argument("--usage", action="store_true",
                    help="最小の使い方だけ表示して終わる")
    args = ap.parse_args()
    if args.usage:
        print("使い方: quantize.py input.png -o output.png "
              "--pillow|--halftone|--error-diffusion [--size 256x240]")
        print("入力と出力は - で標準入出力（PNG）になる。")
        return
    if not args.input or not args.out or not (
            args.pillow or args.halftone or args.error_diffusion):
        ap.error("input、-o、手法（--pillow等）が必要")

    img = Image.open(io.BytesIO(sys.stdin.buffer.read())
                     if args.input == "-" else args.input).convert("RGB")
    w, h = (int(v) for v in args.size.split("x"))
    img = img.resize((w, h), Image.LANCZOS)
    method = ("pillow" if args.pillow else
              "halftone" if args.halftone else "error-diffusion")
    indexed, palette = convert(img, method, args.target)
    save_indexed(indexed, palette, args.out)

if __name__ == "__main__":
    main()
