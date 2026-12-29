#!/usr/bin/env python3
# /// script
# dependencies = ["pillow", "numpy"]
# ///
"""md_pce_palettes.py - メガドライブ / PCエンジン向けタイル単位パレット割り当て。

割り当てエンジンは snes_palettes.convert を共用し、色の丸め（RGB333）と
タイル・マップ・パレットのバイナリ形式だけを機種ごとに差し替える。

メガドライブ（VDP）:
  - 320x224（H40）/ 256x224（H32）、パレット4本x16色、総色数512（RGB333）
  - 各パレットの色0は透明。背景色はレジスタ7が指すCRAMエントリで、
    ここではパレット0の色0を指す前提（レジスタ7=0）
  - タイルは8x8 4bppニブル詰め32バイト（左画素が上位ニブル）
  - ネームテーブルエントリ16bit（ビッグエンディアン）:
    bit15優先度 / bit14-13パレット / bit12上下反転 / bit11左右反転 /
    bit10-0タイル番号（2048まで）。VRAM 64KB
  - CRAM色は 0000BBB0GGG0RRR0 の16bit。DACの出力階調は非線形で、
    通常輝度は概ね [0,52,87,116,144,172,206,255] とされるため、
    丸めと表示色の展開はこの階調表で行う（近似）
  - 実質 1 + 15x4 = 61色

PCエンジン（HuC6270 VDC + HuC6260 VCE）:
  - 256x224（横は256/320/512等を選べる）、BGパレット16本x16色、
    総色数512（RGB333）。スプライト用に更に16本あるがBGでは使わない
  - 各パレットの色0は共通の背景色（VCEエントリ0）。実質 1 + 15x16 = 241色
  - タイルは8x8 4bppプレーン型32バイト（16ワード）:
    前半8ワードがplane0（下位バイト）/plane1（上位バイト）の各行、
    後半8ワードがplane2/plane3。ワードはリトルエンディアンで書く
  - BATエントリ16bit（リトルエンディアン）:
    bit15-12パレット / bit11-0タイル番号（VRAM 64KBなので実質2048まで）。
    BGタイルに反転はない
  - VCE色は GGGRRRBBB の9bitを16bitリトルエンディアンで書く。
    表示階調は線形展開（0,36,73,...,255）で近似する

使い方:
  uv run lib/md_pce_palettes.py input.png --target md  -o out-md
  uv run lib/md_pce_palettes.py input.png --target pce -o out-pce
出力: preview.png / tiles.chr / tilemap.bin / palette.bin
previewは出力バイナリからの復号結果（自己検証）。
"""
import argparse
import io
import sys
import pathlib
from collections import Counter

from PIL import Image

import snes_palettes as sp
import tilelimit

# MDのDAC通常輝度階調（近似）。PCEは線形展開。
MD_LEVELS = [0, 52, 87, 116, 144, 172, 206, 255]
PCE_LEVELS = [round(v * 255 / 7) for v in range(8)]


def make_rounder(levels):
    def rounder(rgb):
        return tuple(min(levels, key=lambda lv: abs(lv - c)) for c in rgb)
    return rounder


def level_index(levels, value):
    return levels.index(value)


TARGETS = {
    "md": dict(size="320x224", palettes=4, levels=MD_LEVELS, tile_limit=2048),
    "pce": dict(size="256x224", palettes=16, levels=PCE_LEVELS,
                tile_limit=2048),
}


def chr_bytes(target, indexed_tiles):
    out = bytearray()
    for t in indexed_tiles:
        if target == "md":
            # ニブル詰め: 1行4バイト、左画素が上位ニブル
            for y in range(8):
                for x in range(0, 8, 2):
                    out.append((t[y * 8 + x] << 4) | t[y * 8 + x + 1])
        else:
            # プレーン型: plane0/1の行ワード8個、次にplane2/3の行ワード8個
            for base in (0, 2):
                for y in range(8):
                    word = 0
                    for bit in (base, base + 1):
                        byte = sum((((t[y * 8 + x] >> bit) & 1) << (7 - x))
                                   for x in range(8))
                        word |= byte << (8 * (bit - base))
                    out += word.to_bytes(2, "little")
    return bytes(out)


def tilemap_bytes(target, tilemap):
    endian = "big" if target == "md" else "little"
    return b"".join(e.to_bytes(2, endian) for e in tilemap)


def palette_bytes(target, palettes, levels):
    out = bytearray()
    for pal in palettes:
        for r, g, b in pal:
            ri, gi, bi = (level_index(levels, v) for v in (r, g, b))
            if target == "md":
                v = (bi << 9) | (gi << 5) | (ri << 1)  # 0000BBB0GGG0RRR0
                out += v.to_bytes(2, "big")
            else:
                v = (gi << 6) | (ri << 3) | bi          # GGGRRRBBB
                out += v.to_bytes(2, "little")
    return bytes(out)


def decode_check(target, chr_data, tilemap, palettes, tw, th):
    """CHR+tilemap+paletteから復号し、プレビュー画素列を返す（自己検証用）。"""
    pixels = []
    for ty in range(th):
        for y in range(8):
            for tx in range(tw):
                entry = tilemap[ty * tw + tx]
                if target == "md":
                    tile_no, pal_no = entry & 0x7FF, (entry >> 13) & 3
                    fx, fy = entry >> 11 & 1, entry >> 12 & 1
                else:
                    tile_no, pal_no = entry & 0xFFF, (entry >> 12) & 0xF
                    fx = fy = 0
                base = tile_no * 32
                sy = 7 - y if fy else y
                for x in range(8):
                    sx = 7 - x if fx else x
                    if target == "md":
                        byte = chr_data[base + sy * 4 + sx // 2]
                        idx = byte >> 4 if sx % 2 == 0 else byte & 0xF
                    else:
                        idx = 0
                        for bit in range(4):
                            pair = bit // 2
                            byte = chr_data[base + pair * 16 + sy * 2
                                            + (bit % 2)]
                            idx |= ((byte >> (7 - sx)) & 1) << bit
                    pixels.append(palettes[pal_no][idx])
    return pixels


def convert_target(img, target, dither="fs", diversity=True, limit=2048):
    """戻り値: (palettes, assign, indexed, mse, uniq, tilemap)"""
    spec = TARGETS[target]
    palettes, assign, indexed, mse = sp.convert(
        img, spec["palettes"], 16, 8, dither,
        rounder=make_rounder(spec["levels"]), reseed=True,
        diversity=diversity, levels=spec["levels"])
    # 上限を超える分は実色距離で統合する。反転はMDだけ使える
    uniq, cells = tilelimit.reduce_tiles(indexed, assign, palettes, limit,
                                         allow_flip=(target == "md"))
    if target == "md":
        tilemap = [no | (pal << 13) | (fy << 12) | (fx << 11)
                   for no, pal, (fx, fy) in cells]
    else:
        tilemap = [no | (pal << 12) for no, pal, _ in cells]
    return palettes, assign, indexed, mse, uniq, tilemap


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("input", nargs="?")
    ap.add_argument("--target", choices=("md", "pce"))
    ap.add_argument("-o", "--out", default=None)
    ap.add_argument("--size", default=None, help="既定は機種の標準解像度")
    ap.add_argument("--dither", choices=("none", "fs", "bayer8"),
                    default="fs")
    ap.add_argument("--no-diversity", action="store_true",
                    help="重複スロットへの格子近傍色の補充をしない"
                         "（旧挙動の再現用）")
    ap.add_argument("--tiles", type=int, default=2048,
                    help="タイル数上限（既定2048。超える分は実色距離で統合）")
    ap.add_argument("--usage", action="store_true",
                    help="最小の使い方だけ表示して終わる")
    args = ap.parse_args()
    if args.usage:
        print("使い方: md_pce_palettes.py input.png --target md|pce -o out "
              "[--dither fs] [--tiles 2048]")
        return
    if not args.input or not args.target:
        ap.error("inputと--targetが必要")

    spec = TARGETS[args.target]
    size = args.size or spec["size"]
    w, h = (int(v) for v in size.split("x"))
    img = Image.open(io.BytesIO(sys.stdin.buffer.read()) if args.input == "-" else args.input).convert("RGB").resize((w, h), Image.LANCZOS)

    palettes, assign, indexed, mse, uniq, tilemap = convert_target(
        img, args.target, args.dither,
        diversity=not args.no_diversity, limit=args.tiles)
    print(f"target={args.target} size={size} palettes={spec['palettes']} "
          f"colors=16 dither={args.dither} PSNR={sp.psnr(mse):.2f}dB")
    print("palette usage:", dict(sorted(Counter(assign).items())))
    print(f"unique tiles={len(uniq)} / {len(indexed)} "
          f"(上限{args.tiles})")

    out = pathlib.Path(args.out or f"out-{args.target}")
    out.mkdir(parents=True, exist_ok=True)
    chr_data = chr_bytes(args.target, uniq)
    (out / "tiles.chr").write_bytes(chr_data)
    (out / "tilemap.bin").write_bytes(tilemap_bytes(args.target, tilemap))
    (out / "palette.bin").write_bytes(
        palette_bytes(args.target, palettes, spec["levels"]))

    preview = Image.new("RGB", (w, h))
    preview.putdata(decode_check(args.target, chr_data, tilemap, palettes,
                                 w // 8, h // 8))
    preview.resize((w * 2, h * 2), Image.NEAREST).save(out / "preview.png")
    print(f"chr={len(chr_data)}B tilemap={len(tilemap) * 2}B "
          f"palette={len(palettes) * 32}B -> {out}")
    print("decode check: previewはCHR/tilemap/paletteからの復号結果")


if __name__ == "__main__":
    main()
