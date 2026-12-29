#!/usr/bin/env python3
# /// script
# dependencies = ["pillow", "numpy"]
# ///
"""pic2rom.py - 画像をレトロ機種のタイル・パレット・表示ROMへ変換する。

機種は2系統に分かれる。
  NES / GB: 4色1パレット。最小構成のROMで1枚絵や背景に使う
  SNES / MD / PCE: タイルごとにパレットを選ぶ。色数は多いがROMも大きい

使い方:
  uv run pic2rom.py input.png --preset nes-bg -o out --rom out.nes
  uv run frame.py input.png --aspect nes -o - | \\
      uv run pic2rom.py - --preset nes-full -o out --rom out.nes
  uv run pic2rom.py --preset help
  uv run pic2rom.py --usage

プリセットの中身は個別オプションで上書きできる。再現用の個別オプションは
--preset help が一覧表示する。入力は - で標準入力（PNG等）。
出力フォルダには tiles.chr / nametable.bin または tilemap.bin /
palette.bin / preview.png が入る。preview.png は出力バイナリの復号結果。
"""
import argparse
import io
import pathlib
import sys

from PIL import Image

# 変換エンジンとROM生成は lib/ にある
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent / "lib"))

PRESETS = {
    # 名前: (説明, 設定)
    "nes-bg": ("NES背景用。画面の1/4、64タイルで残りを文字やUIに回せる",
               dict(target="nes", method="pillow", size="128x120", tiles=64)),
    "nes-full": ("NES全画面1枚絵。256タイル使い切る",
                 dict(target="nes", method="pillow", size="256x240",
                      tiles=256)),
    "nes-mono": ("NES白黒4階調。網掛けで階調を出す",
                 dict(target="nes", method="halftone", size="256x240",
                      tiles=256)),
    "gb": ("GB全画面。網掛けの白黒4階調",
           dict(target="gb", method="halftone", size="160x144", tiles=256)),
    "gb-fs": ("GB全画面。誤差拡散の白黒4階調",
              dict(target="gb", method="error-diffusion", size="160x144",
                   tiles=256)),
    "snes": ("SNES全画面。8パレットx16色、誤差拡散",
             dict(target="snes", method="fs", size="256x224", tiles=1024,
                  palettes=8, colors=16)),
    "snes-bg": ("SNES背景用。256タイルまで減らして他に回せる",
                dict(target="snes", method="fs", size="256x224", tiles=256,
                     palettes=8, colors=16)),
    "snes-2bpp": ("SNES 2bpp。8パレットx4色",
                  dict(target="snes", method="fs", size="256x224",
                       tiles=1024, palettes=8, colors=4)),
    "md": ("メガドライブ全画面。320x224、4パレットx16色、誤差拡散",
           dict(target="md", method="fs", size="320x224", tiles=2048)),
    "md-bg": ("メガドライブ背景用。256タイルまで減らす",
              dict(target="md", method="fs", size="320x224", tiles=256)),
    "pce": ("PCエンジン全画面。16パレットx16色、誤差拡散",
            dict(target="pce", method="fs", size="256x224", tiles=2048)),
    "pce-bg": ("PCエンジン背景用。256タイルまで減らす",
               dict(target="pce", method="fs", size="256x224", tiles=256)),
}


def preset_help():
    print("プリセット一覧（再現用の個別オプション付き）")
    for name, (desc, cfg) in PRESETS.items():
        opts = " ".join(f"--{k} {v}" for k, v in cfg.items())
        print(f"  --preset {name}")
        print(f"      {desc}")
        print(f"      再現: uv run pic2rom.py input.png {opts} -o out")


def load_image(path):
    if path == "-":
        return Image.open(io.BytesIO(sys.stdin.buffer.read())).convert("RGB")
    return Image.open(path).convert("RGB")


def run_small(img, cfg, out):
    """NES/GB: 4色化してタイル化する。"""
    import quantize
    import tiles as tiles_mod
    w, h = (int(v) for v in cfg["size"].split("x"))
    img = img.resize((w, h), Image.LANCZOS)
    indexed, palette = quantize.convert(img, cfg["method"], cfg["target"])
    im = quantize.indexed_image(indexed, palette)
    tiles, nametable, palette, indexed = tiles_mod.convert(
        im, cfg["target"], cfg["tiles"])
    tiles_mod.write_out(out, cfg["target"], tiles, nametable,
                        palette, indexed)
    return tiles, nametable, palette, (w, h)


def run_large(img, cfg, out):
    """SNES/MD/PCE: タイル単位パレット割り当て。"""
    w, h = (int(v) for v in cfg["size"].split("x"))
    img = img.resize((w, h), Image.LANCZOS)
    out = pathlib.Path(out)
    out.mkdir(parents=True, exist_ok=True)
    if cfg["target"] == "snes":
        import snes_palettes as sp
        import tilelimit
        strength = 16.0 if cfg["colors"] > 4 else 40.0
        palettes, assign, indexed, mse = sp.convert(
            img, cfg["palettes"], cfg["colors"], 8,
            cfg["method"], strength)
        uniq, cells = tilelimit.reduce_tiles(
            indexed, assign, palettes, cfg["tiles"], allow_flip=True)
        tilemap = [no | (pal << 10) | (fx << 14) | (fy << 15)
                   for no, pal, (fx, fy) in cells]
        chr_data = sp.chr_bytes(uniq, cfg["colors"])
        (out / "tiles.chr").write_bytes(chr_data)
        (out / "tilemap.bin").write_bytes(
            b"".join(e.to_bytes(2, "little") for e in tilemap))
        (out / "palette.bin").write_bytes(
            b"".join(sp.bgr555_bytes(c) for pal in palettes for c in pal))
        preview = Image.new("RGB", (w, h))
        preview.putdata(sp.decode_check(chr_data, tilemap, palettes,
                                        cfg["colors"], w // 8, h // 8))
        preview.resize((w * 2, h * 2), Image.NEAREST).save(
            out / "preview.png")
        print(f"target=snes size={cfg['size']} palettes={cfg['palettes']} "
              f"colors={cfg['colors']} dither={cfg['method']} "
              f"PSNR={sp.psnr(mse):.2f}dB unique tiles={len(uniq)}")
    else:
        import md_pce_palettes as mp
        import snes_palettes as sp
        palettes, assign, indexed, mse, uniq, tilemap = mp.convert_target(
            img, cfg["target"], cfg["method"], limit=cfg["tiles"])
        spec = mp.TARGETS[cfg["target"]]
        chr_data = mp.chr_bytes(cfg["target"], uniq)
        (out / "tiles.chr").write_bytes(chr_data)
        (out / "tilemap.bin").write_bytes(
            mp.tilemap_bytes(cfg["target"], tilemap))
        (out / "palette.bin").write_bytes(
            mp.palette_bytes(cfg["target"], palettes, spec["levels"]))
        preview = Image.new("RGB", (w, h))
        preview.putdata(mp.decode_check(cfg["target"], chr_data, tilemap,
                                        palettes, w // 8, h // 8))
        preview.resize((w * 2, h * 2), Image.NEAREST).save(
            out / "preview.png")
        print(f"target={cfg['target']} size={cfg['size']} "
              f"dither={cfg['method']} PSNR={sp.psnr(mse):.2f}dB "
              f"unique tiles={len(uniq)}")
    return (w, h)


def make_rom(cfg, out, rom_path, size, small_result=None):
    d = pathlib.Path(out)
    target = cfg["target"]
    if target == "nes":
        import nes_rom
        tiles, nametable, palette, (w, h) = small_result
        import nes4
        rom = nes_rom.build(nes4.chr_bytes(tiles, "nes"), nametable,
                            w // 8, h // 8, [i for i, _ in palette])
    elif target == "gb":
        import gb_rom
        rom = gb_rom.build((d / "tiles.chr").read_bytes(),
                           (d / "nametable.bin").read_bytes(),
                           (d / "palette.bin").read_bytes()[0], "PIC2ROM")
    elif target == "snes":
        import snes_rom
        bpp = 4 if cfg["colors"] > 4 else 2
        rom = snes_rom.build((d / "tiles.chr").read_bytes(),
                             (d / "tilemap.bin").read_bytes(),
                             (d / "palette.bin").read_bytes(), bpp,
                             "PIC2ROM")
    elif target == "md":
        import md_rom
        rom, _ = md_rom.build((d / "tiles.chr").read_bytes(),
                              (d / "tilemap.bin").read_bytes(),
                              (d / "palette.bin").read_bytes(), "PIC2ROM")
    else:
        import pce_rom
        rom, _, _ = pce_rom.build((d / "tiles.chr").read_bytes(),
                                  (d / "tilemap.bin").read_bytes(),
                                  (d / "palette.bin").read_bytes())
    pathlib.Path(rom_path).write_bytes(rom)
    print(f"rom: {rom_path} ({len(rom)} bytes)")


def main():
    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("input", nargs="?", help="入力画像（-で標準入力）")
    ap.add_argument("-o", "--out", default="out", help="出力フォルダ")
    ap.add_argument("--preset", help="プリセット名。helpで一覧表示")
    ap.add_argument("--rom", help="表示ROMの出力先ファイル")
    ap.add_argument("--target", choices=["nes", "gb", "snes", "md", "pce"],
                    help="対象機種")
    ap.add_argument("--method",
                    choices=["pillow", "halftone", "error-diffusion",
                             "fs", "bayer8", "none"],
                    help="減色手法。NES/GBはpillow/halftone/error-diffusion、"
                         "他機種はfs/bayer8/none")
    ap.add_argument("--size", help="最終サイズ WxH")
    ap.add_argument("--tiles", type=int, help="タイル数上限")
    ap.add_argument("--palettes", type=int, help="SNESのパレット本数")
    ap.add_argument("--colors", type=int, help="SNESの1パレット色数（4か16）")
    ap.add_argument("--usage", action="store_true",
                    help="最小の使い方だけ表示して終わる")
    args = ap.parse_args()

    if args.usage:
        print("使い方: uv run pic2rom.py input.png --preset nes-bg -o out "
              "[--rom out.nes]")
        print("プリセット一覧: uv run pic2rom.py --preset help")
        return
    if args.preset == "help":
        preset_help()
        return
    if not args.input:
        ap.error("入力画像を指定すること（--preset help で一覧）")

    cfg = dict(target="nes", method="pillow", size="256x240", tiles=256,
               palettes=8, colors=16)
    if args.preset:
        if args.preset not in PRESETS:
            ap.error(f"未知のプリセット: {args.preset}（--preset help で一覧）")
        cfg.update(PRESETS[args.preset][1])
    for key in ("target", "method", "size", "tiles", "palettes", "colors"):
        value = getattr(args, key)
        if value is not None:
            cfg[key] = value
    # 機種の標準解像度が前提のROM生成に合わせ、サイズは8の倍数に限る
    w, h = (int(v) for v in cfg["size"].split("x"))
    if w % 8 or h % 8:
        ap.error(f"--size は8の倍数: {cfg['size']}")

    img = load_image(args.input)
    if cfg["target"] in ("nes", "gb"):
        # NESで余白がある場合は空タイル1枚ぶんを上限から引く
        if args.rom and cfg["target"] == "nes" and (w, h) != (256, 240):
            cfg["tiles"] = min(cfg["tiles"], 255)
        result = run_small(img, cfg, args.out)
        tiles = result[0]
        print(f"target={cfg['target']} size={cfg['size']} "
              f"method={cfg['method']} unique tiles={len(tiles)}")
        if args.rom:
            make_rom(cfg, args.out, args.rom, (w, h), result)
    else:
        run_large(img, cfg, args.out)
        if args.rom:
            make_rom(cfg, args.out, args.rom, (w, h))


if __name__ == "__main__":
    main()
