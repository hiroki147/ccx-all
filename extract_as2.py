#!/usr/bin/env python3
"""scan_as2.py と同じ判定で AS2 ブロックを抽出"""
import os, csv, zlib

BLOCKS = "blocks.csv"
PAC = "res.pac"
OUT = "as2_blocks"
os.makedirs(OUT, exist_ok=True)

AS2_STARTERS = {0x88, 0x96, 0x9b, 0x8e, 0x3e, 0x52, 0x1c, 0x1d, 0x4e, 0x4f, 0x99, 0x9d, 0x3a, 0x17}

with open(BLOCKS, newline="") as f:
    rows = list(csv.DictReader(f))

with open(PAC, "rb") as f:
    for i, r in enumerate(rows):
        off, comp, dec = int(r["offset"]), int(r["comp"]), int(r["decomp"])
        if dec < 50 or dec > 500_000:
            continue
        f.seek(off)
        try:
            d = zlib.decompress(f.read(comp))
        except Exception:
            continue
        if d[0] not in AS2_STARTERS:
            continue
        # AS2 ratio
        sample = d[:min(4096, len(d))]
        c = sum(1 for b in sample if b in AS2_STARTERS or b in {0x00, 0x01, 0x02, 0x03, 0x04, 0x05, 0x06, 0x07})
        if c / len(sample) < 0.35:
            continue
        path = os.path.join(OUT, f"{i:05d}_{off:08x}.scb")
        with open(path, "wb") as g:
            g.write(d)
        print(f"[{i:5d}] 0x{off:08x} {dec:>7d}B -> {path}")
