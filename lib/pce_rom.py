#!/usr/bin/env python3
# /// script
# dependencies = []
# ///
"""pce_rom.py - md_pce_palettes.py --target pce の出力から表示専用PCE ROMを作る。

使い方:
  uv run lib/md_pce_palettes.py docs/sample/great-wave.jpg --target pce -o out-pce
  uv run lib/pce_rom.py out-pce -o great-wave-pce.pce

入力フォルダの tiles.chr / tilemap.bin（32x28=256x224の16bit
リトルエンディアンBATエントリ）/ palette.bin（VCE形式512バイト）を
HuCard形式（ヘッダなし、8KBバンク単位）に埋め込む。初期化コードは
手書きHuC6280バイト列でアセンブラ不要。

配置:
  - バンク0（論理$E000、リセット時のMPR7=0前提）にコードとベクタ
  - バンク1以降にBAT・タイル・パレット。転送時はMPR4（論理$8000）へ
    対象バンクを写し、バンク境界で区切ってCPUコピーする
  - VRAM（ワード単位）: BAT $0000（32x32へ展開、下4行は空タイル）、
    タイル $1000（先頭1枚は全画素0の空タイルで、実タイルは番号$101から。
    BATエントリのタイル番号へ$101を足す）、SATB $7F00（0で埋める）
  - VCEパレットはBG 256色を書き、スプライト側256色は0で埋める。
    色0はエントリ0の共通背景色（md_pce_palettes.py の前提どおり）

VDCタイミングは256x224の標準値（HSR $0202 / HDR $031F / VPR $0F02 /
VDW $00DF / VCR $0004）、VCEは5.37MHz・262ライン・カラーバースト有り
（$0400=0）。BGのみ有効・スプライト無効・割り込み全禁止で静止画を出す。
PSGは全チャンネル消音する。
"""
import argparse
import pathlib

CODE_ADDR = 0xE000          # バンク0の論理アドレス
BAT_WORDS = 32 * 32
TILE_VRAM = 0x1000          # 空タイルのワードアドレス
TILE_BASE = TILE_VRAM // 16 + 1   # 実タイル先頭のBATタイル番号 ($101)
SATB_VRAM = 0x7F00
BANK = 0x2000

# ゼロページ変数（論理$2000ページ）
ZP_SRC, ZP_CNT = 0x00, 0x02     # 転送元ポインタ / 残りバイト数（偶数）


class Asm:
    """ラベルと相対分岐だけを持つ最小のHuC6280アセンブラ。"""

    def __init__(self, org):
        self.org = org
        self.code = bytearray()
        self.labels = {}
        self.fixups = []        # (位置, 種別, ラベル)

    @property
    def pc(self):
        return self.org + len(self.code)

    def label(self, name):
        assert name not in self.labels, name
        self.labels[name] = self.pc

    def emit(self, *bs):
        self.code += bytes(bs)

    def imm(self, op, value):
        self.emit(op, value & 0xFF)

    def abs(self, op, addr):
        self.emit(op, addr & 0xFF, addr >> 8)

    def branch(self, op, name):
        self.emit(op, 0)
        self.fixups.append((len(self.code) - 1, "rel", name))

    def jmp(self, op, name):
        self.emit(op, 0, 0)
        self.fixups.append((len(self.code) - 2, "abs", name))

    def finish(self):
        for pos, kind, name in self.fixups:
            target = self.labels[name]
            if kind == "rel":
                disp = target - (self.org + pos + 1)
                assert -128 <= disp <= 127, (name, disp)
                self.code[pos] = disp & 0xFF
            else:
                self.code[pos:pos + 2] = target.to_bytes(2, "little")
        return bytes(self.code)


def vdc_reg(a, reg, value):
    """ST0/ST1/ST2 でVDCレジスタへ16bit値を書く。"""
    a.imm(0x03, reg)                    # st0 #reg
    a.imm(0x13, value & 0xFF)           # st1 #lo
    a.imm(0x23, value >> 8)             # st2 #hi


def set_zp16(a, zp, value):
    a.imm(0xA9, value & 0xFF)           # lda #lo
    a.imm(0x85, zp)                     # sta zp
    a.imm(0xA9, value >> 8)             # lda #hi
    a.imm(0x85, zp + 1)                 # sta zp+1


def copy_setup(a, bank, src_logical, count):
    a.imm(0xA9, bank)                   # lda #bank
    a.imm(0x53, 0x10)                   # tam #$10（MPR4 = 論理$8000）
    set_zp16(a, ZP_SRC, src_logical)
    set_zp16(a, ZP_CNT, count)


def make_code(chunks):
    """chunks: (種別, バンク, 論理アドレス, バイト数, VRAMワードアドレス)
    種別は vram / vce / vce_zero。vce_zeroはバンク・アドレスを使わない。"""
    a = Asm(CODE_ADDR)
    a.label("reset")
    a.emit(0x78)                        # sei
    a.emit(0xD4)                        # csh（高速モード）
    a.emit(0xD8)                        # cld
    a.imm(0xA2, 0xFF)                   # ldx #$FF
    a.emit(0x9A)                        # txs
    a.imm(0xA9, 0xFF)                   # lda #$FF
    a.imm(0x53, 0x01)                   # tam #$01（MPR0 = I/O）
    a.imm(0xA9, 0xF8)                   # lda #$F8
    a.imm(0x53, 0x02)                   # tam #$02（MPR1 = RAM、ZP/スタック）
    a.imm(0xA9, 0x07)                   # lda #$07
    a.abs(0x8D, 0x1402)                 # sta $1402（割り込み全禁止）
    # PSG消音（全6チャンネル無効＋メイン音量0）
    a.imm(0xA2, 5)                      # ldx #5
    a.label("psg_loop")
    a.abs(0x8E, 0x0800)                 # stx $0800（チャンネル選択）
    a.abs(0x9C, 0x0804)                 # stz $0804（無効・音量0）
    a.emit(0xCA)                        # dex
    a.branch(0x10, "psg_loop")          # bpl psg_loop
    a.abs(0x9C, 0x0801)                 # stz $0801（メイン音量0）
    # VCE: 5.37MHz・262ライン・カラーバースト有り
    a.abs(0x9C, 0x0400)                 # stz $0400
    # VDC初期化（表示OFFのまま転送し、最後にBGを有効化）
    vdc_reg(a, 5, 0x0000)               # CR: BG/SPR無効、増分+1、割り込み無効
    vdc_reg(a, 6, 0x0000)               # RCR
    vdc_reg(a, 7, 0x0000)               # BXR
    vdc_reg(a, 8, 0x0000)               # BYR
    vdc_reg(a, 9, 0x0000)               # MWR: BAT 32x32
    vdc_reg(a, 10, 0x0202)              # HSR
    vdc_reg(a, 11, 0x031F)              # HDR: 表示幅32タイル
    vdc_reg(a, 12, 0x0F02)              # VPR
    vdc_reg(a, 13, 0x00DF)              # VDW: 224ライン
    vdc_reg(a, 14, 0x0004)              # VCR
    vdc_reg(a, 15, 0x0000)              # DCR: DMA割り込み・自動転送は後で

    for kind, bank, src, count, vram in chunks:
        if kind == "vram":
            copy_setup(a, bank, src, count)
            vdc_reg(a, 0, vram)         # MAWR
            a.imm(0x03, 2)              # st0 #2（VRAMデータ）
            a.jmp(0x20, "copy_vram")    # jsr copy_vram
        elif kind == "vce":
            copy_setup(a, bank, src, count)
            a.abs(0x9C, 0x0402)         # stz $0402（CTA下位=0）
            a.abs(0x9C, 0x0403)         # stz $0403（CTA上位=0）
            a.jmp(0x20, "copy_vce")     # jsr copy_vce
        else:                           # vce_zero: CTA続きへ0を書く
            set_zp16(a, ZP_CNT, count)
            a.jmp(0x20, "zero_vce")     # jsr zero_vce

    # SATBを0で埋めてから自動転送を有効化（スプライト自体は無効のまま）
    set_zp16(a, ZP_CNT, 256 * 2)
    vdc_reg(a, 0, SATB_VRAM)            # MAWR
    a.imm(0x03, 2)                      # st0 #2
    a.jmp(0x20, "zero_vram")            # jsr zero_vram
    vdc_reg(a, 19, SATB_VRAM)           # SATBアドレス
    vdc_reg(a, 15, 0x0010)              # DCR: SATB自動転送のみ有効
    vdc_reg(a, 5, 0x0080)               # CR: BG有効、SPR無効
    a.label("halt")
    a.branch(0x80, "halt")              # bra halt

    # 転送サブルーチン群。いずれもZP_CNTバイト（偶数）を2バイトずつ運ぶ。
    # 下位→上位の順に書くと宛先アドレスが自動加算される前提。
    def advance(a, loop):
        # ZP_SRC += 2 / ZP_CNT -= 2 / 残りがあればloopへ
        a.imm(0xA5, ZP_SRC)             # lda src
        a.emit(0x18)                    # clc
        a.imm(0x69, 2)                  # adc #2
        a.imm(0x85, ZP_SRC)             # sta src
        a.branch(0x90, "src_ok_" + loop)    # bcc
        a.imm(0xE6, ZP_SRC + 1)         # inc src+1
        a.label("src_ok_" + loop)
        a.imm(0xA5, ZP_CNT)             # lda cnt
        a.emit(0x38)                    # sec
        a.imm(0xE9, 2)                  # sbc #2
        a.imm(0x85, ZP_CNT)             # sta cnt
        a.branch(0xB0, "cnt_ok_" + loop)    # bcs
        a.imm(0xC6, ZP_CNT + 1)         # dec cnt+1
        a.label("cnt_ok_" + loop)
        a.imm(0xA5, ZP_CNT)             # lda cnt
        a.imm(0x05, ZP_CNT + 1)         # ora cnt+1
        a.branch(0xD0, loop)            # bne loop

    for name, lo_port, hi_port, from_src in (
            ("copy_vram", 0x0002, 0x0003, True),
            ("copy_vce", 0x0404, 0x0405, True),
            ("zero_vram", 0x0002, 0x0003, False),
            ("zero_vce", 0x0404, 0x0405, False)):
        a.label(name)
        if from_src:
            a.imm(0xA0, 0)              # ldy #0
            a.imm(0xB1, ZP_SRC)         # lda (src),y
            a.abs(0x8D, lo_port)        # sta lo
            a.emit(0xC8)                # iny
            a.imm(0xB1, ZP_SRC)         # lda (src),y
            a.abs(0x8D, hi_port)        # sta hi
        else:
            a.abs(0x9C, lo_port)        # stz lo
            a.abs(0x9C, hi_port)        # stz hi
        advance(a, name)
        a.emit(0x60)                    # rts

    a.label("irq")
    a.emit(0x40)                        # rti
    return a.finish(), a.labels


def build(tiles, tilemap, palette):
    if len(tiles) % 32 or not tiles:
        raise ValueError(f"tiles.chr が32バイト単位でない: {len(tiles)}")
    n_tiles = len(tiles) // 32
    if TILE_VRAM + 16 + n_tiles * 16 > SATB_VRAM:
        raise ValueError(f"タイルがSATB配置に収まらない: {n_tiles}")
    if len(tilemap) % 2:
        raise ValueError("tilemap.bin が偶数バイトでない")
    entries = [int.from_bytes(tilemap[i:i + 2], "little")
               for i in range(0, len(tilemap), 2)]
    if len(entries) != 32 * 28:
        raise ValueError(f"tilemapは32x28前提: {len(entries)}エントリ")
    if max(e & 0xFFF for e in entries) >= n_tiles:
        raise ValueError("tilemapがtiles.chrの範囲外を参照している")
    if len(palette) != 512:
        raise ValueError(f"palette.bin は512バイト前提: {len(palette)}")

    # BATを32x32へ展開（下4行は空タイル$100）。実タイル番号へ$101を足す
    bat = bytearray(BAT_WORDS * 2)
    for i in range(BAT_WORDS):
        entry = TILE_VRAM // 16
        if i < len(entries):
            entry = (entries[i] & 0xF000) | ((entries[i] & 0xFFF) + TILE_BASE)
        bat[i * 2:i * 2 + 2] = entry.to_bytes(2, "little")
    tiles_data = bytes(32) + tiles      # 先頭に空タイル

    # データはバンク1以降へ連続配置し、転送チャンクはバンク境界で切る
    blobs = [("vram", bat, 0), ("vram", tiles_data, TILE_VRAM),
             ("vce", palette, 0)]
    data = bytearray()
    chunks = []
    for kind, blob, vram in blobs:
        offset = BANK + len(data)       # ROMファイル内オフセット
        data += blob
        done = 0
        while done < len(blob):
            pos = offset + done
            take = min(len(blob) - done, BANK - pos % BANK)
            assert take % 2 == 0
            chunks.append((kind, pos // BANK, 0x8000 + pos % BANK, take,
                           vram + done // 2 if kind == "vram" else 0))
            done += take
    chunks.append(("vce_zero", 0, 0, 256 * 2, 0))   # スプライト側パレット

    code, labels = make_code(chunks)
    assert len(code) < BANK - 10, f"コードがバンク0に収まらない: {len(code)}"
    total = BANK + len(data)
    size = 0x8000
    while size < total:
        size <<= 1
    rom = bytearray(size)
    rom[0:len(code)] = code
    # ベクタ（バンク0末尾）: IRQ2/IRQ1/TIMER/NMIはrti、RESETはコード先頭
    for i in range(4):
        rom[BANK - 10 + i * 2:BANK - 8 + i * 2] = \
            labels["irq"].to_bytes(2, "little")
    rom[BANK - 2:BANK] = labels["reset"].to_bytes(2, "little")
    rom[BANK:BANK + len(data)] = data
    return bytes(rom), n_tiles, len(code)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("indir", help="md_pce_palettes.py --target pce の出力フォルダ")
    ap.add_argument("-o", "--out", required=True)
    args = ap.parse_args()
    d = pathlib.Path(args.indir)
    rom, n_tiles, code_len = build((d / "tiles.chr").read_bytes(),
                                   (d / "tilemap.bin").read_bytes(),
                                   (d / "palette.bin").read_bytes())
    pathlib.Path(args.out).write_bytes(rom)
    print(f"{args.out}: {len(rom)} bytes, 256x224, "
          f"tiles={n_tiles}, code={code_len} bytes")


if __name__ == "__main__":
    main()
