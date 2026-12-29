#!/usr/bin/env python3
# /// script
# dependencies = []
# ///
"""md_rom.py - md_pce_palettes.py --target md の出力から表示専用MD ROMを作る。

使い方:
  uv run lib/md_pce_palettes.py docs/sample/great-wave.jpg --target md -o out-md
  uv run lib/md_rom.py out-md -o great-wave-md.bin [--title PIC2ROM]

入力フォルダの tiles.chr / tilemap.bin（40x28=H40 320x224、または
32x28=H32 256x224の16bitビッグエンディアンエントリ）/ palette.bin
（CRAM形式128バイト）を埋め込む。初期化コードは手書き68000バイト列で
アセンブラ不要。転送はDMAでなくCPUコピー（表示OFF中なので速度は足りる）。

VRAM配置: タイル 0x0000（先頭に透明タイルを1枚足し、エントリのタイル
番号を+1する。Plane Bやマップ余白を0で埋めると透明になるため）、
Plane A 0xC000（64x32に展開）、スプライト表 0xD800、Plane B 0xE000、
ウィンドウ 0xF000（無効）、水平スクロール表 0xFC00。
Plane B・スプライト表先頭・スクロール初期値は0で潰す（VRAM/VSRAMの
不定値が絵に重ならないため）。背景色はレジスタ7=0（パレット0色0）で、
md_pce_palettes.py の前提と合わせる。Z80には DI; HALT を置いて止め、
PSGは消音する。TMSSはバージョン判定の上で 'SEGA' を書く。
"""
import argparse
import pathlib

CODE_ADDR = 0x200
PLANE_A = 0xC000
PLANE_B = 0xE000
SPRITE_TABLE = 0xD800
HSCROLL_TABLE = 0xFC00
VDP_DATA = 0xC00000
VDP_CTRL = 0xC00004


def move_w_imm_abs(value, addr):
    return b"\x33\xfc" + value.to_bytes(2, "big") + addr.to_bytes(4, "big")


def move_l_imm_abs(value, addr):
    return b"\x23\xfc" + value.to_bytes(4, "big") + addr.to_bytes(4, "big")


def move_b_imm_abs(value, addr):
    return b"\x13\xfc" + value.to_bytes(2, "big") + addr.to_bytes(4, "big")


def vdp_command(kind, addr):
    """kind: vram / cram / vsram。制御ポートへ書く32bitコマンド。"""
    base = {"vram": 0x40000000, "cram": 0xC0000000,
            "vsram": 0x40000010}[kind]
    return base | ((addr & 0x3FFF) << 16) | (addr >> 14)


def copy_block(kind, vram_addr, src, length):
    """ROMのsrcからlengthバイト（偶数）をVDPメモリへCPUコピーする列。"""
    assert length % 2 == 0 and 0 < length // 2 <= 0x10000
    code = bytearray()
    code += move_l_imm_abs(vdp_command(kind, vram_addr), VDP_CTRL)
    code += b"\x41\xf9" + src.to_bytes(4, "big")        # lea src, a0
    code += b"\x30\x3c" + (length // 2 - 1).to_bytes(2, "big")  # move.w #n-1,d0
    code += b"\x33\xd8" + VDP_DATA.to_bytes(4, "big")    # loop: move.w (a0)+,data
    code += b"\x51\xc8\xff\xf8"                          # dbra d0, loop
    return bytes(code)


def zero_block(kind, vram_addr, words):
    """VDPメモリのwordsワードを0で埋める列（d1=0前提）。"""
    code = bytearray()
    code += move_l_imm_abs(vdp_command(kind, vram_addr), VDP_CTRL)
    code += b"\x30\x3c" + (words - 1).to_bytes(2, "big")  # move.w #n-1,d0
    code += b"\x33\xc1" + VDP_DATA.to_bytes(4, "big")    # loop: move.w d1,data
    code += b"\x51\xc8\xff\xf8"                          # dbra d0, loop
    return bytes(code)


def build(tiles, tilemap, palette, title):
    if len(tiles) % 32 or not tiles:
        raise ValueError(f"tiles.chr が32バイト単位でない: {len(tiles)}")
    n_tiles = len(tiles) // 32
    if (n_tiles + 1) * 32 > PLANE_A:
        raise ValueError(f"タイルがPlane A配置に収まらない: {n_tiles}")
    if len(tilemap) % 2:
        raise ValueError("tilemap.bin が偶数バイトでない")
    entries = [int.from_bytes(tilemap[i:i + 2], "big")
               for i in range(0, len(tilemap), 2)]
    if len(entries) == 40 * 28:
        width, h40 = 40, True
    elif len(entries) == 32 * 28:
        width, h40 = 32, False
    else:
        raise ValueError(f"tilemapは40x28か32x28前提: {len(entries)}エントリ")
    if max(e & 0x7FF for e in entries) >= n_tiles:
        raise ValueError("tilemapがtiles.chrの範囲外を参照している")
    if len(palette) != 128:
        raise ValueError(f"palette.bin は128バイト前提: {len(palette)}")

    # タイル0を透明用に空け、Plane Aを64x32に展開（余白は0=透明）
    tiles_data = bytes(32) + tiles
    plane_a = bytearray(64 * 32 * 2)
    for y in range(28):
        for x in range(width):
            entry = entries[y * width + x] + 1  # タイル番号だけ+1
            pos = (y * 64 + x) * 2
            plane_a[pos:pos + 2] = entry.to_bytes(2, "big")

    def make_code(tiles_off, map_off, pal_off):
        code = bytearray()
        code += b"\x46\xfc\x27\x00"              # move.w #$2700, sr（割り込み禁止）
        # TMSS: バージョン低4bitが0でなければ 'SEGA' を書く
        code += b"\x10\x39" + (0xA10001).to_bytes(4, "big")  # move.b $A10001,d0
        code += b"\x02\x00\x00\x0f"              # andi.b #$0F,d0
        code += b"\x67\x0a"                      # beq.b skip（次の10バイトを飛ばす）
        code += move_l_imm_abs(0x53454741, 0xA14000)  # move.l #'SEGA',$A14000
        # Z80に DI; HALT を置いて止める
        code += move_w_imm_abs(0x0100, 0xA11100)  # バス要求
        code += move_w_imm_abs(0x0100, 0xA11200)  # リセット解除（許可待ちのため）
        code += b"\x08\x39\x00\x00" + (0xA11100).to_bytes(4, "big")  # wait: btst #0,$A11100
        code += b"\x66\xf6"                      # bne.b wait
        code += move_b_imm_abs(0xF3, 0xA00000)   # DI
        code += move_b_imm_abs(0x76, 0xA00001)   # HALT
        code += move_w_imm_abs(0x0000, 0xA11200)  # リセット assert
        code += b"\x30\x3c\x00\x63"              # move.w #99,d0（26us以上待つ）
        code += b"\x51\xc8\xff\xfe"              # dbra d0,$
        code += move_w_imm_abs(0x0100, 0xA11200)  # リセット解除
        code += move_w_imm_abs(0x0000, 0xA11100)  # バス返却
        # PSG消音（4チャンネルとも最大減衰）
        for value in (0x9F, 0xBF, 0xDF, 0xFF):
            code += move_b_imm_abs(value, 0xC00011)
        # VDPレジスタ（表示OFFで設定し、最後に表示ON）
        regs = [0x04, 0x04, 0x30, 0x3C, 0x07, 0x6C, 0x00, 0x00,
                0x00, 0x00, 0xFF, 0x00, 0x81 if h40 else 0x00, 0x3F,
                0x00, 0x02, 0x01, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00]
        for reg, value in enumerate(regs):
            code += move_w_imm_abs(0x8000 | (reg << 8) | value, VDP_CTRL)
        code += b"\x72\x00"                      # moveq #0,d1（zero_block用）
        code += copy_block("cram", 0, pal_off, len(palette))
        code += copy_block("vram", 0, tiles_off, len(tiles_data))
        code += copy_block("vram", PLANE_A, map_off, len(plane_a))
        code += zero_block("vram", PLANE_B, 64 * 32)   # Plane Bは透明で埋める
        code += zero_block("vram", SPRITE_TABLE, 4)    # 先頭スプライトで終端
        code += zero_block("vram", HSCROLL_TABLE, 2)   # 水平スクロール0
        code += zero_block("vsram", 0, 2)              # 垂直スクロール0
        code += move_w_imm_abs(0x8100 | 0x44, VDP_CTRL)  # 表示ON（割り込みなし）
        code += b"\x60\xfe"                      # bra.s $（無限ループ）
        code += b"\x4e\x73"                      # rte（割り込みベクタ用）
        return bytes(code)

    code_len = len(make_code(0, 0, 0))  # アドレスは固定長なので長さは不変
    tiles_off = CODE_ADDR + code_len
    map_off = tiles_off + len(tiles_data)
    pal_off = map_off + len(plane_a)
    code = make_code(tiles_off, map_off, pal_off)
    rte_addr = CODE_ADDR + len(code) - 2

    total = pal_off + len(palette)
    size = 0x8000
    while size < total:
        size <<= 1
    rom = bytearray(size)
    # ベクタ: 初期SSPとPC以外は全てrteへ
    rom[0:4] = (0x00FFE000).to_bytes(4, "big")
    rom[4:8] = CODE_ADDR.to_bytes(4, "big")
    for vec in range(8, 0x100, 4):
        rom[vec:vec + 4] = rte_addr.to_bytes(4, "big")
    # ヘッダ（0x100-0x1FF）
    def put(pos, data, width_):
        rom[pos:pos + width_] = data[:width_].ljust(width_, b" ")
    put(0x100, b"SEGA MEGA DRIVE", 16)
    put(0x110, b"(C)PIC2ROM 2026", 16)
    t = title.encode("ascii")[:48]
    put(0x120, t, 48)                            # 国内タイトル
    put(0x150, t, 48)                            # 海外タイトル
    put(0x180, b"GM 00000000-00", 14)
    put(0x190, b"J", 16)                         # 対応入出力
    rom[0x1A0:0x1A4] = (0).to_bytes(4, "big")    # ROM開始
    rom[0x1A4:0x1A8] = (size - 1).to_bytes(4, "big")  # ROM終了
    rom[0x1A8:0x1AC] = (0x00FF0000).to_bytes(4, "big")  # RAM開始
    rom[0x1AC:0x1B0] = (0x00FFFFFF).to_bytes(4, "big")  # RAM終了
    put(0x1F0, b"JUE", 16)                       # リージョン
    rom[CODE_ADDR:CODE_ADDR + len(code)] = code
    rom[tiles_off:tiles_off + len(tiles_data)] = tiles_data
    rom[map_off:map_off + len(plane_a)] = plane_a
    rom[pal_off:pal_off + len(palette)] = palette
    # チェックサム: 0x200以降のワード総和（16bit）
    checksum = sum(int.from_bytes(rom[i:i + 2], "big")
                   for i in range(0x200, size, 2)) & 0xFFFF
    rom[0x18E:0x190] = checksum.to_bytes(2, "big")
    return bytes(rom), width


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("indir", help="md_pce_palettes.py --target md の出力フォルダ")
    ap.add_argument("-o", "--out", required=True)
    ap.add_argument("--title", default="PIC2ROM")
    args = ap.parse_args()
    d = pathlib.Path(args.indir)
    rom, width = build((d / "tiles.chr").read_bytes(),
                       (d / "tilemap.bin").read_bytes(),
                       (d / "palette.bin").read_bytes(), args.title)
    pathlib.Path(args.out).write_bytes(rom)
    print(f"{args.out}: {len(rom)} bytes, {'H40 320x224' if width == 40 else 'H32 256x224'}")


if __name__ == "__main__":
    main()
