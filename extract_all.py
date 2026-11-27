#!/usr/bin/env python3
"""res.pac の全 zlib ブロックを展開し、名前ブロックの名前でファイルを書き出す"""
import os, re, struct, zlib, mmap, sys, json

PAC = sys.argv[1] if len(sys.argv) > 1 else "res.pac"
OUT = sys.argv[2] if len(sys.argv) > 2 else "res_extracted"
PAGE = 0x10000
HDR = 0x30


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
                        if len(head) < 64:
                            head = (head + o)[:64]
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


def detect_kind(d):
    if d[:4] == b"RAWT": return "texture", ".rawt"
    if d[:4] == b"OggS": return "audio", ".ogg"
    if d[:4] == b"PK\x03\x04": return "zip", ".zip"
    if d[:8] == b"\x89PNG\r\n\x1a\n": return "png", ".png"
    if d[:3] == b"ID3" or (len(d) > 1 and d[0] == 0xFF and d[1] & 0xE0 == 0xE0): return "mp3", ".mp3"
    if d[:4] == b"DDS ": return "dds", ".dds"
    if d[:4] == b"\x1bLua": return "lua", ".lua"
    if d[:24] == b"\x10\x00\x00\x00system_parameter": return "master", ".bin"
    if d[:3] == b"res": return "text", ".txt"
    return "bin", ".bin"


def safe(s):
    s = s.replace("\\", "/")
    s = re.sub(r'[<>:"|?*\x00-\x1f]', "_", s)
    return s.strip("/")


def main():
    print(f"Scanning {PAC} ...")
    blocks = scan(PAC)
    print(f"{len(blocks)} zlib blocks found")
    os.makedirs(OUT, exist_ok=True)

    pending = None
    manifest = []
    with open(PAC, "rb") as f:
        for i, (off, comp, dec, head) in enumerate(blocks):
            f.seek(off)
            try:
                d = zlib.decompress(f.read(comp))
            except Exception as e:
                print(f"[{i:5d}] zlib error @{off:#x}: {e}")
                continue

            # 名前ブロック判定
            is_name = False
            if len(d) >= 12 and d[8:12] == b"res_" and dec < (1 << 20):
                L = struct.unpack_from("<I", d, 4)[0]
                if 0 < L < 1024 and 8 + L <= len(d):
                    try:
                        n = d[8:8 + L].decode("latin1")
                        if re.fullmatch(r"[A-Za-z0-9_./\-]+", n):
                            pending = n
                            is_name = True
                    except Exception:
                        pass

            kind, ext = detect_kind(d)

            if is_name:
                print(f"[{i:5d}] {off:#010x} NAME {pending}")
                manifest.append(dict(i=i, off=off, comp=comp, dec=dec, kind="name", name=pending))
                continue

            name = pending
            pending = None

            if name:
                base = safe(name)
                if not os.path.splitext(base)[1]:
                    base += ext
            else:
                base = f"{i:05d}_{off:08x}{ext}"

            path = os.path.join(OUT, base)
            os.makedirs(os.path.dirname(path) or OUT, exist_ok=True)
            k, p2 = 1, path
            root, e = os.path.splitext(path)
            while os.path.exists(p2):
                p2 = f"{root}_{k}{e}"
                k += 1
            with open(p2, "wb") as g:
                g.write(d)
            rel = os.path.relpath(p2, OUT)
            print(f"[{i:5d}] {off:#010x} {comp:>8d}->{len(d):>8d} [{kind:8s}] {rel}")
            manifest.append(dict(i=i, off=off, comp=comp, dec=dec, kind=kind, name=name, path=rel))

    with open(os.path.join(OUT, "_manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=1, ensure_ascii=False)
    print(f"\nDone. {len(manifest)} entries -> {OUT}/")


if __name__ == "__main__":
    main()
