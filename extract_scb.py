#!/usr/bin/env python3
"""res.pac から res/script/**/*.scb を抽出する"""
import os, re, struct, zlib, sys, mmap

PAC = "res.pac"
OUT = "scripts"
os.makedirs(OUT, exist_ok=True)
PAGE, HDR = 0x10000, 0x30

def scan(path):
    size = os.path.getsize(path)
    blocks, pos = [], HDR
    with open(path, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as mm:
        while pos + 2 <= size:
            b0, b1 = mm[pos], mm[pos + 1]
            if b0 == 0x78 and ((b0 << 8) | b1) % 31 == 0:
                d, n, got, head, ok = zlib.decompressobj(), 0, 0, b"", False
                try:
                    while pos + got < size:
                        chunk = mm[pos + got:pos + got + (256 << 10)]
                        o = d.decompress(chunk)
                        if len(head) < 96:
                            head = (head + o)[:96]
                        n += len(o)
                        got += len(chunk)
                        if d.eof:
                            ok = True
                            break
                except zlib.error:
                    ok = False
                if ok:
                    comp = got - len(d.unused_data)
                    blocks.append((pos, comp, n, head))
                    pos = HDR + -(-(pos + comp - HDR) // PAGE) * PAGE
                    continue
            pos += PAGE
    return blocks

def looks_like_name_block(d):
    """先頭 32 バイト以内に u32 長 + ASCII パス があるか"""
    if len(d) > 8192:
        return None
    for base in (0, 4, 8, 12):
        try:
            L = struct.unpack_from("<I", d, base)[0]
            if 4 <= L <= 256 and base + 4 + L <= len(d):
                s = d[base+4:base+4+L]
                if re.fullmatch(rb"res/[A-Za-z0-9_./\-]+", s):
                    return s.decode()
        except Exception:
            pass
    return None

blocks = scan(PAC)
print(f"zlib ブロック: {len(blocks)}", file=sys.stderr)

pending = None
found = []
with open(PAC, "rb") as f:
    for i, (off, comp, dec, head) in enumerate(blocks):
        f.seek(off)
        d = zlib.decompress(f.read(comp))

        name = looks_like_name_block(d)
        if name:
            pending = name
            continue

        if pending:
            # 名前ブロックの直後 = データ本体
            safe = pending.replace("/", "__")
            out = os.path.join(OUT, safe)
            with open(out, "wb") as g:
                g.write(d)
            found.append((i, off, pending, len(d), d[:16].hex(" ")))
            print(f"[{i:5d}] 0x{off:08x} {pending} ({len(d)}B) head={d[:16].hex(' ')}")
            pending = None
        else:
            pending = None

print(f"\n抽出: {len(found)} ファイル", file=sys.stderr)
