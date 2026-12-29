#!/usr/bin/env python3
# /// script
# dependencies = []
# ///
"""gb_rom.py - tiles.py --target gb の出力から表示専用GB ROMを作る。

使い方:
  uv run lib/gb_rom.py out-gb -o great-wave.gb [--title PIC2ROM]

入力フォルダの tiles.chr / nametable.bin (20x18) / palette.bin (BGP) を
32KB ROM (MBCなし) に埋め込む。初期化コードは手書きバイト列で、
アセンブラ不要。タイルは0x8000、マップは0x9800 (32幅に展開して配置)。
"""
import argparse
import pathlib

NINTENDO_LOGO = bytes([
    0xCE, 0xED, 0x66, 0x66, 0xCC, 0x0D, 0x00, 0x0B, 0x03, 0x73, 0x00, 0x83,
    0x00, 0x0C, 0x00, 0x0D, 0x00, 0x08, 0x11, 0x1F, 0x88, 0x89, 0x00, 0x0E,
    0xDC, 0xCC, 0x6E, 0xE6, 0xDD, 0xDD, 0xD9, 0x99, 0xBB, 0xBB, 0x67, 0x63,
    0x6E, 0x0E, 0xEC, 0xCC, 0xDD, 0xDC, 0x99, 0x9F, 0xBB, 0xB9, 0x33, 0x3E,
])


def copy_block(src, dst, length):
    """hl=src, de=dst, bc=length のバイトコピー列。"""
    return bytes([
        0x21, src & 0xFF, src >> 8,        # ld hl, src
        0x11, dst & 0xFF, dst >> 8,        # ld de, dst
        0x01, length & 0xFF, length >> 8,  # ld bc, length
        0x2A,                              # loop: ld a, [hl+]
        0x12,                              # ld [de], a
        0x13,                              # inc de
        0x0B,                              # dec bc
        0x78,                              # ld a, b
        0xB1,                              # or c
        0x20, 0xF8,                        # jr nz, loop
    ])


def build(tiles, nametable, bgp, title):
    if len(tiles) > 256 * 16:
        raise ValueError(f"tiles.chr が256タイルを超える: {len(tiles)}")
    if len(nametable) != 20 * 18:
        raise ValueError(f"nametable.bin は20x18=360バイト前提: {len(nametable)}")
    # マップを32幅に展開（右12列はタイル0）
    tilemap = b"".join(nametable[y * 20:(y + 1) * 20] + bytes(12)
                       for y in range(18))

    code = bytearray()
    code += bytes([0xF3])                    # di
    code += bytes([0x31, 0xFE, 0xFF])        # ld sp, 0xFFFE
    code += bytes([0xF0, 0x44,               # wait: ldh a, [LY]
                   0xFE, 0x90,               # cp 144
                   0x38, 0xFA])              # jr c, wait
    code += bytes([0xF0, 0x40,               # ldh a, [LCDC]
                   0xE6, 0x7F,               # and 0x7F (LCD off)
                   0xE0, 0x40])              # ldh [LCDC], a
    tiles_patch = len(code) + 1  # ld hl, tiles の即値位置
    code += copy_block(0, 0x8000, len(tiles))
    map_patch = len(code) + 1
    code += copy_block(0, 0x9800, len(tilemap))
    code += bytes([0x3E, bgp, 0xE0, 0x47])   # ld a, bgp / ldh [BGP], a
    code += bytes([0xAF,                     # xor a
                   0xE0, 0x42,               # ldh [SCY], a
                   0xE0, 0x43])              # ldh [SCX], a
    code += bytes([0x3E, 0x91, 0xE0, 0x40])  # LCDC: on, BG 0x8000/0x9800
    code += bytes([0x18, 0xFE])              # jr $
    tiles_addr = 0x150 + len(code)
    map_addr = tiles_addr + len(tiles)
    code[tiles_patch:tiles_patch + 2] = tiles_addr.to_bytes(2, "little")
    code[map_patch:map_patch + 2] = map_addr.to_bytes(2, "little")

    rom = bytearray(0x8000)
    rom[0x100:0x104] = bytes([0x00, 0xC3, 0x50, 0x01])  # nop / jp 0x150
    rom[0x104:0x134] = NINTENDO_LOGO
    t = title.encode("ascii")[:16]
    rom[0x134:0x134 + len(t)] = t
    rom[0x147] = 0x00  # ROM only
    rom[0x148] = 0x00  # 32KB
    rom[0x149] = 0x00  # RAMなし
    rom[0x150:0x150 + len(code)] = code
    rom[tiles_addr:tiles_addr + len(tiles)] = tiles
    rom[map_addr:map_addr + len(tilemap)] = tilemap
    chk = 0
    for b in rom[0x134:0x14D]:
        chk = (chk - b - 1) & 0xFF
    rom[0x14D] = chk
    total = (sum(rom) - rom[0x14E] - rom[0x14F]) & 0xFFFF
    rom[0x14E] = total >> 8
    rom[0x14F] = total & 0xFF
    return bytes(rom)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("indir", help="tiles.py --target gb の出力フォルダ")
    ap.add_argument("-o", "--out", required=True)
    ap.add_argument("--title", default="PIC2ROM")
    args = ap.parse_args()
    d = pathlib.Path(args.indir)
    rom = build((d / "tiles.chr").read_bytes(),
                (d / "nametable.bin").read_bytes(),
                (d / "palette.bin").read_bytes()[0],
                args.title)
    pathlib.Path(args.out).write_bytes(rom)
    print(f"{args.out}: {len(rom)} bytes")


if __name__ == "__main__":
    main()
