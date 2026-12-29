#!/usr/bin/env python3
# /// script
# dependencies = ["pillow", "numpy"]
# ///
"""tiles.py - 4色インデックス画像をNES/GBタイル化する。

使い方:
  uv run lib/tiles.py input.png -o out --tiles 128
  uv run lib/tiles.py - -o out --target gb --tiles 256

入力は quantize.py の出力（4色インデックスPNG）。- で標準入力。
目標タイル数を超える場合は表示色の距離で似たタイルを統合する。
出力: tiles.chr / nametable.bin / palette.bin / preview.png
palette.bin はNESがパレット番号4個、GBがBGPレジスタ値1バイト。
"""
import argparse
import io
import pathlib
import sys

from PIL import Image

import nes4


def convert(im, target, limit):
    """戻り値: (tiles, nametable, palette, indexed)。paletteは(番号,RGB)列。"""
    w, h = im.size
    if w % 8 or h % 8:
        raise ValueError(f"サイズは8の倍数: {w}x{h}")
    ncolors = max(im.getdata()) + 1
    if ncolors > 4:
        raise ValueError(f"4色までのインデックス画像: {ncolors}色")
    pal = im.getpalette()[:ncolors * 3]
    colors = [tuple(pal[i:i + 3]) for i in range(0, ncolors * 3, 3)]
    palette = nes4.snap(colors)
    indexed = [[im.getpixel((x, y)) for x in range(w)] for y in range(h)]
    indexed = nes4.merge_tiles(indexed, w, h, limit,
                               [rgb for _, rgb in palette])
    tiles, nametable = nes4.tiles_of(indexed, w, h)
    return tiles, nametable, palette, indexed


def write_out(out, target, tiles, nametable, palette, indexed):
    out = pathlib.Path(out)
    out.mkdir(parents=True, exist_ok=True)
    chr_data = nes4.chr_bytes(tiles, target)
    (out / "tiles.chr").write_bytes(chr_data)
    (out / "nametable.bin").write_bytes(bytes(nametable))
    if target == "gb":
        # BGP: インデックス0..3へ階調0..3（明から暗）を割り当てる
        (out / "palette.bin").write_bytes(bytes([0b11100100]))
    else:
        (out / "palette.bin").write_bytes(bytes(i for i, _ in palette))
    h, w = len(indexed), len(indexed[0])
    preview = Image.new("RGB", (w, h))
    preview.putdata([palette[indexed[y][x]][1]
                     for y in range(h) for x in range(w)])
    preview.resize((w * 2, h * 2), Image.NEAREST).save(out / "preview.png")
    return chr_data


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("input", nargs="?", help="4色インデックスPNG（-で標準入力）")
    ap.add_argument("-o", "--out", default="out")
    ap.add_argument("--tiles", type=int, default=256,
                    help="目標タイル数（既定256）")
    ap.add_argument("--target", choices=["nes", "gb"], default="nes",
                    help="出力形式（既定nes）。gbはプレーン交互")
    ap.add_argument("--chr-out", help="CHR書き込み先ファイル（既存なら上書き）")
    ap.add_argument("--chr-offset", type=int, default=0,
                    help="CHR書き込み開始バイト位置（既定0）")
    ap.add_argument("--palette-rodata", action="store_true",
                    help="パレット定義のrodataを標準出力へ出す")
    ap.add_argument("--usage", action="store_true",
                    help="最小の使い方だけ表示して終わる")
    args = ap.parse_args()
    if args.usage:
        print("使い方: tiles.py input.png -o out [--tiles 256] "
              "[--target nes|gb]")
        return
    if not args.input:
        ap.error("入力画像が必要")
    im = Image.open(io.BytesIO(sys.stdin.buffer.read())
                    if args.input == "-" else args.input)
    if im.mode != "P":
        ap.error("入力は4色インデックスPNG")
    tiles, nametable, palette, indexed = convert(im, args.target, args.tiles)
    print(f"unique tiles={len(tiles)} / {args.tiles}")
    chr_data = write_out(args.out, args.target, tiles, nametable,
                         palette, indexed)
    if args.chr_out:
        p = pathlib.Path(args.chr_out)
        data = bytearray(p.read_bytes()) if p.exists() else bytearray()
        end = args.chr_offset + len(chr_data)
        if len(data) < end:
            data += bytes(end - len(data))
        data[args.chr_offset:end] = chr_data
        p.write_bytes(data)
        print(f"chr: {args.chr_out} offset={args.chr_offset} "
              f"bytes={len(chr_data)}")
    if args.palette_rodata:
        print("palette_data:")
        print("    .byte " + ", ".join(f"${i:02X}" for i, _ in palette))


if __name__ == "__main__":
    main()
