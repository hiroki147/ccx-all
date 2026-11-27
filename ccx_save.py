#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Cube Creator X セーブ・ワールドの解析ツール(ccx_studio.py とは別のファイルです)

    python3 ccx_save.py probe FILE      ファイルの形式を調べる(見出し・印・圧縮の種類・データの密度)
    python3 ccx_save.py diff A B        2つのファイルの違いを調べる
                                        (例: 何も置いていないワールドと、ブロックを1つ置いたワールド)

どちらも、ファイルを読むだけです。ファイルは変更しません。
標準ライブラリだけで動きます。lz4 / zstandard が入っていれば、それも試します。
"""
import bz2, lzma, math, os, re, struct, sys, zlib
from collections import Counter


def entropy(b):
    if not b:
        return 0.0
    c = Counter(b)
    n = len(b)
    return -sum(v / n * math.log2(v / n) for v in c.values())


def lz4_block(buf, start, max_in=1 << 17, max_out=1 << 23):
    """LZ4 のブロック形式(見出しなし)として読めるかを試す。読めたら出力、だめなら None"""
    i, out, n, seqs = start, bytearray(), min(len(buf), start + max_in), 0
    while i < n:
        tok = buf[i]
        i += 1
        ll = tok >> 4
        if ll == 15:
            while True:
                if i >= n:
                    return bytes(out) if seqs >= 8 and i - start >= 512 else None
                b = buf[i]
                i += 1
                ll += b
                if b != 255:
                    break
        if i + ll > n:
            break
        out += buf[i:i + ll]
        i += ll
        if i + 2 > n:
            break
        off = buf[i] | (buf[i + 1] << 8)
        i += 2
        if off == 0 or off > len(out):
            return bytes(out) if seqs >= 8 and i - start >= 512 else None
        ml = tok & 15
        if ml == 15:
            while True:
                if i >= n:
                    return None
                b = buf[i]
                i += 1
                ml += b
                if b != 255:
                    break
        for _ in range(ml + 4):
            out.append(out[-off])
        seqs += 1
        if len(out) > max_out:
            break
    return bytes(out) if seqs >= 8 and i - start >= 512 else None


def _stream(make, buf, start, cap=1 << 22):
    d = make()
    try:
        out = d.decompress(buf[start:start + (1 << 20)], cap) if not isinstance(d, (bz2.BZ2Decompressor, lzma.LZMADecompressor)) \
            else d.decompress(buf[start:start + (1 << 20)], cap)
    except Exception:
        return None
    return out if len(out) >= 256 else None


def decoders():
    ds = {
        "zlib": lambda b, s: _stream(lambda: zlib.decompressobj(15), b, s),
        "raw-deflate": lambda b, s: _stream(lambda: zlib.decompressobj(-15), b, s),
        "gzip": lambda b, s: _stream(lambda: zlib.decompressobj(31), b, s),
        "bz2": lambda b, s: _stream(bz2.BZ2Decompressor, b, s),
        "lzma/xz": lambda b, s: _stream(lzma.LZMADecompressor, b, s),
        "lz4-block": lz4_block,
    }
    try:
        import zstandard

        def zst(b, s):
            try:
                return zstandard.ZstdDecompressor().decompressobj().decompress(b[s:s + (1 << 20)])[:1 << 22] or None
            except Exception:
                return None
        ds["zstd"] = zst
    except ImportError:
        pass
    return ds


def hexs(b, n=32):
    return " ".join(f"{x:02x}" for x in b[:n])


def cmd_probe(path):
    data = open(path, "rb").read()
    print(f"{os.path.basename(path)}: {len(data)} バイト")
    print("先頭 64 バイト:", hexs(data, 64))
    words = struct.unpack_from("<16I", data, 0) if len(data) >= 64 else ()
    print("先頭を 4 バイトの整数(リトルエンディアン)で読むと:", list(words))
    print("文字列として読める部分(先頭 256 バイト):", [m.group().decode("latin1") for m in re.finditer(rb"[ -~]{4,}", data[:256])])
    # 印(繰り返し出てくる4文字)
    tags = Counter(m.group() for m in re.finditer(rb"[A-Za-z]{4}", data))
    rep = [(t.decode(), c) for t, c in tags.most_common(40) if c >= 5 and len(set(t)) > 1][:8]
    print("繰り返し出てくる4文字の印(多い順):", rep if rep else "なし")
    for tag in (b"WLDB", data[:8]):
        pos = [m.start() for m in re.finditer(re.escape(tag), data)]
        gaps = [b - a for a, b in zip(pos, pos[1:])]
        print(f"{tag!r} の位置: {len(pos)} 個 {pos[:6]}{' …' if len(pos) > 6 else ''}"
              + (f" / 間隔の例 {gaps[:6]}、最も多い間隔 {Counter(gaps).most_common(2)}" if gaps else ""))
    # データの密度(エントロピー): 圧縮されていれば 7.9 近く、詰めて並べただけなら低い
    n = len(data)
    marks = [0, n // 4, n // 2, 3 * n // 4, max(0, n - 65536)]
    print("データの密度(0〜8、圧縮されていると 7.8 以上):",
          [(m, round(entropy(data[m:m + 65536]), 2)) for m in marks])
    print("0 のバイトの割合:", f"{data.count(0) / n:.1%}")
    # 圧縮の種類を試す(見出しの後ろと、印の後ろから)
    starts = set(range(0, min(96, n)))
    for m in re.finditer(rb"WLDB", data[:1 << 22]):
        starts.update(range(m.start(), m.start() + 40))
    found = []
    for name, fn in decoders().items():
        for s in sorted(starts):
            out = fn(data, s)
            if out:
                found.append((name, s, len(out), hexs(out, 24)))
                break
    if found:
        print("\n読めた圧縮の種類:")
        for name, s, ln, h in found:
            print(f"  {name}: 位置 {s} から {ln} バイト以上に展開できました。先頭: {h}")
    else:
        print("\n標準的な圧縮(zlib / raw deflate / gzip / bz2 / xz / lz4 / zstd)としては、読めませんでした。")
        print("→ 独自の圧縮か、圧縮ではなく、詰めて並べた形式かもしれません。diff で、2つのセーブの違いを調べてください。")
    ids = cube_ids()
    if ids:
        print(f"\nブロックID(tables/master_cube.tsv)の数: {len(ids)}")


def cube_ids():
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tables", "master_cube.tsv")
    try:
        with open(p, encoding="utf-8", newline="") as f:
            return {int(l.split("\t")[0]) for l in list(f)[1:] if l.strip()}
    except (OSError, ValueError):
        return set()


def cmd_diff(pa, pb):
    a, b = open(pa, "rb").read(), open(pb, "rb").read()
    print(f"A: {os.path.basename(pa)} {len(a)} バイト\nB: {os.path.basename(pb)} {len(b)} バイト  (差 {len(b) - len(a):+d})")
    m = min(len(a), len(b))
    pre = next((i for i in range(m) if a[i] != b[i]), m)
    suf = next((i for i in range(m - pre) if a[-1 - i] != b[-1 - i]), m - pre)
    print(f"先頭から同じ部分: {pre} バイト / 末尾から同じ部分: {suf} バイト")
    print(f"違う部分(A): {len(a) - pre - suf} バイト、(B): {len(b) - pre - suf} バイト  ← 1か所だけの変更なら、ここに変更したブロックを含む塊が入っています")
    if pre < m:
        lo = max(0, pre - 16)
        print(f"最初の違い(位置 {pre})の前後:\n  A: {hexs(a[lo:], 48)}\n  B: {hexs(b[lo:], 48)}")
    if len(a) >= 64 and len(b) >= 64:
        wa, wb = struct.unpack_from("<16I", a), struct.unpack_from("<16I", b)
        d = [(i * 4, x, y) for i, (x, y) in enumerate(zip(wa, wb)) if x != y]
        print("先頭 64 バイトで違う 4 バイトの整数:", d if d else "なし")
    if len(a) == len(b):
        ranges, i = [], 0
        while i < m and len(ranges) < 20:
            if a[i] != b[i]:
                j = i
                while j < m and a[j] != b[j]:
                    j += 1
                ranges.append((i, j - i))
                i = j
            else:
                i += 1
        print("同じ大きさです。違う範囲(位置, 長さ)の最初の20個:", ranges)
    else:
        print("大きさが違うので、変更した塊の後ろが、ずれています。変更した塊の位置の目安は、上の「最初の違い」です。")


def main():
    a = sys.argv[1:]
    if len(a) == 2 and a[0] == "probe":
        cmd_probe(a[1])
    elif len(a) == 3 and a[0] == "diff":
        cmd_diff(a[1], a[2])
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
