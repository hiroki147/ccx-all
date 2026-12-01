#!/usr/bin/env python3
"""bin2obj.py - 00000_Camera_eye.bin 形式のモデルを OBJ に変換する(標準ライブラリのみ)

使い方:
    python3 bin2obj.py model.bin              -> model.obj
    python3 bin2obj.py a.bin b.bin -o outdir  -> outdir/a.obj, outdir/b.obj
    python3 bin2obj.py model.bin --info       -> 検出したメッシュ情報だけ表示

対応している内容(解析で分かった範囲):
    - メッシュヘッダー: [4byte][V][a][I][u32 x4][02 00 04 00] の後に頂点データ
    - 頂点 V個 (1個あたり S バイト、自動判定) + 16bit三角形インデックス I個
    - S=56 のときは 位置 / 法線 / UV を取り出す。それ以外は位置と推定法線のみ
    - 輪郭線用メッシュ(インデックス数が3の倍数でないもの)は三角形でないのでスキップ
"""
import argparse
import math
import os
import re
import struct
import sys

SIG = b"\x02\x00\x04\x00"


def read_strings(d):
    """長さ付き文字列(u32長 + ASCII)の位置と中身を列挙"""
    out = []
    i = 0
    n = len(d)
    while i < n - 5:
        ln = struct.unpack_from("<I", d, i)[0]
        if 3 <= ln <= 64 and i + 4 + ln <= n:
            s = d[i + 4:i + 4 + ln]
            if re.fullmatch(rb"[A-Za-z_][A-Za-z0-9_.\-]*", s):
                out.append((i, s.decode()))
                i += 4 + ln
                continue
        i += 1
    return out


def is_name_at(d, pos):
    if pos == len(d):
        return True
    if pos + 5 > len(d):
        return False
    ln = struct.unpack_from("<I", d, pos)[0]
    if not (3 <= ln <= 64) or pos + 4 + ln > len(d):
        return False
    return re.fullmatch(rb"[A-Za-z_][A-Za-z0-9_.\-]*", d[pos + 4:pos + 4 + ln]) is not None


def find_meshes(d):
    strings = read_strings(d)
    meshes = []
    pos = 0
    while True:
        k = d.find(SIG, pos)
        if k < 0:
            break
        pos = k + 1
        h = k - 0x20  # ヘッダー先頭(先頭の4バイトの種別値の位置)
        if h < 0:
            continue
        v = struct.unpack_from("<I", d, k - 0x1C)[0]
        a = struct.unpack_from("<I", d, k - 0x18)[0]
        ic = struct.unpack_from("<I", d, k - 0x14)[0]
        if not (1 <= v <= 65535 and 1 <= ic <= 300000):
            continue
        data = k + 4
        stride = None
        for s in range(12, 200, 4):
            end = data + v * s + ic * 2
            if end > len(d):
                break
            if is_name_at(d, end):
                stride = s
                break
        if stride is None:
            continue
        name = "mesh%d" % len(meshes)
        for p, s in strings:
            if p < h:
                name = s
        meshes.append(dict(name=name, header=h, V=v, I=ic, S=stride, data=data, a=a))
    return meshes


def unit_triples(d, m):
    res = []
    for k in range(0, m["S"] // 4 - 2):
        ok = 0
        for i in range(m["V"]):
            f = struct.unpack_from("<3f", d, m["data"] + i * m["S"] + k * 4)
            if abs(math.sqrt(sum(x * x for x in f)) - 1) < 0.02:
                ok += 1
        if ok >= m["V"] * 0.95:
            res.append(k)
    return res


def convert(d, m, out_path, base_index_name):
    V, S, ic = m["V"], m["S"], m["I"]
    nrm = uv = None
    if S == 56:
        nrm, uv = 8, 12
    else:
        u = [k for k in unit_triples(d, m) if k >= 3]
        if u:
            nrm = u[-1]
    lines = ["# %s (from %s)" % (m["name"], base_index_name), "o %s" % m["name"]]
    verts = [struct.unpack_from("<%df" % (S // 4), d, m["data"] + i * S) for i in range(V)]
    for v in verts:
        lines.append("v %.6f %.6f %.6f" % v[0:3])
    if uv is not None:
        for v in verts:
            lines.append("vt %.6f %.6f" % (v[uv], 1 - v[uv + 1]))
    if nrm is not None:
        for v in verts:
            lines.append("vn %.6f %.6f %.6f" % v[nrm:nrm + 3])
    idx = struct.unpack_from("<%dH" % ic, d, m["data"] + V * S)
    for t in range(0, ic - ic % 3, 3):
        tri = [i + 1 for i in idx[t:t + 3]]
        if max(tri) > V:
            continue
        if uv is not None and nrm is not None:
            lines.append("f " + " ".join("%d/%d/%d" % (i, i, i) for i in tri))
        elif nrm is not None:
            lines.append("f " + " ".join("%d//%d" % (i, i) for i in tri))
        else:
            lines.append("f %d %d %d" % tuple(tri))
    with open(out_path, "w") as f:
        f.write("\n".join(lines) + "\n")


def main():
    ap = argparse.ArgumentParser(description="Camera_eye形式 .bin -> OBJ")
    ap.add_argument("inputs", nargs="+")
    ap.add_argument("-o", "--outdir", default=None)
    ap.add_argument("--info", action="store_true")
    a = ap.parse_args()
    if a.outdir:
        os.makedirs(a.outdir, exist_ok=True)
    for path in a.inputs:
        d = open(path, "rb").read()
        meshes = find_meshes(d)
        print("%s: メッシュ %d 個" % (path, len(meshes)))
        stem = os.path.splitext(os.path.basename(path))[0]
        outdir = a.outdir or os.path.dirname(os.path.abspath(path))
        for n, m in enumerate(meshes):
            tri_ok = m["I"] % 3 == 0
            print("  [%d] %s  頂点=%d インデックス=%d 1頂点=%dバイト %s" % (
                n, m["name"], m["V"], m["I"], m["S"],
                "" if tri_ok else "(三角形ではないのでスキップ)"))
            if a.info or not tri_ok:
                continue
            safe = re.sub(r"[^A-Za-z0-9_.\-]", "_", m["name"])
            if len(meshes) == 1:
                out = os.path.join(outdir, stem + ".obj")
            else:
                out = os.path.join(outdir, "%s_%s.obj" % (stem, safe))
            convert(d, m, out, os.path.basename(path))
            print("      -> %s" % out)


if __name__ == "__main__":
    sys.exit(main())
