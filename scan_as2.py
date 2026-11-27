#!/usr/bin/env python3
"""全ブロックの先頭が AS2 バイトコードか判定する"""
import os, re, struct, zlib, csv

BLOCKS = "blocks.csv"
PAC = "res.pac"

# AS2 の頻出 opcode
AS2_STARTERS = {0x88, 0x96, 0x9b, 0x8e, 0x3e, 0x52, 0x1c, 0x1d, 0x4e, 0x4f, 0x99, 0x9d, 0x3a, 0x17}

with open(BLOCKS, newline="") as f:
    rows = list(csv.DictReader(f))

with open(PAC, "rb") as f:
    for i, r in enumerate(rows):
        off, comp, dec = int(r["offset"]), int(r["comp"]), int(r["decomp"])
        if dec < 16 or dec > 500_000:  # 小さすぎ/大きすぎは除外
            continue
        f.seek(off)
        try:
            d = zlib.decompress(f.read(comp))
        except Exception:
            continue
        b0 = d[0]
        if b0 not in AS2_STARTERS:
            continue
        # AS2 opcode の割合を測る
        sample = d[:min(4096, len(d))]
        as2_count = sum(1 for b in sample if b in AS2_STARTERS or b in {0x00, 0x01, 0x02, 0x03, 0x04, 0x05, 0x06, 0x07})
        ratio = as2_count / len(sample)
        if ratio > 0.3:
            # 先頭 32 バイトを表示
            print(f"[{i:5d}] 0x{off:08x} dec={dec:>7d}  b0=0x{b0:02x}  ratio={ratio:.2f}  head={d[:32].hex(' ')}")
