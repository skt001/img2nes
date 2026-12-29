#!/usr/bin/env python3
# /// script
# dependencies = []
# ///
"""nes_rom.py - NES出力から表示専用ROMを作る。

NROM（PRG 16KB、CHR 8KB、マッパー0）の最小構成。タイルはCHR先頭4KB
（背景パターンテーブル $0000）に置き、画像は32x30画面の中央に置く。
余白は空タイルで埋めるため、画像が全画面でない場合は空タイル1枚ぶんを
含めて256タイル以内であること。初期化コードは手書きバイト列で
アセンブラ不要。パレットはBGパレット0だけを使う（属性テーブルは全0）。
"""
import argparse
import pathlib


def _copy_code(src, dst_vram, length):
    """ROMのsrcからPPUのdst_vramへlengthバイト運ぶ列。

    宛先は $2006 へ上位・下位の順に書き、$2007 へ流し込む。
    転送元はゼロページ $00/$01 のポインタで指す。
    """
    code = bytearray()
    code += bytes([0xA9, dst_vram >> 8, 0x8D, 0x06, 0x20])   # lda #hi / sta $2006
    code += bytes([0xA9, dst_vram & 0xFF, 0x8D, 0x06, 0x20])
    code += bytes([0xA9, src & 0xFF, 0x85, 0x00])            # lda #lo / sta $00
    code += bytes([0xA9, src >> 8, 0x85, 0x01])
    code += bytes([0xA2, (length + 255) // 256])             # ldx #pages
    code += bytes([0xA0, 0x00])                              # ldy #0
    loop = len(code)
    code += bytes([0xB1, 0x00])                              # lda ($00),y
    code += bytes([0x8D, 0x07, 0x20])                        # sta $2007
    code += bytes([0xC8])                                    # iny
    code += bytes([0xD0, 0xF8])                              # bne loop
    code += bytes([0xE6, 0x01])                              # inc $01
    code += bytes([0xCA])                                    # dex
    code += bytes([0xD0, 0xF3])                              # bne loop
    assert len(code) - loop == 13
    if length % 256:
        # 端数は最後のページで余分に書いた分を、次に書く宛先の
        # 設定で上書きする前提にしない。ここでは長さを256の倍数に
        # 揃えて呼ぶこと（パレット4バイトは別扱い）。
        raise ValueError("転送長は256の倍数に揃えること")
    return bytes(code)


def build(tiles_chr, nametable, tw, th, palette):
    """tiles_chr: 16バイト単位のCHR。nametable: tw x th のタイル番号。
    palette: NESパレット番号4個。戻り値: .nesバイト列。"""
    if len(tiles_chr) % 16 or not tiles_chr:
        raise ValueError("tiles.chr は16バイト単位で空でないこと")
    n_tiles = len(tiles_chr) // 16
    if n_tiles > 256:
        raise ValueError(f"タイルが256を超える: {n_tiles}")
    if len(nametable) != tw * th or tw > 32 or th > 30:
        raise ValueError(f"nametableは32x30以内: {tw}x{th}")
    if len(palette) != 4:
        raise ValueError("paletteは4色")

    # 全画面32x30へ中央配置。余白は空タイル（末尾に追加）で埋める
    chr_data = bytearray(tiles_chr)
    blank = n_tiles
    if tw * th < 32 * 30:
        if n_tiles >= 256:
            raise ValueError("余白用の空タイルが入らない（255タイル以下にすること）")
        chr_data += bytes(16)
    screen = bytearray([blank if blank < 256 else 0] * (32 * 30))
    ox, oy = (32 - tw) // 2, (30 - th) // 2
    for y in range(th):
        for x in range(tw):
            screen[(oy + y) * 32 + ox + x] = nametable[y * tw + x]
    screen += bytes(64)                       # 属性テーブル全0

    code = bytearray()
    code += bytes([0x78])                     # sei
    code += bytes([0xD8])                     # cld
    code += bytes([0xA2, 0xFF, 0x9A])         # ldx #$FF / txs
    code += bytes([0xA9, 0x00, 0x8D, 0x00, 0x20])  # PPUCTRL=0（NMI無効）
    code += bytes([0x8D, 0x01, 0x20])         # PPUMASK=0（描画無効）
    for _ in range(2):                        # VBlankを2回待つ
        code += bytes([0x2C, 0x02, 0x20])     # bit $2002
        code += bytes([0x10, 0xFB])           # bpl -5
    # パレット $3F00 へ4色
    code += bytes([0xA9, 0x3F, 0x8D, 0x06, 0x20,
                   0xA9, 0x00, 0x8D, 0x06, 0x20])
    for c in palette:
        code += bytes([0xA9, c, 0x8D, 0x07, 0x20])
    nametable_addr = 0xC000 + 0x100           # コード配置の後ろに置く
    code += _copy_code(nametable_addr, 0x2000, 1024)
    code += bytes([0xA9, 0x00, 0x8D, 0x00, 0x20])  # PPUCTRL=0（BGは$0000）
    code += bytes([0x8D, 0x05, 0x20, 0x8D, 0x05, 0x20])  # スクロール0
    code += bytes([0xA9, 0x0A, 0x8D, 0x01, 0x20])  # PPUMASK: BG表示
    code += bytes([0x4C, 0x00, 0x00])         # jmp $（後で埋める）
    jmp_pos = len(code) - 2
    assert len(code) <= 0x100, len(code)
    code[jmp_pos:jmp_pos + 2] = (0xC000 + jmp_pos - 1).to_bytes(2, "little")

    prg = bytearray(0x4000)
    prg[0:len(code)] = code
    prg[0x100:0x100 + len(screen)] = screen
    prg[0x3FFA:0x3FFC] = (0xC000).to_bytes(2, "little")   # NMI
    prg[0x3FFC:0x3FFE] = (0xC000).to_bytes(2, "little")   # RESET
    prg[0x3FFE:0x4000] = (0xC000).to_bytes(2, "little")   # IRQ
    header = bytes([0x4E, 0x45, 0x53, 0x1A, 1, 1]) + bytes(10)
    chr8k = bytes(chr_data) + bytes(0x2000 - len(chr_data))
    return header + bytes(prg) + chr8k


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("indir", help="tiles.py --target nes の出力フォルダ")
    ap.add_argument("-o", "--out", required=True)
    ap.add_argument("--size", required=True,
                    help="画像サイズ WxH（ピクセル。ネームテーブルの形）")
    args = ap.parse_args()
    d = pathlib.Path(args.indir)
    w, h = (int(v) for v in args.size.split("x"))
    rom = build((d / "tiles.chr").read_bytes(),
                list((d / "nametable.bin").read_bytes()), w // 8, h // 8,
                list((d / "palette.bin").read_bytes()))
    pathlib.Path(args.out).write_bytes(rom)
    print(f"{args.out}: {len(rom)} bytes, NROM PRG16KB CHR8KB")


if __name__ == "__main__":
    main()
