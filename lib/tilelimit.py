#!/usr/bin/env python3
"""tilelimit.py - 複数パレット機種でタイル数を上限まで減らす。

手順は07_xxxxの測定で既定候補になった形を取る。
  1. 表示色（実色）の距離で似たタイルを統合する（rgb統合）
  2. 代表パターン・パレット・反転方向を選び直し、代表を多数決で
     作り直す往復を最大6巡する（flip/lloyd-orig、alt-orig）
反転はSNESとMDで使える。PCEのBGには反転がないため使わない。
代表はパレット間で共有されるインデックス列なので、色の選び直しは
パレット割り当て側で行い、代表自体はインデックスの多数決で決める。
"""
import numpy as np

FLIPS = [(False, False), (True, False), (False, True), (True, True)]


def _flip_pattern(tile, fx, fy):
    t = np.array(tile, dtype=np.int16).reshape(8, 8)
    if fx:
        t = t[:, ::-1]
    if fy:
        t = t[::-1, :]
    return tuple(t.ravel().tolist())


def _merge(indexed, assign, palettes, limit):
    """実色距離の貪欲統合。戻り値: 代表パターン列とセルごとの所属。"""
    pal = np.array(palettes, dtype=float)          # (本数, 色数, 3)
    arr = np.array(indexed, dtype=np.int16)        # (セル, 64)
    rgb = pal[np.array(assign)][np.arange(len(indexed))[:, None], arr]
    flat = rgb.reshape(len(indexed), -1)           # (セル, 192)
    weight = np.ones(len(indexed))
    members = [[i] for i in range(len(indexed))]
    alive = list(range(len(indexed)))
    sq = (flat * flat).sum(axis=1)
    dist = sq[:, None] + sq[None, :] - 2 * flat @ flat.T
    np.fill_diagonal(dist, np.inf)
    ncolors = pal.shape[1]
    while len(alive) > limit:
        sub = dist[np.ix_(alive, alive)] * np.minimum(
            weight[alive][:, None], weight[alive][None, :])
        i, j = np.unravel_index(np.argmin(sub), sub.shape)
        i, j = alive[i], alive[j]
        if i > j:
            i, j = j, i
        group = members[i] + members[j]
        votes = np.zeros((64, ncolors))
        for cell in group:
            for k, v in enumerate(indexed[cell]):
                votes[k, v] += 1
        arr[i] = votes.argmax(axis=1)
        # 代表の表示色は所属セルの平均パレットで近似する
        rgb[i] = pal[np.array([assign[c] for c in group])].mean(axis=0)[arr[i]]
        flat[i] = rgb[i].ravel()
        weight[i] += weight[j]
        members[i] = group
        alive.remove(j)
        d = flat[alive] - flat[i]
        dist[i, alive] = dist[alive, i] = (d * d).sum(axis=1)
        dist[i, i] = np.inf
    reps = [tuple(arr[i].tolist()) for i in alive]
    owner = [0] * len(indexed)
    for idx, i in enumerate(alive):
        for cell in members[i]:
            owner[cell] = idx
    return reps, owner


def _lloyd(indexed, assign, palettes, reps, allow_flip, rounds=6):
    """代表・パレット・反転の選び直しと代表の作り直しを往復させる。

    参照は統合前の表示色（orig）。戻り値:
    (reps, cell_rep, cell_palette, cell_flip)
    """
    pal = np.array(palettes, dtype=float)
    orig = pal[np.array(assign)][np.arange(len(indexed))[:, None],
                                  np.array(indexed)]
    orig_flat = orig.reshape(len(indexed), -1).astype(np.float32)
    flips = FLIPS if allow_flip else FLIPS[:1]
    cell_rep = cell_pal = cell_flip = None
    for _ in range(rounds):
        # 候補: 代表 x パレット x 反転 の表示色
        cand, meta = [], []
        for ri, rep in enumerate(reps):
            base = np.array(rep).reshape(8, 8)
            for fx, fy in flips:
                pat = base[:, ::-1] if fx else base
                pat = pat[::-1, :] if fy else pat
                pat = pat.ravel()
                for pi in range(len(palettes)):
                    cand.append(pal[pi][pat].ravel())
                    meta.append((ri, pi, (fx, fy)))
        cand = np.array(cand, dtype=np.float32)
        # セルごとにSSE最小の候補を選ぶ（Gram行列で一括計算）
        dist = ((orig_flat * orig_flat).sum(axis=1)[:, None]
                + (cand * cand).sum(axis=1)[None, :]
                - 2 * orig_flat @ cand.T)
        best = dist.argmin(axis=1)
        new_rep = [meta[b][0] for b in best]
        new_pal = [meta[b][1] for b in best]
        new_flip = [meta[b][2] for b in best]
        if (new_rep, new_pal, new_flip) == (cell_rep, cell_pal, cell_flip):
            break
        cell_rep, cell_pal, cell_flip = new_rep, new_pal, new_flip
        # 代表を作り直す。反転して使われているセルは向きを戻して投票する
        votes = np.zeros((len(reps), 64, pal.shape[1]))
        for cell in range(len(indexed)):
            fx, fy = cell_flip[cell]
            pat = _flip_pattern(indexed[cell], fx, fy)
            for k, v in enumerate(pat):
                votes[cell_rep[cell], k, v] += 1
        reps = [tuple(votes[i].argmax(axis=1).tolist())
                if votes[i].sum() else reps[i] for i in range(len(reps))]
    return reps, cell_rep, cell_pal, cell_flip


def reduce_tiles(indexed, assign, palettes, limit, allow_flip):
    """タイル数をlimit以下にする。

    indexed: セルごとのインデックス列（64個）
    assign: セルごとのパレット番号
    palettes: パレットごとの表示RGB列
    戻り値: (uniq, cells) 。cellsはセルごとの (タイル番号, パレット, 反転)。
    上限以下なら重複排除だけ行う。
    """
    uniq, seen, cells = [], {}, []
    for t, a in zip(indexed, assign):
        key = tuple(t)
        if key not in seen:
            seen[key] = len(uniq)
            uniq.append(key)
        cells.append((seen[key], a, (False, False)))
    if len(uniq) <= limit:
        return uniq, cells
    reps, _ = _merge(indexed, assign, palettes, limit)
    reps, cell_rep, cell_pal, cell_flip = _lloyd(
        indexed, assign, palettes, reps, allow_flip)
    # 使われなくなった代表を詰める
    used = sorted(set(cell_rep))
    remap = {old: new for new, old in enumerate(used)}
    uniq = [reps[i] for i in used]
    cells = [(remap[cell_rep[i]], cell_pal[i], cell_flip[i])
             for i in range(len(indexed))]
    return uniq, cells
