#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ccx2mc.py - Cube Creator X のワールド(adv_wld_*.sav) → Minecraft Java 版ワールド(.mca) 変換

  python3 ccx2mc.py ids     adv_wld_00_01.sav                  # 使われているブロックIDと変換先の一覧を表示
  python3 ccx2mc.py map     adv_wld_00_01.sav -o blockmap.json # 変換表のひな形を書き出す（編集用）
  python3 ccx2mc.py convert adv_wld_00_01.sav -o out_region [--map blockmap.json] [--y-offset 0]
                            [--chunk-offset CX CZ] [--no-clouds]

必要なもの: Python3 + numpy + ccx_world.py（同じフォルダ）。追加ライブラリ不要・無料。
出力: out_region/r.X.Z.mca（Java 版 1.20.1 以降の形式）

■ Minecraft での使い方（いちばん安全な方法）
  1. Minecraft Java 版で新しいワールドを作る（ワールドタイプ「スーパーフラット」→ プリセット「空っぽの世界」推奨）
  2. 一度入ってから閉じる
  3. そのワールドの region フォルダ（saves/ワールド名/region）に、out_region の *.mca を上書きコピー
  4. ワールドを開く。(0,0)付近が元の座標 (0,0) です。元のワールドは X,Z とも 0..895、高さ 0..191
  ※ 初回は光の計算で少し重いです。

■ 変換されるもの / されないもの
  ○ ブロック（種類のみ）。ブロックの向きや状態（光・水位など）は捨てます
  × エンティティ・チェスト中身・看板文字・プレイヤー・ゲーム内アイテム等（セーブの末尾データ）は未対応
  ブロックの対応は「ほぼ推測」です。ids / map で一覧を出して blockmap.json を直してください
"""
import json
import math
import os
import struct
import sys
import zlib

import numpy as np

import ccx_world as cw

DATA_VERSION = 3465  # Minecraft 1.20.1

# 確度が高いものだけ既定で割り当て。残りは目印用の色付きブロックにして map で直す想定
DEFAULT_MAP = {
    0: "minecraft:air",
    1: "minecraft:dirt",
    3: "minecraft:grass_block",
    23: "minecraft:stone",
    78: "minecraft:bedrock",
    80: "minecraft:white_wool",   # 雲
}

_COLORS = ["white", "orange", "magenta", "light_blue", "yellow", "lime", "pink", "gray",
           "light_gray", "cyan", "purple", "blue", "brown", "green", "red", "black"]
FALLBACK = ([f"minecraft:{c}_concrete" for c in _COLORS] +
            [f"minecraft:{c}_wool" for c in _COLORS] +
            [f"minecraft:{c}_terracotta" for c in _COLORS])

# 名前表(tables/)が読めた時だけ使う簡易対応（日本語名の部分一致）
KEYWORDS = [
    ("岩盤", "minecraft:bedrock"), ("草", "minecraft:grass_block"), ("土", "minecraft:dirt"),
    ("砂", "minecraft:sand"), ("石炭", "minecraft:coal_ore"), ("鉄", "minecraft:iron_ore"),
    ("金", "minecraft:gold_ore"), ("ダイヤ", "minecraft:diamond_ore"), ("水", "minecraft:water"),
    ("溶岩", "minecraft:lava"), ("雪", "minecraft:snow_block"), ("氷", "minecraft:ice"),
    ("ガラス", "minecraft:glass"), ("レンガ", "minecraft:bricks"), ("丸太", "minecraft:oak_log"),
    ("板", "minecraft:oak_planks"), ("木", "minecraft:oak_planks"), ("葉", "minecraft:oak_leaves"),
    ("砂利", "minecraft:gravel"), ("粘土", "minecraft:clay"), ("石", "minecraft:stone"),
]


def block_for(cid, user_map, names):
    if str(cid) in user_map:
        return user_map[str(cid)]
    if cid in DEFAULT_MAP:
        return DEFAULT_MAP[cid]
    nm = names.name(cid) if names else None
    if nm:
        for kw, mc in KEYWORDS:
            if kw in nm:
                return mc
    return FALLBACK[cid % len(FALLBACK)]


# ----------------------------------------------------------------------------
# 最小限の NBT 書き込み
# ----------------------------------------------------------------------------
def _s(v):
    b = v.encode("utf-8")
    return struct.pack(">H", len(b)) + b


class T:
    """型付き値: ('byte'|'int'|'long'|'str'|'list'|'comp'|'longs', value[, elem_tag])"""


def nbt_payload(kind, v):
    if kind == "byte": return struct.pack(">b", v)
    if kind == "int": return struct.pack(">i", v)
    if kind == "long": return struct.pack(">q", v)
    if kind == "str": return _s(v)
    if kind == "longs": return struct.pack(">i", len(v)) + v.astype(">i8").tobytes()
    if kind == "comp": return b"".join(nbt_named(k, *tv) for k, tv in v.items()) + b"\x00"
    if kind == "list":
        etag, items = v
        return bytes([TAGS[etag]]) + struct.pack(">i", len(items)) + b"".join(nbt_payload(etag, i) for i in items)
    raise ValueError(kind)


TAGS = {"byte": 1, "int": 3, "long": 4, "str": 8, "list": 9, "comp": 10, "longs": 12}


def nbt_named(name, kind, v):
    return bytes([TAGS[kind]]) + _s(name) + nbt_payload(kind, v)


# ----------------------------------------------------------------------------
# チャンク → NBT
# ----------------------------------------------------------------------------
def pack_indices(idx, nbits):
    """4096 個のパレット番号を Java 1.16+ 形式(長整数をまたがない)で詰める"""
    per = 64 // nbits
    n = -(-len(idx) // per)
    a = np.zeros(n * per, dtype=np.uint64)
    a[:len(idx)] = idx
    a = a.reshape(n, per)
    shifts = (np.arange(per, dtype=np.uint64) * np.uint64(nbits))
    packed = np.bitwise_or.reduce(a << shifts, axis=1)
    return packed.view(np.int64)


def block_state(name):
    d = {"Name": ("str", name)}
    if name.endswith("_leaves"):
        d["Properties"] = ("comp", {"persistent": ("str", "true")})
    return d


def chunk_nbt(cx, cz, ids192, lut_idx, palette_names, y_offset):
    """ids192: [192,16,16] の CCX cube_id。lut_idx: cube_id → グローバルパレット番号"""
    gidx = lut_idx[ids192]  # [192,16,16] uint16
    sections = []
    base = y_offset // 16
    for s in range(12):
        sub = gidx[s * 16:(s + 1) * 16].reshape(-1)
        uniq, inv = np.unique(sub, return_inverse=True)
        if len(uniq) == 1 and palette_names[int(uniq[0])] == "minecraft:air":
            continue
        pal = [("comp", block_state(palette_names[int(u)])) for u in uniq]
        bs = {"palette": ("list", ("comp", [p[1] for p in pal]))}
        if len(uniq) > 1:
            nbits = max(4, (len(uniq) - 1).bit_length())
            bs["data"] = ("longs", pack_indices(inv.astype(np.uint64), nbits))
        sections.append({
            "Y": ("byte", base + s),
            "block_states": ("comp", bs),
            "biomes": ("comp", {"palette": ("list", ("str", ["minecraft:plains"]))}),
        })
    root = {
        "DataVersion": ("int", DATA_VERSION),
        "xPos": ("int", cx), "zPos": ("int", cz), "yPos": ("int", -4),
        "Status": ("str", "minecraft:full"),
        "LastUpdate": ("long", 0), "InhabitedTime": ("long", 0), "isLightOn": ("byte", 0),
        "sections": ("list", ("comp", [{k: v for k, v in s.items()} for s in sections])),
        "block_entities": ("list", ("comp", [])),
    }
    return nbt_named("", "comp", root)


# ----------------------------------------------------------------------------
# リージョンファイル(.mca)
# ----------------------------------------------------------------------------
class Region:
    def __init__(self):
        self.chunks = {}  # (lx, lz) -> 圧縮済みバイト列

    def add(self, lx, lz, nbt_bytes):
        self.chunks[(lx, lz)] = zlib.compress(nbt_bytes, 6)

    def write(self, path):
        offsets = bytearray(4096)
        times = bytearray(4096)
        body = bytearray()
        sector = 2
        for (lx, lz), comp in sorted(self.chunks.items()):
            data = struct.pack(">IB", len(comp) + 1, 2) + comp
            nsec = -(-len(data) // 4096)
            data += b"\x00" * (nsec * 4096 - len(data))
            i = 4 * (lx + lz * 32)
            offsets[i:i + 4] = struct.pack(">I", (sector << 8) | nsec)
            times[i:i + 4] = struct.pack(">I", 0)
            body += data
            sector += nsec
        with open(path, "wb") as f:
            f.write(offsets + times + body)


def load_map(path):
    if not path:
        return {}
    with open(path, encoding="utf-8") as f:
        raw = json.load(f)
    # {"23":"minecraft:stone"} か [{"id":23,"mc":"minecraft:stone",...}] のどちらでも可
    if isinstance(raw, dict):
        return {str(k): v for k, v in raw.items()}
    return {str(e["id"]): e["mc"] for e in raw}


def convert(sav, outdir, map_path=None, y_offset=0, chunk_offset=(0, 0), no_clouds=False, log=print):
    if y_offset % 16:
        raise ValueError("--y-offset は 16 の倍数にしてください（例: 0, -64, 16）")
    if y_offset < -64 or y_offset + cw.WORLD_Y > 320:
        raise ValueError("Minecraft の高さ範囲(-64..319)に収まりません")
    w = cw.World.load(sav)
    names = cw.NameDB()
    user_map = load_map(map_path)
    if no_clouds:
        user_map.setdefault(str(cw.CLOUD_ID), "minecraft:air")
    # グローバルパレット
    block_names = [block_for(i, user_map, names if names.ok else None) for i in range(cw.N_IDS)]
    palette_names = sorted(set(block_names))
    pidx = {n: i for i, n in enumerate(palette_names)}
    lut = np.array([pidx[n] for n in block_names], dtype=np.uint16)
    ox, oz = chunk_offset
    os.makedirs(outdir, exist_ok=True)
    regions = {}
    for k in range(cw.NCHUNKS):
        cz, cx = divmod(k, cw.GRID)
        ids = w.chunk_ids(k)
        mx, mz = cx + ox, cz + oz
        nb = chunk_nbt(mx, mz, ids, lut, palette_names, y_offset)
        regions.setdefault((mx >> 5, mz >> 5), Region()).add(mx & 31, mz & 31, nb)
        if k % 400 == 0:
            log(f"  {k}/{cw.NCHUNKS} チャンク")
    for (rx, rz), reg in regions.items():
        p = os.path.join(outdir, f"r.{rx}.{rz}.mca")
        reg.write(p)
        log(f"書き出し: {p} ({os.path.getsize(p):,d}B, {len(reg.chunks)} チャンク)")
    return regions


def cmd_ids(sav, out=None, as_map=False):
    w = cw.World.load(sav)
    names = cw.NameDB()
    cnt = w.count_ids()
    rows = []
    for cid in np.argsort(-cnt):
        if cnt[cid] == 0:
            break
        cid = int(cid)
        rows.append({"id": cid, "count": int(cnt[cid]), "name": names.name(cid) or "",
                     "mc": block_for(cid, {}, names if names.ok else None)})
    if as_map:
        with open(out or "blockmap.json", "w", encoding="utf-8") as f:
            json.dump(rows, f, ensure_ascii=False, indent=1)
        print(f"{len(rows)} 種類のIDを書き出しました: {out or 'blockmap.json'}（mc の欄を直して --map で指定）")
    else:
        print(f"{len(rows)} 種類のID（確定割り当て: {sorted(DEFAULT_MAP)} 、他は色付きブロックで仮置き）")
        for r in rows:
            mark = "" if r["id"] in DEFAULT_MAP else "  (仮)"
            print(f"  id {r['id']:3d}: {r['count']:>12,d}  {r['name'] or '-':<10} -> {r['mc']}{mark}")


def main(argv):
    if len(argv) < 3:
        print(__doc__)
        return
    cmd, sav, a = argv[1], argv[2], argv[3:]

    def opt(name, n=1, default=None):
        if name in a:
            i = a.index(name)
            v = a[i + 1:i + 1 + n]
            if len(v) < n:
                raise ValueError(f"{name} の値が足りません")
            return v if n > 1 else v[0]
        return default
    try:
        if cmd == "ids":
            cmd_ids(sav)
        elif cmd == "map":
            cmd_ids(sav, opt("-o"), as_map=True)
        elif cmd == "convert":
            co = opt("--chunk-offset", 2, ["0", "0"])
            convert(sav, opt("-o", default="out_region"), opt("--map"), int(opt("--y-offset", default="0")),
                    (int(co[0]), int(co[1])), "--no-clouds" in a)
            print("完了。out_region の *.mca をワールドの region フォルダにコピーしてください（使い方は --help 相当の先頭説明を参照）")
        else:
            print(__doc__)
    except MemoryError:
        print("エラー: メモリ不足です。他のアプリを閉じてください")
    except (ValueError, OSError, RuntimeError, IndexError) as e:
        print(f"エラー: {e}")


if __name__ == "__main__":
    main(sys.argv)
