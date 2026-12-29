#!/usr/bin/env python3
"""nes4.py - NES/GB共通の4色1パレット処理。

NESマスターパレット、タイル化、実色距離でのタイル統合、CHR化を持つ。
統合は表示色の二乗距離で似たタイルを寄せ、代表は使用回数で重み付けした
多数決で作る。インデックス距離より実色距離が良いことは07_xxxxの測定で
確認済み（複数パレットでは+2.70から+8.00dB、単一パレットでも同等以上）。
"""
import numpy as np

# NESマスターパレット54色（RGB近似）とパレット番号
MASTER = [
    (0x00, (84, 84, 84)), (0x01, (0, 30, 116)), (0x02, (8, 16, 144)),
    (0x03, (48, 0, 136)), (0x04, (68, 0, 100)), (0x05, (92, 0, 48)),
    (0x06, (84, 4, 0)), (0x07, (60, 24, 0)), (0x08, (32, 42, 0)),
    (0x09, (8, 58, 0)), (0x0A, (0, 64, 0)), (0x0B, (0, 60, 0)),
    (0x0C, (0, 50, 60)), (0x0F, (0, 0, 0)),
    (0x10, (152, 150, 152)), (0x11, (8, 76, 196)), (0x12, (48, 50, 236)),
    (0x13, (92, 30, 228)), (0x14, (136, 20, 176)), (0x15, (160, 20, 100)),
    (0x16, (152, 34, 32)), (0x17, (120, 60, 0)), (0x18, (84, 90, 0)),
    (0x19, (40, 114, 0)), (0x1A, (8, 124, 0)), (0x1B, (0, 118, 40)),
    (0x1C, (0, 102, 120)), (0x1D, (0, 0, 0)),
    (0x20, (236, 238, 236)), (0x21, (76, 154, 236)), (0x22, (120, 124, 236)),
    (0x23, (176, 98, 236)), (0x24, (228, 84, 236)), (0x25, (236, 88, 180)),
    (0x26, (236, 106, 100)), (0x27, (212, 136, 32)), (0x28, (160, 170, 0)),
    (0x29, (116, 196, 0)), (0x2A, (76, 208, 32)), (0x2B, (56, 204, 108)),
    (0x2C, (56, 180, 204)), (0x2D, (60, 60, 60)),
    (0x30, (236, 238, 236)), (0x31, (168, 204, 236)), (0x32, (188, 188, 236)),
    (0x33, (212, 178, 236)), (0x34, (236, 174, 236)), (0x35, (236, 174, 212)),
    (0x36, (236, 180, 176)), (0x37, (228, 196, 144)), (0x38, (204, 210, 120)),
    (0x39, (180, 222, 120)), (0x3A, (168, 226, 144)), (0x3B, (152, 226, 180)),
    (0x3C, (160, 214, 228)), (0x3D, (160, 162, 160)),
]


def snap(colors):
    """RGB列をNESマスターパレットへ丸める。戻り値: (番号, RGB) の列。"""
    return [min(MASTER,
                key=lambda m, c=c: sum((a - b) ** 2 for a, b in zip(c, m[1])))
            for c in colors]


def tiles_of(indexed, w, h):
    """インデックス画像を重複排除したタイル列とネームテーブルにする。"""
    tiles, order, nametable = {}, [], []
    for ty in range(h // 8):
        for tx in range(w // 8):
            tile = tuple(tuple(indexed[ty * 8 + dy][tx * 8 + dx]
                               for dx in range(8)) for dy in range(8))
            if tile not in tiles:
                tiles[tile] = len(order)
                order.append(tile)
            nametable.append(tiles[tile])
    return order, nametable


def merge_tiles(indexed, w, h, limit, colors):
    """実色距離で似たタイルを統合し、limit種類以下にする。

    colors はインデックスに対応する表示RGB列。代表タイルは統合した
    タイル群の使用回数重み付き多数決で作る。
    """
    cells, counts = [], {}
    for ty in range(h // 8):
        for tx in range(w // 8):
            tile = tuple(indexed[ty * 8 + dy][tx * 8 + dx]
                         for dy in range(8) for dx in range(8))
            cells.append(tile)
            counts[tile] = counts.get(tile, 0) + 1
    tiles = list(counts)
    if len(tiles) <= limit:
        return indexed
    arr = np.array(tiles, dtype=np.int16)
    pal = np.array(colors, dtype=float)
    rgb = pal[arr]                       # (n, 64, 3)
    weight = np.array([counts[t] for t in tiles], dtype=float)
    members = [[t] for t in tiles]
    alive = list(range(len(tiles)))
    # 距離行列を一度だけ作り、統合のたびに該当行だけ更新する
    diff = rgb[:, None] - rgb[None, :]
    dist = (diff * diff).sum(axis=(2, 3))
    np.fill_diagonal(dist, np.inf)
    ncolors = len(colors)
    while len(alive) > limit:
        sub = dist[np.ix_(alive, alive)] * np.minimum(
            weight[alive][:, None], weight[alive][None, :])
        i, j = np.unravel_index(np.argmin(sub), sub.shape)
        i, j = alive[i], alive[j]
        if i > j:
            i, j = j, i
        group = members[i] + members[j]
        votes = np.zeros((64, ncolors))
        for t in group:
            for k, v in enumerate(t):
                votes[k, v] += counts[t]
        arr[i] = votes.argmax(axis=1)
        rgb[i] = pal[arr[i]]
        weight[i] += weight[j]
        members[i] = group
        alive.remove(j)
        d = rgb[alive] - rgb[i]
        dist[i, alive] = dist[alive, i] = (d * d).sum(axis=(1, 2))
        dist[i, i] = np.inf
    lookup = {}
    for idx, i in enumerate(alive):
        for t in members[i]:
            lookup[t] = idx
    reps = [tuple(arr[i]) for i in alive]
    out = [[0] * w for _ in range(h)]
    for n, tile in enumerate(cells):
        rep = reps[lookup[tile]]
        ty, tx = divmod(n, w // 8)
        for dy in range(8):
            for dx in range(8):
                out[ty * 8 + dy][tx * 8 + dx] = rep[dy * 8 + dx]
    return out


def chr_bytes(tiles, target="nes"):
    """タイル列（8行x8列のインデックス）をCHRバイト列にする。

    nes: plane0を8バイト、次にplane1を8バイト。
    gb: 行ごとにplane0とplane1を交互に置く。
    """
    data = bytearray()
    for tile in tiles:
        if target == "gb":
            for row in tile:
                for plane in (0, 1):
                    byte = 0
                    for i, v in enumerate(row):
                        byte |= ((v >> plane) & 1) << (7 - i)
                    data.append(byte)
        else:
            for plane in (0, 1):
                for row in tile:
                    byte = 0
                    for i, v in enumerate(row):
                        byte |= ((v >> plane) & 1) << (7 - i)
                    data.append(byte)
    return bytes(data)
