#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ccx_chunks.py - adv_wld_*.sav を「FrELaIcP の塊」に分けて中身を調べる道具
(標準ライブラリだけで動きます。セーブは読むだけで、書き換えません)

  python3 ccx_chunks.py list <sav>                  塊の一覧(位置・圧縮サイズ・展開サイズ)
  python3 ccx_chunks.py diff <A.sav> <B.sav>        変わった塊を展開して、変わったバイトを出す
  python3 ccx_chunks.py dump <sav> <番号> <出力>    塊を1つ展開して書き出す(xxd で見る用)

塊の作り(仮説):
  印 "FrELaIcP"(8) + 圧縮サイズ(8, LE) + 不明な欄(8) + LZ4ブロック(圧縮サイズ分)
  次の塊は、その直後から始まる。
"""
import struct
import sys

MAGIC = b"FrELaIcP"
HEAD = 24


def parse(buf):
    """塊に分ける。戻り値: ([(位置, 圧縮サイズ, 欄16, データ), ...], 最後に読めた位置)"""
    chunks = []
    pos = 0
    while pos + HEAD <= len(buf) and buf[pos:pos + 8] == MAGIC:
        size = struct.unpack_from("<Q", buf, pos + 8)[0]
        field = struct.unpack_from("<Q", buf, pos + 16)[0]
        end = pos + HEAD + size
        if end > len(buf):
            print(f"  ! 塊{len(chunks)}: 圧縮サイズ {size} がファイルの外に出ます(位置 {pos})")
            break
        chunks.append((pos, size, field, buf[pos + HEAD:end]))
        pos = end
    return chunks, pos


def lz4_block(src):
    """LZ4ブロックの展開(純Python)。入力の終わりまで読む。"""
    out = bytearray()
    i = 0
    n = len(src)
    while i < n:
        token = src[i]
        i += 1
        lit = token >> 4
        if lit == 15:
            while True:
                b = src[i]
                i += 1
                lit += b
                if b != 255:
                    break
        out += src[i:i + lit]
        i += lit
        if i >= n:  # 最後の並びは文字だけ
            break
        off = src[i] | (src[i + 1] << 8)
        i += 2
        if off == 0 or off > len(out):
            raise ValueError(f"不正な距離 {off}(出力 {len(out)} バイト目)")
        ml = token & 15
        if ml == 15:
            while True:
                b = src[i]
                i += 1
                ml += b
                if b != 255:
                    break
        ml += 4
        start = len(out) - off
        if off >= ml:
            out += out[start:start + ml]
        else:  # 重なるコピー(0の連続など)
            pat = bytes(out[start:])
            out += (pat * (ml // off + 1))[:ml]
    return bytes(out)


def read_chunks(path):
    with open(path, "rb") as f:
        buf = f.read()
    chunks, end = parse(buf)
    return buf, chunks, end


def cmd_list(path):
    buf, chunks, end = read_chunks(path)
    print(f"{path}: {len(buf)} バイト、塊 {len(chunks)} 個")
    for i, (pos, size, field, data) in enumerate(chunks):
        try:
            raw = lz4_block(data)
            info = (f"展開 {len(raw)} バイト(0以外 {len(raw) - raw.count(0)})"
                    f"  先頭 {raw[:8].hex(' ')}")
        except Exception as e:
            info = f"展開失敗: {e}"
        print(f"  [{i:2}] 位置 {pos:8}  圧縮 {size:7}  欄16={field:#x}  {info}")
    if end != len(buf):
        print(f"  ! 最後の塊のあとに読めない {len(buf) - end} バイトがあります(位置 {end})")


def diff_positions(a, b):
    n = min(len(a), len(b))
    step = 4096
    pos = []
    for s in range(0, n, step):
        if a[s:s + step] != b[s:s + step]:
            for i in range(s, min(s + step, n)):
                if a[i] != b[i]:
                    pos.append(i)
    return pos


def group(pos, gap=8):
    runs = []
    for p in pos:
        if runs and p - runs[-1][1] <= gap:
            runs[-1][1] = p
        else:
            runs.append([p, p])
    return runs


def le(bs):
    return int.from_bytes(bs, "little")


def cmd_diff(pa, pb):
    A, ca, ea = read_chunks(pa)
    B, cb, eb = read_chunks(pb)
    print(f"A: {pa} {len(A)} バイト、塊 {len(ca)} 個")
    print(f"B: {pb} {len(B)} バイト、塊 {len(cb)} 個")
    if len(ca) != len(cb):
        print("  ! 塊の数が違います(番号が同じ塊どうしだけ比べます)")
    n = min(len(ca), len(cb))
    changed = [i for i in range(n) if ca[i][1:] != cb[i][1:]]
    print(f"中身が違う塊: {changed if changed else 'なし'}")
    for i in changed:
        print(f"\n=== 塊 [{i}] (A位置 {ca[i][0]} / B位置 {cb[i][0]}) ===")
        print(f"圧縮サイズ A={ca[i][1]} B={cb[i][1]}  欄16 A={ca[i][2]:#x} B={cb[i][2]:#x}")
        try:
            ra = lz4_block(ca[i][3])
            rb = lz4_block(cb[i][3])
        except Exception as e:
            print(f"展開に失敗: {e}")
            continue
        print(f"展開サイズ A={len(ra)} B={len(rb)}")
        if ra == rb:
            print("展開すると同じです(圧縮のしかたが違うだけ)")
            continue
        pos = diff_positions(ra, rb)
        runs = group(pos)
        print(f"違うバイト {len(pos)} 個、まとまり {len(runs)} か所")
        if len(pos) > 20000:
            print("  ! 多すぎます。ずれて(挿入/削除されて)いるか、広い範囲が変わっています")
        for s, e in runs[:40]:
            ln = e - s + 1
            lo, hi = max(0, s - 2), min(len(ra), len(rb), e + 3)
            a_hex = ra[lo:hi].hex(" ")
            b_hex = rb[lo:hi].hex(" ")
            extra = ""
            if ln <= 4:
                extra = f"  整数: {le(ra[s:e + 1])} → {le(rb[s:e + 1])}"
            print(f"  位置 {s} ({s:#x}) 長さ{ln}  A: {a_hex}\n"
                  f"{' ' * 30}B: {b_hex}{extra}")
        if len(runs) > 40:
            print(f"  …ほか {len(runs) - 40} か所")


def cmd_dump(path, num, out):
    buf, chunks, end = read_chunks(path)
    num = int(num)
    raw = lz4_block(chunks[num][3])
    with open(out, "wb") as f:
        f.write(raw)
    print(f"塊 [{num}] を展開して {out} に書きました({len(raw)} バイト)")


def main(argv):
    if len(argv) >= 3 and argv[1] == "list":
        cmd_list(argv[2])
    elif len(argv) >= 4 and argv[1] == "diff":
        cmd_diff(argv[2], argv[3])
    elif len(argv) >= 5 and argv[1] == "dump":
        cmd_dump(argv[2], argv[3], argv[4])
    else:
        print(__doc__)


if __name__ == "__main__":
    main(sys.argv)
