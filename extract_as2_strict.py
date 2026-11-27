#!/usr/bin/env python3
"""AS2 バイトコードだけを厳密に抽出する"""
import os, csv, zlib, struct

BLOCKS = "blocks.csv"
PAC = "res.pac"
OUT = "as2_only"
os.makedirs(OUT, exist_ok=True)

def looks_like_as2(d):
    """先頭 64 バイトが 96/9b/88 命令の連鎖かチェック"""
    if len(d) < 16:
        return False
    # 除外: 先頭 4 バイトが ASCII 印字可能 (RAWT, OggS, PK..)
    if all(32 <= b < 127 for b in d[:4]):
        return False
    # AS2 Push (0x96) の連鎖を数える
    p, hits, total = 0, 0, 0
    while p + 3 < len(d) and total < 20:
        b = d[p]
        if b == 0x96:  # ActionPush
            n = struct.unpack_from("<H", d, p+1)[0]
            if 1 <= n <= 200:
                p += 3 + n
                hits += 1
                total += 1
                continue
        elif b in (0x9b, 0x8e):  # DefineFunction(2)
            n = struct.unpack_from("<H", d, p+1)[0]
            if 1 <= n <= 200:
                p += 3 + n
                # 続く 2 バイト (引数数, レジスタ数) をスキップ
                p += 2
                hits += 1
                total += 1
                continue
        elif b in (0x88, 0x99, 0x9d, 0x3a, 0x17, 0x1c, 0x1d, 0x4e, 0x4f):
            p += 1
            total += 1
            continue
        break
    return hits >= 3 and total >= 5

with open(BLOCKS, newline="") as f:
    rows = list(csv.DictReader(f))

n = 0
with open(PAC, "rb") as f:
    for i, r in enumerate(rows):
        off, comp, dec = int(r["offset"]), int(r["comp"]), int(r["decomp"])
        if dec < 100 or dec > 200_000:
            continue
        f.seek(off)
        try:
            d = zlib.decompress(f.read(comp))
        except Exception:
            continue
        if not looks_like_as2(d):
            continue
        path = os.path.join(OUT, f"{i:05d}_{off:08x}.scb")
        with open(path, "wb") as g:
            g.write(d)
        n += 1
        print(f"[{i:5d}] 0x{off:08x} {dec:>7d}B head={d[:24].hex(' ')}")

print(f"\n抽出: {n} 件 -> {OUT}/")
