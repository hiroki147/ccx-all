#!/usr/bin/env python3
"""res_extracted/*.bin の unknown を先頭バイトで分類して見せる"""
import os, sys, struct, collections

SRC = sys.argv[1] if len(sys.argv) > 1 else "res_extracted"
SHOW_GROUPS = 25
HEX_PER_GROUP = 6

def is_unknown(path):
    with open(path, "rb") as f:
        head = f.read(64)
    for magic in (b"RAWT", b"OggS", b"ID3", b"PK\x03\x04",
                  b"\x1bLua", b"\x89PNG", b"RIFF", b"DDS ", b"fLaC"):
        if head.startswith(magic):
            return None
    # TABLE形式判定
    try:
        cnt = struct.unpack_from("<I", head, 0)[0]
        if 1 <= cnt <= 200:
            n = struct.unpack_from("<I", head, 4)[0]
            if 3 <= n <= 64:
                s = head[8:8+n]
                if all(32 <= c < 127 for c in s):
                    return None
    except Exception:
        pass
    return head[:16]

groups = collections.defaultdict(list)
for root, _, files in os.walk(SRC):
    for fn in files:
        if not fn.endswith(".bin"):
            continue
        p = os.path.join(root, fn)
        head16 = is_unknown(p)
        if head16 is None:
            continue
        # 先頭4バイト + 4-8バイトをキーに
        key = head16[:8].hex()
        groups[key].append((fn, os.path.getsize(p)))

print(f"unknown ブロック数: {sum(len(v) for v in groups.values())}")
print(f"先頭8バイトのユニークパターン: {len(groups)}\n")

print(f"{'件数':>6}  {'先頭8バイト':<20}  {'uint32[0]':>12}  {'uint32[1]':>12}  代表ファイル")
for k, v in sorted(groups.items(), key=lambda x: -len(x[1]))[:SHOW_GROUPS]:
    b = bytes.fromhex(k)
    u0, u1 = struct.unpack("<II", b)
    print(f"{len(v):>6}  {k:<20}  {u0:>12}  {u1:>12}  {v[0][0]}")

print("\n\n=== 上位グループの先頭64バイト ===")
for k, v in sorted(groups.items(), key=lambda x: -len(x[1]))[:HEX_PER_GROUP]:
    fn, size = v[0]
    with open(os.path.join(SRC, fn), "rb") as f:
        d = f.read(64)
    print(f"\n--- {k} ({len(v)}件) 例: {fn} ({size}B) ---")
    for i in range(0, 64, 16):
        h = d[i:i+16]
        a = "".join(chr(c) if 32 <= c < 127 else "." for c in h)
        print(f"  {i:04x}  {h.hex(' '):<47}  {a}")
