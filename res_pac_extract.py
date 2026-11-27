#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
res.pac 完全抽出ツール (Cube Creator X 用)

これまでの解析で判明した全知識を統合:
  - 64KB ページ + 0x30 ヘッダ + zlib の構造
  - 名前ブロック (res_ で始まる) とデータブロックのペア
  - 目次ブロック (00077) から .scb 名を取得して本体に割り当て
  - マジック判定 (RAWT/OggS/PK/OTTO/{/AS2バイトコード)

使い方:
    python3 res_pac_extract.py [res.pac] [出力先]
デフォルト:
    res.pac  →  res_extracted_v2/
"""
import os, sys, re, csv, json, struct, zlib, mmap
from collections import OrderedDict

PAC = sys.argv[1] if len(sys.argv) > 1 else "res.pac"
OUT = sys.argv[2] if len(sys.argv) > 2 else "res_extracted_v2"
PAGE = 0x10000
HDR  = 0x30

# ---------------------------------------------------------------- 1. ブロック走査
def scan_blocks(path):
    """res.pac を全走査して (offset, comp_size, decomp_size, head128) を返す"""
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
                        if len(head) < 160:
                            head = (head + o)[:160]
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


# ---------------------------------------------------------------- 2. 名前ブロック判定
NAME_RE = re.compile(rb"^[A-Za-z0-9_./\-]{4,256}$")

def extract_name(d):
    """名前ブロックなら名前を返す。判定できないなら None"""
    # パターン A: u32 長 + 名前 (先頭 8 バイトがヘッダ)
    for base in (0, 4, 8):
        if base + 4 > len(d):
            continue
        try:
            L = struct.unpack_from("<I", d, base)[0]
        except struct.error:
            continue
        if not (4 <= L <= 256):
            continue
        if base + 4 + L > len(d):
            continue
        s = d[base + 4:base + 4 + L]
        if NAME_RE.match(s):
            name = s.decode("latin1")
            if name.startswith("res") or name.startswith("res/") or "." in name:
                return name
    return None


# ---------------------------------------------------------------- 3. マジック判定
def guess_kind(d):
    if d[:4] == b"RAWT":     return "texture", "rawt"
    if d[:4] == b"OggS":     return "audio", "ogg"
    if d[:3] == b"ID3":      return "audio", "mp3"
    if d[:4] == b"PK\x03\x04": return "archive", "zip"
    if d[:8] == b"\x89PNG\r\n\x1a\n": return "image", "png"
    if d[:4] == b"RIFF":     return "audio", "wav"
    if d[:4] == b"fLaC":     return "audio", "flac"
    if d[:4] == b"OTTO":     return "font", "otf"
    if d[:4] == b"\x00\x01\x00\x00": return "font", "ttf"
    if d[:4] == b"true" or d[:4] == b"ttcf": return "font", "ttc"
    if d[:4] == b"DDS ":     return "texture", "dds"
    if d[:1] == b"{":        return "json", "json"
    if d[:4] == b"\x1bLua":  return "script", "luac"
    if d[:4] == b"\x13\x00\x00\x00": return "voxel", "bin"
    if d[:24] == b"\x10\x00\x00\x00system_parameter": return "master", "bin"
    # AS2 バイトコード判定
    if is_as2(d):            return "as2", "scb"
    # テキスト判定 (UTF-8)
    try:
        t = d[:256].decode("utf-8")
        if sum(1 for c in t if c.isprintable() or c in "\r\n\t") > len(t) * 0.9:
            return "text", "txt"
    except Exception:
        pass
    return "bin", "bin"


# AS2 opcode の頻出セット (この VM 用)
AS2_STARTERS = {0x88, 0x96, 0x9b, 0x8e, 0x3e, 0x52, 0x1c, 0x1d, 0x4e, 0x4f,
                0x99, 0x9d, 0x3a, 0x17, 0x60, 0x49, 0x12, 0x47, 0x42, 0x43}

def is_as2(d):
    """先頭が AS2 バイトコードかどうか"""
    if len(d) < 16:
        return False
    # 先頭4バイトが ASCII 可読なら除外
    if all(32 <= b < 127 for b in d[:4]):
        return False
    p, hits, total = 0, 0, 0
    while p + 3 < len(d) and total < 20:
        b = d[p]
        if b == 0x96:
            n = struct.unpack_from("<H", d, p + 1)[0]
            if 1 <= n <= 300:
                p += 3 + n; hits += 1; total += 1
                continue
        elif b in (0x9b, 0x8e):
            n = struct.unpack_from("<H", d, p + 1)[0]
            if 1 <= n <= 300:
                p += 3 + n + 2; hits += 1; total += 1
                continue
        elif b in AS2_STARTERS:
            p += 1; total += 1
            continue
        break
    return hits >= 3 and total >= 5


# ---------------------------------------------------------------- 4. .scb 目次
def find_scb_manifest(blocks, decoders):
    """目次ブロックを探して .scb 名リストを返す"""
    for i, (off, comp, dec, head) in enumerate(blocks):
        if dec > 32_000_000:  # 巨大ブロックは除く (076-000077 が該当)
            continue
        d = decoders(i)
        if d.count(b".scb") < 5:
            continue
        names = [m.decode("latin1")
                 for m in re.findall(rb"res/script/[A-Za-z0-9_/]+\.scb", d)]
        if len(names) >= 10:
            return i, names
    return None, []


# ---------------------------------------------------------------- 5. 安全なファイル名
def safe(s):
    s = s.replace("\\", "/")
    s = re.sub(r'[<>:"|?*\x00-\x1f]', "_", s)
    s = s.strip("/").strip(".")
    return s or "unnamed"


# ---------------------------------------------------------------- 6. メイン
def main():
    print(f"res.pac: {PAC}")
    print(f"出力先  : {OUT}/")
    os.makedirs(OUT, exist_ok=True)

    print("\n[1/4] ブロック走査中...")
    blocks = scan_blocks(PAC)
    print(f"      {len(blocks)} 個の zlib ブロック")

    # 展開キャッシュ (目次探索用)
    def decode_at(i):
        off, comp, dec, _ = blocks[i]
        with open(PAC, "rb") as f:
            f.seek(off)
            return zlib.decompress(f.read(comp))

    print("\n[2/4] .scb 目次を探しています...")
    manifest_idx, scb_names = find_scb_manifest(blocks, decode_at)
    if manifest_idx is not None:
        print(f"      目次: ブロック {manifest_idx} に .scb 名 {len(scb_names)} 件")
    else:
        print("      .scb 目次は見つかりませんでした")

    print("\n[3/4] ブロック展開 & 保存中...")
    # カテゴリ別に分ける
    cats = ["texture", "audio", "font", "json", "as2", "voxel",
            "master", "image", "archive", "text", "script", "bin"]
    for c in cats:
        os.makedirs(os.path.join(OUT, c), exist_ok=True)

    manifest = []
    pending_name = None
    as2_seen = []  # AS2 実体の登場順
    scb_assigned = 0

    with open(PAC, "rb") as f:
        for i, (off, comp, dec, head) in enumerate(blocks):
            f.seek(off)
            try:
                d = zlib.decompress(f.read(comp))
            except Exception as e:
                print(f"  [{i:5d}] 0x{off:08x} 展開失敗: {e}")
                continue

            # 名前ブロック?
            name = extract_name(d)
            if name and dec < 8192:
                pending_name = name
                manifest.append(dict(idx=i, off=off, comp=comp, dec=dec,
                                     kind="name", name=name))
                continue

            kind, ext = guess_kind(d)

            # AS2 なら目次から名前を当てる
            if kind == "as2" and scb_assigned < len(scb_names):
                name = scb_names[scb_assigned]
                scb_assigned += 1
                as2_seen.append((i, name))
            else:
                name = pending_name
            pending_name = None

            # 保存先パス決定
            if name:
                base = safe(name)
                if not os.path.splitext(base)[1]:
                    base += "." + ext
            else:
                base = f"{i:05d}_{off:08x}.{ext}"

            path = os.path.join(OUT, kind, base)
            os.makedirs(os.path.dirname(path), exist_ok=True)

            # 重複回避
            root, e = os.path.splitext(path)
            k, p2 = 1, path
            while os.path.exists(p2):
                p2 = f"{root}_{k}{e}"
                k += 1
            with open(p2, "wb") as g:
                g.write(d)

            rel = os.path.relpath(p2, OUT)
            manifest.append(dict(idx=i, off=off, comp=comp, dec=dec,
                                 kind=kind, name=name, path=rel))

            # 進捗 (100件ごと)
            if (i + 1) % 100 == 0:
                print(f"      [{i+1:5d}/{len(blocks)}] {rel}")

    print(f"      完了: {len(manifest)} エントリ")

    # マニフェスト出力
    with open(os.path.join(OUT, "_manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=1, ensure_ascii=False)

    # 統計
    from collections import Counter
    c = Counter(m["kind"] for m in manifest)
    print("\n[4/4] 種類別の集計:")
    for k, v in c.most_common():
        print(f"      {v:5d}  {k}")
    print(f"\n      出力: {OUT}/")
    print(f"      マニフェスト: {OUT}/_manifest.json")


if __name__ == "__main__":
    main()
