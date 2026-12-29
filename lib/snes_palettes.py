#!/usr/bin/env python3
# /// script
# dependencies = ["pillow", "numpy"]
# ///
"""snes_palettes.py - SNESタイル単位パレット割り当て。

SNESのBGはタイルごとにパレットを選べる（2bpp: 4色x8本、4bpp: 16色x8本）。
各パレットの色0は透明で、画面全体はCGRAM[0]の背景色が見える。
つまり実質「背景色1 + (色数-1) x パレット本数」色を、タイル単位の制約付きで使える。

使い方:
  uv run lib/snes_palettes.py input.png -o out-snes-pal --palettes 8 --colors 16
  uv run lib/snes_palettes.py input.png -o out-snes-pal2 --palettes 8 --colors 4

手順:
  1. タイル平均色のk-meansでタイルをパレット本数ぶんの群に分ける（初期値）
  2. 群ごとにmediancutでパレットを作り、BGR555で表せる色へ丸める
  3. 各タイルを誤差最小のパレットへ割り当て直す。2-3を収束まで繰り返す
  4. パレット色をLloyd法（k-means）で寄せ、タイル割り当てと交互に詰める
     （mediancutだけだと群間で色が重複し、実験画像で約1dB損をしていた）。
     丸めで重複して画素を取れなくなった空席は、誤差総量最大の色へ
     置き直す（reseed、既定on。--no-reseed で無効化できる）
  5. 重複スロット（丸めで重なって空いた枠）へ、既存色の格子近傍
     （1チャネルだけ+-1段）の色を最遠点貪欲で補充する（diversity、
     既定on。--no-diversity で無効化できる）。割り当ては固定したまま
     補充するので、補充色は誤差拡散の混色材料としてだけ働く。
     粗い格子（RGB333）で均質なタイル群のパレットが痩せたときに効く
  6. 最近色へ落とす。--dither fs はタイルのパレット内で色を選びつつ
     誤差を画面全体へ拡散する（境界を越えてよい。表示色で誤差を取る）。
     --dither bayer8 は順序ディザ（輝度方向に同じオフセットを足す）

出力: preview.png / tiles.chr / tilemap.bin（16bit、パレットはbit10-12）
      / palette.bin（BGR555、パレット本数 x 色数）
単一パレット（従来方式）のPSNRも比較用に表示する。
"""
import argparse
import io
import sys
import math
import pathlib
from collections import Counter

from PIL import Image

import tilelimit


def bgr555_round(rgb):
    """BGR555で表せる色へ丸め、表示色として展開し直す。"""
    return tuple(((c >> 3) << 3) | (c >> 5) for c in rgb)


def bgr555_bytes(rgb):
    v = (rgb[2] >> 3) << 10 | (rgb[1] >> 3) << 5 | (rgb[0] >> 3)
    return v.to_bytes(2, "little")


def dist2(a, b):
    return (a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2


def mediancut_colors(pixels, n, rounder=bgr555_round):
    """画素列からmediancutでn色拾う。画素が足りなければ重複で埋める。

    rounder は表示色への丸め（既定BGR555）。MD/PCE等のRGB333では
    呼び出し側が別の丸めを渡す。"""
    if n <= 0:
        return []
    im = Image.new("RGB", (len(pixels), 1))
    im.putdata(pixels)
    q = im.quantize(colors=n, method=Image.MEDIANCUT, dither=Image.NONE)
    pal = q.getpalette()[:n * 3]
    return [rounder(tuple(pal[i:i + 3])) for i in range(0, n * 3, 3)]


def tile_groups_init(tiles, k):
    """タイル平均色のk-means（最遠点サンプリング初期値、決定的）。"""
    avgs = [tuple(sum(p[c] for p in t) / len(t) for c in range(3))
            for t in tiles]
    centers = [avgs[0]]
    while len(centers) < k:
        centers.append(max(avgs, key=lambda a: min(dist2(a, c)
                                                   for c in centers)))
    assign = [-1] * len(tiles)
    for _ in range(50):
        new = [min(range(k), key=lambda i, a=a: dist2(a, centers[i]))
               for a in avgs]
        if new == assign:
            break
        assign = new
        for i in range(k):
            members = [avgs[j] for j in range(len(avgs)) if assign[j] == i]
            if members:
                centers[i] = tuple(sum(m[c] for m in members) / len(members)
                                   for c in range(3))
    return assign


def build_palettes(tiles, assign, k, colors, backdrop, prev=None,
                   rounder=bgr555_round):
    palettes = []
    for i in range(k):
        pixels = [p for t, a in zip(tiles, assign) if a == i for p in t]
        if pixels:
            palettes.append([backdrop] + mediancut_colors(pixels, colors - 1, rounder))
        elif prev is not None:
            palettes.append(prev[i])
        else:
            palettes.append([backdrop] * colors)
    return palettes


def refine_palettes(tiles, assign, palettes, rounder=bgr555_round,
                    reseed=True):
    """Lloyd法でパレット色を担当画素の重心へ寄せる（色0=背景色は固定）。"""
    refined = []
    for i, pal in enumerate(palettes):
        counts = Counter(p for t, a in zip(tiles, assign) if a == i for p in t)
        centers = list(pal)

        def farthest_color(current):
            """誤差総量（画素数x距離）最大の色。丸め先が既存色と重なる
            候補は空席を埋められないので除外して次点まで探す
            （exp-sceneで重複21枠が残った）。"""
            far = max(
                (kv for kv in counts.items()
                 if rounder(kv[0]) not in current),
                key=lambda kv: kv[1] * min(dist2(kv[0], c) for c in current),
                default=None)
            return rounder(far[0]) if far is not None else None

        for _ in range(20):
            sums = [[0, 0, 0, 0] for _ in centers]
            for color, n in counts.items():
                j = min(range(len(centers)),
                        key=lambda j, c=color: dist2(c, centers[j]))
                s = sums[j]
                s[0] += color[0] * n
                s[1] += color[1] * n
                s[2] += color[2] * n
                s[3] += n
            new = [centers[0]] + [
                rounder(tuple(s[c] // s[3] for c in range(3)))
                if s[3] else centers[j]
                for j, s in enumerate(sums) if j > 0]
            if reseed:
                # 丸めで重複した中心は画素を取れず空席になる（RGB333のような
                # 粗い格子で顕著）。空席は誤差の総量（画素数x距離）が最大の
                # 色へ置き直す。色0（背景色）は固定なので対象外。
                for j in range(1, len(new)):
                    if sums[j][3] or not counts:
                        continue
                    cand = farthest_color(new)
                    if cand is not None:
                        new[j] = cand
            if new == centers:
                break
            centers = new
        # 注: 両方とも画素を持っていた中心同士が重心の丸めで重なると
        # 空席判定（sums=0）にかからず重複が残る（exp-sceneで3枠）。
        # 最後に重複スロットを埋める後段処理も試したが、未精錬の色が
        # 割り当てを悪い局所解へ引いて 実験画像で -0.48dB になったため
        # 入れていない（exp-reseed-fill2.log）。
        refined.append(centers)
    return refined


BGR555_LEVELS = [(v << 3) | (v >> 2) for v in range(32)]


def fill_duplicate_slots(palettes, levels):
    """重複スロットへ既存色の格子近傍色を補充する（多様性下限）。

    reseed は担当画素の色しか候補にできないため、均質なタイル群では
    丸め先が全て既存色と重なって候補が尽き、重複スロットが残る
    （PCE exp-scene k=16 で129/256枠）。残った枠へ既存色の軸方向
    近傍（1チャネルだけ+-1段）を最遠点貪欲で入れると、誤差拡散の
    混色材料が増えて階調の段差が消える。対角近傍や全体分布の色より
    軸方向が良かった（exp_diversity2.py）。割り当ては変えない。
    色が levels 格子上にないパレットは対象外（そのまま返す）。"""
    idx = {v: i for i, v in enumerate(levels)}
    out = []
    for pal in palettes:
        pal = list(pal)
        if any(c not in idx for color in pal for c in color):
            out.append(pal)
            continue
        seen = {pal[0]}
        dup_idx = []
        for j in range(1, len(pal)):
            if pal[j] in seen:
                dup_idx.append(j)
            else:
                seen.add(pal[j])
        if dup_idx:
            cands = set()
            for color in seen:
                ci = [idx[v] for v in color]
                for ch in range(3):
                    for step in (-1, 1):
                        ni = list(ci)
                        ni[ch] += step
                        if 0 <= ni[ch] < len(levels):
                            cands.add(tuple(levels[i] for i in ni))
            cands = [c for c in cands if c not in seen]
            for j in dup_idx:
                if not cands:
                    break
                best = max(cands, key=lambda c: min(dist2(c, s)
                                                    for s in seen))
                pal[j] = best
                seen.add(best)
                cands.remove(best)
        out.append(pal)
    return out


def assign_tiles(tiles, palettes):
    """各タイルを誤差最小のパレットへ。色ごとの結果はキャッシュする。"""
    cache = {}

    def per_palette(color):
        hit = cache.get(color)
        if hit is None:
            hit = []
            for pal in palettes:
                best_i, best_d = 0, None
                for i, c in enumerate(pal):
                    d = dist2(color, c)
                    if best_d is None or d < best_d:
                        best_i, best_d = i, d
                hit.append((best_d, best_i))
            cache[color] = hit
        return hit

    assign, total = [], 0
    for t in tiles:
        errs = [0] * len(palettes)
        for p in t:
            for i, (d, _) in enumerate(per_palette(p)):
                errs[i] += d
        best = min(range(len(palettes)), key=lambda i: errs[i])
        assign.append(best)
        total += errs[best]
    return assign, total


BAYER8 = [
    [0, 32, 8, 40, 2, 34, 10, 42],
    [48, 16, 56, 24, 50, 18, 58, 26],
    [12, 44, 4, 36, 14, 46, 6, 38],
    [60, 28, 52, 20, 62, 30, 54, 22],
    [3, 35, 11, 43, 1, 33, 9, 41],
    [51, 19, 59, 27, 49, 17, 57, 25],
    [15, 47, 7, 39, 13, 45, 5, 37],
    [63, 31, 55, 23, 61, 29, 53, 21],
]


def index_pixels(px, palettes, assign, colors, dither, strength):
    """画素をタイルのパレット内の色へ落とす。戻り値: (indexed_tiles, mse)

    パレット割り当て自体はディザなし誤差で決めたものをそのまま使う。
    fs は蛇行走査で誤差を拡散する。タイル境界を越えた拡散も許す
    （隣タイルのパレットが違っても、表示色との差で誤差を取る限り正しい）。
    """
    h, w = len(px), len(px[0])
    tw = w // 8
    idx = [[0] * w for _ in range(h)]
    total = 0

    def nearest(pal, r, g, b):
        best_i, best_d = 0, None
        for i, c in enumerate(pal):
            d = (r - c[0]) ** 2 + (g - c[1]) ** 2 + (b - c[2]) ** 2
            if best_d is None or d < best_d:
                best_i, best_d = i, d
        return best_i

    if dither == "fs":
        buf = [[[float(c) for c in px[y][x]] for x in range(w)]
                for y in range(h)]
        for y in range(h):
            xs = range(w) if y % 2 == 0 else range(w - 1, -1, -1)
            step = 1 if y % 2 == 0 else -1
            for x in xs:
                pal = palettes[assign[(y // 8) * tw + x // 8]]
                adj = [min(255.0, max(0.0, v)) for v in buf[y][x]]
                i = nearest(pal, *adj)
                idx[y][x] = i
                err = [adj[c] - pal[i][c] for c in range(3)]
                total += dist2(px[y][x], pal[i])
                for dx, dy, f in ((step, 0, 7 / 16), (-step, 1, 3 / 16),
                                  (0, 1, 5 / 16), (step, 1, 1 / 16)):
                    nx, ny = x + dx, y + dy
                    if 0 <= nx < w and ny < h:
                        for c in range(3):
                            buf[ny][nx][c] += err[c] * f
    else:
        for y in range(h):
            for x in range(w):
                pal = palettes[assign[(y // 8) * tw + x // 8]]
                p = px[y][x]
                if dither == "bayer8":
                    off = (BAYER8[y % 8][x % 8] / 64 - 0.5) * strength
                    i = nearest(pal, p[0] + off, p[1] + off, p[2] + off)
                else:
                    i = nearest(pal, *p)
                idx[y][x] = i
                total += dist2(p, pal[i])

    indexed = [[idx[ty * 8 + y][tx * 8 + x] for y in range(8) for x in range(8)]
               for ty in range(h // 8) for tx in range(tw)]
    return indexed, total / (w * h * 3)


def convert(img, k, colors, iters, dither="none", strength=24.0,
            rounder=bgr555_round, reseed=True, diversity=True,
            levels=None):
    """戻り値: (palettes, tile_assign, indexed_tiles, mse)

    levels は diversity 補充に使う表示色の格子（既定BGR555）。
    RGB333等の rounder を渡す場合は対応する levels も渡すこと。
    渡さなければパレット色が格子外となり補充は無効になる。"""
    w, h = img.size
    px = [[img.getpixel((x, y)) for x in range(w)] for y in range(h)]
    tiles = [[px[ty * 8 + y][tx * 8 + x] for y in range(8) for x in range(8)]
             for ty in range(h // 8) for tx in range(w // 8)]
    # 背景色: 全画素のmediancut 1色（=平均に近い色）。色0として全パレット共通。
    backdrop = mediancut_colors([p for row in px for p in row], 1,
                                rounder)[0]

    assign = tile_groups_init(tiles, k) if k > 1 else [0] * len(tiles)
    palettes = None
    for _ in range(iters):
        palettes = build_palettes(tiles, assign, k, colors, backdrop,
                                  palettes, rounder)
        new_assign, _ = assign_tiles(tiles, palettes)
        if new_assign == assign:
            break
        assign = new_assign
    # 最終割り当てに合わせてパレットを作り直し、Lloyd法と割り当てを交互に詰める
    palettes = build_palettes(tiles, assign, k, colors, backdrop,
                                  palettes, rounder)
    assign, total = assign_tiles(tiles, palettes)
    for _ in range(3):
        palettes = refine_palettes(tiles, assign, palettes, rounder, reseed)
        new_assign, total = assign_tiles(tiles, palettes)
        if new_assign == assign:
            break
        assign = new_assign
    if diversity:
        # 割り当て固定で重複スロットだけ補充する。再割り当てまで回すと
        # 未精錬の補充色が割り当てを悪い局所解へ引くことがある
        # （exp_diversity.py の global-reassign 等）。
        palettes = fill_duplicate_slots(
            palettes, levels if levels is not None else BGR555_LEVELS)

    indexed, mse = index_pixels(px, palettes, assign, colors,
                                dither, strength)
    return palettes, assign, indexed, mse


def psnr(mse):
    return float("inf") if mse == 0 else 10 * math.log10(255 ** 2 / mse)


def chr_bytes(indexed_tiles, colors):
    bpp = 2 if colors <= 4 else 4

    def plane(t, y, bit):
        return sum((((t[y * 8 + x] >> bit) & 1) << (7 - x)) for x in range(8))

    out = b""
    for t in indexed_tiles:
        # SNES: plane0/1の組8行、4bppでは続けてplane2/3の組8行
        for base in range(0, bpp, 2):
            out += bytes(b for y in range(8)
                         for b in (plane(t, y, base), plane(t, y, base + 1)))
    return out


def decode_check(chr_data, tilemap, palettes, colors, tw, th):
    """CHR+tilemap+paletteから復号し、プレビュー画素列を返す（自己検証用）。"""
    bpp = 2 if colors <= 4 else 4
    tile_bytes = 8 * bpp
    pixels = []
    for ty in range(th):
        for y in range(8):
            for tx in range(tw):
                entry = tilemap[ty * tw + tx]
                tile_no, pal_no = entry & 0x3FF, (entry >> 10) & 7
                fx, fy = entry >> 14 & 1, entry >> 15 & 1
                base = tile_no * tile_bytes
                sy = 7 - y if fy else y
                for x in range(8):
                    sx = 7 - x if fx else x
                    idx = 0
                    for bit in range(bpp):
                        pair = bit // 2
                        byte = chr_data[base + pair * 16 + sy * 2 + (bit % 2)]
                        idx |= ((byte >> (7 - sx)) & 1) << bit
                    pixels.append(palettes[pal_no][idx])
    return pixels


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("input", nargs="?")
    ap.add_argument("-o", "--out", default="out-snes-pal")
    ap.add_argument("--size", default="256x224")
    ap.add_argument("--palettes", type=int, default=8)
    ap.add_argument("--colors", type=int, default=16,
                    help="1パレットの色数（4=2bpp、16=4bpp。色0は背景色）")
    ap.add_argument("--iters", type=int, default=8)
    ap.add_argument("--dither", choices=("none", "fs", "bayer8"),
                    default="none")
    ap.add_argument("--dither-strength", type=float, default=None,
                    help="bayer8のオフセット幅（輝度方向。"
                         "既定は4bppで16、2bppで40）")
    ap.add_argument("--no-reseed", action="store_true",
                    help="空席の置き直しをしない（旧挙動の再現用）")
    ap.add_argument("--no-diversity", action="store_true",
                    help="重複スロットへの格子近傍色の補充をしない"
                         "（旧挙動の再現用）")
    ap.add_argument("--tiles", type=int, default=1024,
                    help="タイル数上限（既定1024。超える分は実色距離で統合）")
    ap.add_argument("--usage", action="store_true",
                    help="最小の使い方だけ表示して終わる")
    args = ap.parse_args()
    if args.usage:
        print("使い方: snes_palettes.py input.png -o out "
              "[--size 256x224] [--colors 16] [--dither fs] [--tiles 1024]")
        return
    if not args.input:
        ap.error("入力画像が必要")

    if args.dither_strength is None:
        args.dither_strength = 16.0 if args.colors > 4 else 40.0
    w, h = (int(v) for v in args.size.split("x"))
    img = Image.open(io.BytesIO(sys.stdin.buffer.read()) if args.input == "-" else args.input).convert("RGB").resize((w, h), Image.LANCZOS)

    palettes, assign, indexed, mse = convert(
        img, args.palettes, args.colors, args.iters,
        args.dither, args.dither_strength, reseed=not args.no_reseed,
        diversity=not args.no_diversity)
    _, _, _, base_mse = convert(img, 1, args.colors, 1,
                                args.dither, args.dither_strength,
                                reseed=not args.no_reseed,
                                diversity=not args.no_diversity)
    print(f"palettes={args.palettes} colors={args.colors} "
          f"dither={args.dither} "
          f"PSNR={psnr(mse):.2f}dB (単一パレット {psnr(base_mse):.2f}dB)")
    print("palette usage:", dict(sorted(Counter(assign).items())))

    # 上限を超える分は実色距離で統合し、反転とパレットを選び直す
    uniq, cells = tilelimit.reduce_tiles(indexed, assign, palettes,
                                         args.tiles, allow_flip=True)
    tilemap = [no | (pal << 10) | (fx << 14) | (fy << 15)
               for no, pal, (fx, fy) in cells]
    print(f"unique tiles={len(uniq)} / {len(indexed)} (上限{args.tiles})")

    out = pathlib.Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    chr_data = chr_bytes(uniq, args.colors)
    (out / "tiles.chr").write_bytes(chr_data)
    (out / "tilemap.bin").write_bytes(
        b"".join(e.to_bytes(2, "little") for e in tilemap))
    (out / "palette.bin").write_bytes(
        b"".join(bgr555_bytes(c) for pal in palettes for c in pal))

    preview = Image.new("RGB", (w, h))
    pixels = decode_check(chr_data, tilemap, palettes, args.colors,
                          w // 8, h // 8)
    preview.putdata(pixels)
    preview.resize((w * 2, h * 2), Image.NEAREST).save(out / "preview.png")
    print(f"chr={len(chr_data)}B tilemap={len(tilemap) * 2}B "
          f"palette={args.palettes * args.colors * 2}B -> {out}")
    print("decode check: previewはCHR/tilemap/paletteからの復号結果")


if __name__ == "__main__":
    main()
