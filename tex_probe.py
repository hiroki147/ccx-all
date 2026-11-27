#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""res.pac のテクスチャ(RAWT)の形式を調べる確認用スクリプト(第2版)。
ゲームフォルダ(res.pac と blocks.csv がある場所)で実行:  python3 tex_probe.py
必要なもの:  pip install pillow texture2ddecoder
結果は texprobe2/ に、1枚のテクスチャにつき1枚の比較画像(候補の形式を横に並べたもの)で出力されます。
"""
import csv, io, os, struct, subprocess, sys, zlib
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
rows = list(csv.DictReader(open(os.path.join(HERE, "blocks.csv"))))
f = open(os.path.join(HERE, "res.pac"), "rb")
try:
    from PIL import Image, ImageDraw
except ImportError:
    sys.exit("Pillow が必要です:  pip install pillow")
try:
    import texture2ddecoder as T
except ImportError:
    T = None
    print("texture2ddecoder が無いので、圧縮形式(ASTC/ETC2/BC7)の候補は出せません:  pip install texture2ddecoder")


def raw(i):
    f.seek(int(rows[i]["offset"]))
    return f.read(int(rows[i]["comp"]))


def head(i, n=16):
    return zlib.decompressobj().decompress(raw(i), n)


def full(i):
    return zlib.decompress(raw(i))


tex, names = [], {}
for i in range(len(rows)):
    h = head(i)
    if h[:4] == b"RAWT":
        w, hh, f1, size = struct.unpack_from("<HHII", h, 4)
        tex.append((i, w, hh, f1, size, int(rows[i]["decomp"])))
        if i > 0 and int(rows[i - 1]["decomp"]) < (1 << 20):
            d = full(i - 1)
            n = struct.unpack_from("<I", d, 4)[0] if len(d) >= 12 else 0
            if d[8:12] == b"res_":
                names[i] = d[8:8 + n].decode("latin1")

print("RAWTテクスチャ:", len(tex), "個 / 名前が分かったもの:", len(names))
print("(形式コード, 1ピクセルあたりのバイト数) : 個数")
for k, v in Counter((hex(t[3]), round(t[4] / (t[1] * t[2]), 3)) for t in tex).most_common():
    print("  ", k, ":", v)


def bgra(data, w, h):
    return Image.frombytes("RGBA", (w, h), data, "raw", "BGRA")


# texture2ddecoder は入力によって異常終了することがあるので、別プロセスで復号する
SNIPPET = (
    "import sys, texture2ddecoder as T\n"
    "k, w, h = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])\n"
    "p = sys.stdin.buffer.read()\n"
    "fn = {'bc1': lambda: T.decode_bc1(p, w, h), 'bc3': lambda: T.decode_bc3(p, w, h),\n"
    "      'bc7': lambda: T.decode_bc7(p, w, h), 'astc': lambda: T.decode_astc(p, w, h, 4, 4),\n"
    "      'etc2a8': lambda: T.decode_etc2a8(p, w, h)}[k]\n"
    "sys.stdout.buffer.write(fn())\n"
)


def decode(kind, p, w, h):
    r = subprocess.run([sys.executable, "-c", SNIPPET, kind, str(w), str(h)], input=p, capture_output=True, timeout=120)
    if r.returncode != 0 or len(r.stdout) != w * h * 4:
        print(f"    {kind}: 復号できませんでした(この形式ではないか、非対応のデータ)")
        return None
    return bgra(r.stdout, w, h)


def cands(w, h, p, ratio):
    c = []
    if abs(ratio - 4) < 0.01:
        for m in ("RGBA", "BGRA", "ARGB", "ABGR"):
            c.append((m, Image.frombytes("RGBA", (w, h), p, "raw", m)))
    elif abs(ratio - 1) < 0.01:
        if T:
            for tag, kind in (("DXT5/BC3", "bc3"), ("BC7", "bc7"), ("ASTC4x4", "astc"), ("ETC2+A8", "etc2a8")):
                im = decode(kind, p, w, h)
                if im is not None:
                    c.append((tag, im))
        c.append(("L8 (gray)", Image.frombytes("L", (w, h), p).convert("RGBA")))
    elif abs(ratio - 0.5) < 0.01 and T:
        im = decode("bc1", p, w, h)
        if im is not None:
            c.append(("DXT1/BC1", im))
    return c


out = os.path.join(HERE, "texprobe2")
os.makedirs(out, exist_ok=True)
info = open(os.path.join(out, "info.txt"), "w", encoding="utf-8")
S = 128
picked = Counter()
for i, w, h, f1, size, dec in sorted(tex, key=lambda t: (t[0] not in names, abs(t[1] - 64) + abs(t[2] - 64))):
    ratio = size / (w * h)
    key = (hex(f1), round(ratio, 3))
    if picked[key] >= 6 or w < 32 or dec != size + 16:
        continue
    picked[key] += 1
    p = full(i)[16:]
    cs = cands(w, h, p, ratio)
    blocks = [p[k:k + 16] for k in range(0, len(p), 16)]
    nm = names.get(i, "(no name)")
    info.write(f"block {i} {w}x{h} code={hex(f1)} ratio={ratio} name={nm}\n  先頭64バイト: {p[:64].hex(' ')}\n"
               f"  16バイトずつの種類: {len(set(blocks))} / {len(blocks)}\n")
    if not cs:
        continue
    sheet = Image.new("RGBA", (len(cs) * (S + 10) + 10, S + 52), (60, 60, 60, 255))
    d = ImageDraw.Draw(sheet)
    d.text((8, 4), f"block {i}  {w}x{h}  code={hex(f1)}  {nm[:60]}", fill=(255, 255, 255, 255))
    for k, (tag, im) in enumerate(cs):
        im = im.resize((S, S), Image.NEAREST)
        bg = Image.new("RGBA", (S, S), (110, 110, 110, 255))
        bg.alpha_composite(im)
        sheet.paste(bg, (10 + k * (S + 10), 22))
        d.text((10 + k * (S + 10), S + 28), tag, fill=(255, 230, 120, 255))
    sheet.save(os.path.join(out, f"sheet_{i:04d}_{w}x{h}_{hex(f1)}.png"))
info.close()
print("\ntexprobe2/ に比較画像を書き出しました(sheet_*.png)。")
print("名前つきを優先して選んでいます。正しく見える形式が1つでもあれば、その形式名を教えてください。")
print("全部おかしいときは、texprobe2/info.txt の中身(先頭の数ブロックぶん)を貼ってください。")
