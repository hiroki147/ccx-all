#!/usr/bin/env python3
"""Bone_root を含むブロックからボーン名と構造を抜き出す"""
import os, re, struct, sys

SRC = sys.argv[1] if len(sys.argv) > 1 else "res_extracted"
OUT = sys.argv[2] if len(sys.argv) > 2 else "bones"

os.makedirs(OUT, exist_ok=True)
n_bone = 0
for fn in sorted(os.listdir(SRC)):
    if not fn.endswith(".bin"):
        continue
    p = os.path.join(SRC, fn)
    with open(p, "rb") as f:
        d = f.read()
    if b"Bone_root" not in d[:200]:
        continue
    n_bone += 1

    # 先頭を解析
    dur = struct.unpack_from("<f", d, 0)[0]
    f4  = struct.unpack_from("<I", d, 4)[0]
    nb  = struct.unpack_from("<I", d, 8)[0]

    # ボーン名を全部拾う (name_len + name + pad to 4)
    names, off = [], 12
    for _ in range(200):  # 安全上限
        if off + 4 > len(d):
            break
        nl = struct.unpack_from("<I", d, off)[0]
        if not (1 <= nl <= 64):
            break
        nm = d[off+4:off+4+nl]
        if not re.fullmatch(rb"[A-Za-z_][A-Za-z0-9_]*", nm):
            break
        names.append(nm.decode())
        off = (off + 4 + nl + 3) & ~3

    out_path = os.path.join(OUT, fn.replace(".bin", ".txt"))
    with open(out_path, "w") as g:
        g.write(f"file: {fn}\n")
        g.write(f"size: {len(d)}\n")
        g.write(f"float[0] (duration?): {dur}\n")
        g.write(f"u32[1]: {f4}\n")
        g.write(f"u32[2] (bone_count?): {nb}\n")
        g.write(f"names read ({len(names)}):\n")
        for i, nm in enumerate(names):
            g.write(f"  [{i:3d}] {nm}\n")

    print(f"{fn}: dur={dur:.4f} n_bones={nb} names={len(names)} ({names[:3]}{'...' if len(names)>3 else ''})")

print(f"\n処理したボーンアニメーション: {n_bone} 件 -> {OUT}/")
