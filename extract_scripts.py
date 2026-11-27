#!/usr/bin/env python3
"""res.pac から res/script/*.scb などを全部抜き出す"""
import os, re, struct, zlib, sys

PAC = "res.pac"
OUT = "scripts_raw"
os.makedirs(OUT, exist_ok=True)

PAGE = 0x10000
HDR = 0x30

def scan(path):
    size = os.path.getsize(path)
    blocks, pos = [], HDR
    import mmap
    with open(path, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as mm:
        while pos + 2 <= size:
            b0, b1 = mm[pos], mm[pos + 1]
            if b0 == 0x78 and ((b0 << 8) | b1) % 31 == 0:
                d, n, got, head, ok = zlib.decompressobj(), 0, 0, b"", False
                try:
                    while pos + got < size:
                        chunk = mm[pos + got:pos + got + (256 << 10)]
                        o = d.decompress(chunk)
                        if len(head) < 128:
                            head = (head + o)[:128]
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

blocks = scan(PAC)
print(f"zlib ブロック数: {len(blocks)}")

pending_name = None
with open(PAC, "rb") as f:
    for i, (off, comp, dec, head) in enumerate(blocks):
        f.seek(off)
        d = zlib.decompress(f.read(comp))

        # 名前ブロック判定: 先頭 8 バイト以降に ASCII 文字列
        is_name = False
        if len(d) < 4096:
            # 0x04 に u32 長、0x08 から名前、の可能性
            for base in (0, 4, 8):
                try:
                    L = struct.unpack_from("<I", d, base)[0]
                    if 1 <= L <= 1024 and base + 4 + L <= len(d):
                        s = d[base+4:base+4+L]
                        if re.fullmatch(rb"[A-Za-z0-9_./\-]+", s):
                            name = s.decode("latin1")
                            if name.endswith(".scb") or "script" in name.lower() or name.startswith("res/"):
                                pending_name = name
                                is_name = True
                                break
                except Exception:
                    pass

        if is_name:
            print(f"[{i:5d}] 0x{off:08x} NAME {pending_name}")
            continue

        if pending_name:
            name = pending_name
            pending_name = None
            safe = name.replace("/", "__")
            out = os.path.join(OUT, safe)
            with open(out, "wb") as g:
                g.write(d)
            print(f"[{i:5d}] 0x{off:08x} -> {safe} ({len(d)}B) head={d[:16].hex(' ')}")
