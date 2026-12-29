#!/usr/bin/env python3
# /// script
# dependencies = ["pillow"]
# ///
"""frame.py - 拡大縮小せず、比率に合わせて中央で切るか黒帯を付ける。

使い方:
  uv run frame.py input.png -o output.png --aspect nes --basis width
  uv run frame.py input.png -o - --aspect nes | 次のコマンド -
  uv run frame.py input.png -o output.png --aspect 16 9 --basis height

--aspect はプリセット名（gb/nes/snes/retro/wide）か数字2つ。
--basis は基準にする辺（width/height）。もう一方は比率から決まり、
足りなければ黒帯、余れば中央で切る。
"""
import argparse
import io
import sys

from PIL import Image

PRESETS = {
    "gb": (10, 9),
    "nes": (16, 15),
    "snes": (8, 7),
    "retro": (4, 3),
    "wide": (16, 9),
}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("input", nargs="?")
    ap.add_argument("-o", "--out")
    ap.add_argument("--aspect", nargs="+", default=["nes"],
                    help="プリセット名か数字2つ（既定nes）")
    ap.add_argument("--basis", choices=["width", "height"], default="width",
                    help="基準にする辺（既定width）")
    ap.add_argument("--usage", action="store_true",
                    help="最小の使い方だけ表示して終わる")
    args = ap.parse_args()
    if args.usage:
        print("使い方: frame.py input.png -o output.png "
              "[--aspect nes] [--basis width|height]")
        print("入力と出力は - で標準入出力（PNG）になる。")
        return
    if not args.input or not args.out:
        ap.error("inputと-oが必要")

    if len(args.aspect) == 1 and args.aspect[0] in PRESETS:
        ax, ay = PRESETS[args.aspect[0]]
    elif len(args.aspect) == 2:
        ax, ay = (int(v) for v in args.aspect)
    else:
        ap.error("--aspect はプリセット名か数字2つ")

    img = Image.open(io.BytesIO(sys.stdin.buffer.read()) if args.input == "-" else args.input).convert("RGB")
    if args.basis == "width":
        tw, th = img.width, round(img.width * ay / ax)
    else:
        tw, th = round(img.height * ax / ay), img.height

    canvas = Image.new("RGB", (tw, th), (0, 0, 0))
    canvas.paste(img, ((tw - img.width) // 2, (th - img.height) // 2))
    if args.out == "-":
        canvas.save(sys.stdout.buffer, format="PNG")
        print(f"{img.width}x{img.height} -> {tw}x{th} "
              f"aspect={ax}:{ay} basis={args.basis}", file=sys.stderr)
    else:
        canvas.save(args.out)
        print(f"{img.width}x{img.height} -> {tw}x{th} "
              f"aspect={ax}:{ay} basis={args.basis}")


if __name__ == "__main__":
    main()
