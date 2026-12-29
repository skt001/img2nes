#!/usr/bin/env python3
# /// script
# dependencies = []
# ///
"""snes_rom.py - SNES出力フォルダから表示専用LoROMを作る。

使い方:
  uv run lib/snes_rom.py out-snes-pal16-fs -o starry-night-snes.sfc [--title PIC2ROM]
  uv run lib/snes_rom.py out-snes-pal4-fs -o starry-night-snes2.sfc

入力フォルダの tiles.chr / tilemap.bin（または nametable.bin、32x28の
16bitエントリ）/ palette.bin（BGR555）を埋め込む。
bppはpalette.binの長さから推定する（64=8本x4色で2bpp、256=8本x16色で
4bpp、8=単一4色、32=単一16色）。--bpp で明示もできる。

表示はBG1のみ。4bppはMode1、2bppはMode0（BG1のパレット領域が
CGRAM[0]から始まるため、そのまま書ける）。
タイルはVRAM 0x0000、マップはVRAM 0x8000（32x32に展開）。
初期化コードは手書きバイト列でアセンブラ不要。転送はDMAチャンネル0。
データはLoROMバンク境界（32KB）を跨がないよう分割して転送する。
"""
import argparse
import math
import pathlib

CODE_ADDR = 0x8000          # bank0 の実行アドレス（ファイル先頭）
DATA_OFFSET = 0x8000        # データ開始ファイル位置（bank1）
TILEMAP_VRAM = 0x8000       # バイトアドレス。BG1SC = 0x80


def lda_sta(value, addr):
    return bytes([0xA9, value, 0x8D, addr & 0xFF, addr >> 8])


def dma_block(dmap, bbad, src_offset, length, dst_setup):
    """DMAチャンネル0で1ブロック転送する列。dst_setupは宛先設定の列。"""
    bank = src_offset >> 15
    addr = 0x8000 | (src_offset & 0x7FFF)
    code = bytearray(dst_setup)
    code += lda_sta(dmap, 0x4300)            # DMAP
    code += lda_sta(bbad, 0x4301)            # BBAD
    code += lda_sta(addr & 0xFF, 0x4302)     # A1TL
    code += lda_sta(addr >> 8, 0x4303)       # A1TH
    code += lda_sta(bank, 0x4304)            # A1B
    code += lda_sta(length & 0xFF, 0x4305)   # DASL
    code += lda_sta(length >> 8, 0x4306)     # DASH
    code += lda_sta(0x01, 0x420B)            # MDMAEN: チャンネル0開始
    return bytes(code)


def transfer(blob, offset, kind, vram_word=0):
    """blobをバンク境界で分割し、転送列を返す。kind: vram / cgram"""
    code = bytearray()
    done = 0
    while done < len(blob):
        pos = offset + done
        chunk = min(len(blob) - done, 0x8000 - (pos & 0x7FFF))
        if kind == "vram":
            word = vram_word + done // 2
            setup = lda_sta(word & 0xFF, 0x2116) + lda_sta(word >> 8, 0x2117)
            code += dma_block(0x01, 0x18, pos, chunk, setup)
        else:
            setup = lda_sta(done // 2, 0x2121)   # CGADD
            code += dma_block(0x00, 0x22, pos, chunk, setup)
        done += chunk
    return bytes(code)


def build(tiles, tilemap, palette, bpp, title):
    tile_bytes = 8 * bpp
    if len(tiles) % tile_bytes or not tiles:
        raise ValueError(f"tiles.chr が{tile_bytes}バイト単位でない: {len(tiles)}")
    n_tiles = len(tiles) // tile_bytes
    if n_tiles > 1024:
        raise ValueError(f"タイルが1024を超える: {n_tiles}")
    if len(tilemap) != 32 * 28 * 2:
        raise ValueError(f"tilemapは32x28x2=1792バイト前提: {len(tilemap)}")
    entries = [int.from_bytes(tilemap[i:i + 2], "little")
               for i in range(0, len(tilemap), 2)]
    if max(e & 0x3FF for e in entries) >= n_tiles:
        raise ValueError("tilemapがtiles.chrの範囲外を参照している")
    if len(palette) % 2 or not 0 < len(palette) <= 256:
        raise ValueError(f"palette.bin は偶数で256以下: {len(palette)}")

    # マップを32x32に展開（下4行はタイル0）
    tilemap32 = tilemap + bytes(32 * 4 * 2)

    mode = 1 if bpp == 4 else 0
    code = bytearray()
    code += bytes([0x78,              # sei
                   0x18,              # clc
                   0xFB,              # xce（ネイティブモード）
                   0xC2, 0x30,        # rep #$30
                   0xA2, 0xFF, 0x1F,  # ldx #$1fff
                   0x9A,              # txs
                   0xA9, 0x00, 0x00,  # lda #$0000
                   0x5B,              # tcd（DP=0）
                   0xE2, 0x20,        # sep #$20（Aは8bit）
                   0xA9, 0x00,        # lda #$00
                   0x48,              # pha
                   0xAB])             # plb（DBR=0）
    code += lda_sta(0x8F, 0x2100)     # INIDISP: 強制ブランク
    for addr in (0x4200,              # NMITIMEN
                 0x420C,              # HDMAEN
                 0x420D,              # MEMSEL（遅いROM）
                 0x2101,              # OBSEL
                 0x2102, 0x2103,      # OAMADD
                 0x2106,              # MOSAIC
                 0x210C,              # BG34NBA
                 0x211A,              # M7SEL
                 0x2123, 0x2124, 0x2125,   # ウィンドウマスク
                 0x212A, 0x212B,      # ウィンドウ論理
                 0x212D,              # TS（サブ画面なし）
                 0x212E, 0x212F,      # TMW / TSW
                 0x2130,              # CGWSEL
                 0x2131,              # CGADSUB（色演算なし）
                 0x2132):             # COLDATA
        code += lda_sta(0x00, addr)
    code += lda_sta(mode, 0x2105)     # BGMODE
    code += lda_sta(TILEMAP_VRAM >> 10 << 2, 0x2107)  # BG1SC
    code += lda_sta(0x00, 0x210B)     # BG12NBA: BG1タイルはVRAM 0
    code += lda_sta(0x00, 0x210D) * 2  # BG1HOFS（2回書き）
    code += lda_sta(0x00, 0x210E) * 2  # BG1VOFS（2回書き）
    code += lda_sta(0x80, 0x2115)     # VMAIN: 高位書き込みで進む
    code += lda_sta(0x01, 0x212C)     # TM: BG1のみ表示

    tiles_off = DATA_OFFSET
    map_off = tiles_off + len(tiles)
    pal_off = map_off + len(tilemap32)
    code += transfer(palette, pal_off, "cgram")
    code += transfer(tiles, tiles_off, "vram", 0x0000)
    code += transfer(tilemap32, map_off, "vram", TILEMAP_VRAM // 2)

    code += lda_sta(0x0F, 0x2100)     # INIDISP: 表示、輝度最大
    code += bytes([0x80, 0xFE])       # bra $（無限ループ）
    rti_addr = CODE_ADDR + len(code)
    code += bytes([0x40])             # rti（割り込みベクタ用）

    total = pal_off + len(palette)
    size = 0x10000
    while size < total:
        size <<= 1
    rom = bytearray(size)
    rom[0:len(code)] = code
    rom[tiles_off:tiles_off + len(tiles)] = tiles
    rom[map_off:map_off + len(tilemap32)] = tilemap32
    rom[pal_off:pal_off + len(palette)] = palette

    # LoROMヘッダ（ファイル位置0x7FC0 = $00:FFC0）
    t = title.encode("ascii")[:21].ljust(21, b" ")
    rom[0x7FC0:0x7FC0 + 21] = t
    rom[0x7FD5] = 0x20                # LoROM、遅いROM
    rom[0x7FD6] = 0x00                # ROMのみ
    rom[0x7FD7] = int(math.log2(size // 1024))  # ROMサイズ
    rom[0x7FD8] = 0x00                # SRAMなし
    rom[0x7FD9] = 0x00                # 日本
    rom[0x7FDA] = 0x00                # ライセンシー
    rom[0x7FDB] = 0x00                # バージョン
    for vec in range(0x7FE0, 0x8000, 2):
        rom[vec:vec + 2] = rti_addr.to_bytes(2, "little")
    rom[0x7FFC:0x7FFE] = CODE_ADDR.to_bytes(2, "little")  # リセット
    # チェックサム4バイトの合計は補数関係から常に0x1FEになる
    checksum = (sum(rom) + 0x1FE) & 0xFFFF  # チェックサム欄はまだ0
    rom[0x7FDC:0x7FDE] = (checksum ^ 0xFFFF).to_bytes(2, "little")
    rom[0x7FDE:0x7FE0] = checksum.to_bytes(2, "little")
    return bytes(rom)


def infer_bpp(palette_len):
    return {8: 2, 64: 2, 32: 4, 256: 4}.get(palette_len)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("indir", help="snes_palettes.py / tiles.py --target snes の出力フォルダ")
    ap.add_argument("-o", "--out", required=True)
    ap.add_argument("--title", default="PIC2ROM")
    ap.add_argument("--bpp", type=int, choices=(2, 4))
    args = ap.parse_args()
    d = pathlib.Path(args.indir)
    tilemap_name = "tilemap.bin" if (d / "tilemap.bin").exists() else "nametable.bin"
    palette = (d / "palette.bin").read_bytes()
    bpp = args.bpp or infer_bpp(len(palette))
    if bpp is None:
        ap.error(f"palette.bin {len(palette)}バイトからbppを推定できない。--bppを指定")
    rom = build((d / "tiles.chr").read_bytes(),
                (d / tilemap_name).read_bytes(),
                palette, bpp, args.title)
    pathlib.Path(args.out).write_bytes(rom)
    print(f"{args.out}: {len(rom)} bytes, {bpp}bpp, Mode{1 if bpp == 4 else 0}")


if __name__ == "__main__":
    main()
