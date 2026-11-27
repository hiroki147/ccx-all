#!/usr/bin/env python3
"""res_extracted/ の .bin を先頭バイトから分類する"""
import os, sys, struct, collections, re

SRC = sys.argv[1] if len(sys.argv) > 1 else "res_extracted"

def ascii_name(d, off, maxlen=64):
    try:
        n = struct.unpack_from("<I", d, off)[0]
        if 3 <= n <= maxlen:
            s = d[off+4:off+4+n]
            if re.fullmatch(rb"[A-Za-z_][A-Za-z0-9_]*", s):
                return s.decode()
    except Exception:
        pass
    return None

def guess(path):
    with open(path, "rb") as f:
        head = f.read(512)
        f.seek(0, 2)
        size = f.tell()

    if head[:4] == b"RAWT": return "RAWT", None
    if head[:4] == b"OggS": return "Ogg", None
    if head[:3] == b"ID3":  return "MP3", None
    if head[:4] == b"PK\x03\x04": return "ZIP", None
    if head[:4] == b"\x1bLua": return "Lua", None
    if head[:8] == b"\x89PNG\r\n\x1a\n": return "PNG", None
    if head[:4] == b"RIFF": return "RIFF", None
    if head[:4] == b"DDS ": return "DDS", None
    if head[:4] == b"fLaC": return "FLAC", None

    # マスターデータのテーブル形式: u32 count, その後 len+name
    try:
        cnt = struct.unpack_from("<I", head, 0)[0]
        if 1 <= cnt <= 200:
            nm = ascii_name(head, 4)
            if nm:
                return "TABLE", (cnt, nm)
    except Exception:
        pass

    # 連続する len+name 形式 (行データ?)
    if ascii_name(head, 0):
        return "LEN+NAME", ascii_name(head, 0)

    # UTF-16 / UTF-8 テキストか
    try:
        t = head[:128].decode("utf-8")
        if sum(1 for c in t if c.isprintable() or c in "\r\n\t") > len(t) * 0.9:
            return "TEXT?", None
    except Exception:
        pass
    try:
        t = head[:128].decode("utf-16-le")
        if sum(1 for c in t if c.isprintable()) > len(t) * 0.9:
            return "TEXT16?", None
    except Exception:
        pass

    return "unknown", head[:16].hex(" ")

buckets = collections.Counter()
examples = {}
sizes = collections.defaultdict(list)

for root, _, files in os.walk(SRC):
    for fn in files:
        if not fn.lower().endswith(".bin"):
            continue
        path = os.path.join(root, fn)
        kind, info = guess(path)
        if info and isinstance(info, tuple):
            key = f"{kind} count={info[0]} name={info[1]}"
        else:
            key = kind
        buckets[key] += 1
        examples.setdefault(key, fn)
        sizes[key].append(os.path.getsize(path))

print(f"{'件数':>6}  {'種類':<50}  {'サイズ中央':>10}  例")
print("-" * 100)
for k, v in buckets.most_common():
    s = sorted(sizes[k])
    med = s[len(s)//2]
    print(f"{v:>6}  {k[:50]:<50}  {med:>10}  {examples[k]}")
