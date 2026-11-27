#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ccx.py - Cube Creator X res.pac ツール

使い方:
    python3 ccx.py extract [res.pac] [outdir]     res.pac を解凍
    python3 ccx.py disasm  <scb|dir> [outdir]     AS2 逆アセンブル
    python3 ccx.py repack  <file> [res.pac]       修正ファイルを書き戻す
    python3 ccx.py find    <名前の一部> [outdir]  .scb を名前で検索
    python3 ccx.py list    [outdir]               .scb 対応表を表示

仕様:
    - AS2 (.scb) は必ず "NNNNN_OOOOOOOO.scb" の番号付きで保存 (repack 用)
    - outdir/as2/_scb_map.txt に「番号付き ⇔ 論理名」の対応表を出力
    - repack はファイル名の番号から自動で書き込み位置を決定
"""
import os, sys, re, json, struct, zlib, mmap, shutil
from collections import Counter

PAGE = 0x10000
HDR  = 0x30

AS2_OPS = {
    0x04:"NextFrame",0x05:"PrevFrame",0x06:"Play",0x07:"Stop",
    0x08:"ToggleQuality",0x09:"StopSounds",
    0x0A:"Add",0x0B:"Subtract",0x0C:"Multiply",0x0D:"Divide",
    0x0E:"Equals",0x0F:"Less",0x10:"And",0x11:"Or",0x12:"Not",
    0x13:"StringEquals",0x14:"StringLength",0x15:"StringExtract",
    0x17:"Pop",0x18:"ToInteger",0x1A:"ToString",0x1B:"ToNumber",
    0x1C:"GetVariable",0x1D:"SetVariable",
    0x20:"SetTarget2",0x21:"StringAdd",0x22:"GetProperty",0x23:"SetProperty",
    0x24:"CloneSprite",0x25:"RemoveSprite",0x26:"Trace",
    0x27:"StartDrag",0x28:"EndDrag",0x29:"StringLess",
    0x30:"RandomNumber",0x31:"MBStringLength",0x32:"CharToAscii",
    0x33:"AsciiToChar",0x34:"GetTime",0x35:"MBStringExtract",
    0x36:"MBCharToAscii",0x37:"MBAsciiToChar",
    0x3A:"Return",0x3D:"CallFunction",0x3E:"Return2",0x3F:"Modulo",
    0x40:"NewObject",0x41:"DefineLocal2",0x42:"InitArray",
    0x43:"InitObject",0x44:"TypeOf",0x45:"TargetPath",
    0x46:"Enumerate",0x47:"Add2",0x48:"Less2",0x49:"Equals2",
    0x4A:"ToNumber2",0x4B:"ToString2",0x4C:"PushDuplicate",
    0x4D:"StackSwap",0x4E:"GetMember",0x4F:"SetMember",
    0x50:"Increment",0x51:"Decrement",0x52:"CallMethod",
    0x53:"NewMethod",0x54:"InstanceOf",0x55:"Enumerate2",
    0x60:"BitAnd",0x61:"BitOr",0x62:"BitXor",
    0x63:"BitLShift",0x64:"BitRShift",0x65:"BitURShift",
    0x66:"StrictEquals",0x67:"Greater",0x68:"StringGreater",
    0x69:"Extends",
    0xF6:"End",0xF7:"Nop",
}
AS2_STARTERS = {0x88,0x96,0x9b,0x8e,0x3e,0x52,0x1c,0x1d,0x4e,0x4f,
                0x99,0x9d,0x3a,0x17,0x60,0x49,0x12,0x47,0x42,0x43}
NAME_RE = re.compile(rb"^[A-Za-z0-9_./\-]{4,256}$")


# ============================================================ res.pac 走査
def scan_blocks(path):
    size = os.path.getsize(path)
    blocks, pos = [], HDR
    with open(path, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as mm:
        while pos + 2 <= size:
            b0, b1 = mm[pos], mm[pos+1]
            if b0 == 0x78 and ((b0 << 8) | b1) % 31 == 0:
                d, n, got, head, ok = zlib.decompressobj(), 0, 0, b"", False
                try:
                    while pos + got < size:
                        chunk = mm[pos+got:pos+got+(256<<10)]
                        o = d.decompress(chunk)
                        if len(head) < 160:
                            head = (head + o)[:160]
                        n += len(o)
                        got += len(chunk)
                        if d.eof:
                            ok = True; break
                except zlib.error:
                    ok = False
                if ok:
                    comp = got - len(d.unused_data)
                    blocks.append((pos, comp, n, head))
                    pos = HDR + -(-(pos + comp - HDR) // PAGE) * PAGE
                    continue
            pos += PAGE
    return blocks


# ============================================================ 判定
def extract_name(d):
    for base in (0, 4, 8):
        if base + 4 > len(d): continue
        try:
            L = struct.unpack_from("<I", d, base)[0]
        except struct.error:
            continue
        if not (4 <= L <= 256) or base + 4 + L > len(d): continue
        s = d[base+4:base+4+L]
        if NAME_RE.match(s):
            n = s.decode("latin1")
            if n.startswith("res") or "." in n:
                return n
    return None


def guess_kind(d):
    if d[:4] == b"RAWT": return "texture", "rawt"
    if d[:4] == b"OggS": return "audio",   "ogg"
    if d[:3] == b"ID3":  return "audio",   "mp3"
    if d[:4] == b"PK\x03\x04": return "archive", "zip"
    if d[:8] == b"\x89PNG\r\n\x1a\n": return "image", "png"
    if d[:4] == b"RIFF": return "audio", "wav"
    if d[:4] == b"fLaC": return "audio", "flac"
    if d[:4] == b"OTTO": return "font",  "otf"
    if d[:4] == b"\x00\x01\x00\x00": return "font", "ttf"
    if d[:4] == b"DDS ": return "texture", "dds"
    if d[:1] == b"{":    return "json",  "json"
    if d[:4] == b"\x1bLua": return "script", "luac"
    if d[:4] == b"\x13\x00\x00\x00": return "voxel", "bin"
    if d[:24] == b"\x10\x00\x00\x00system_parameter": return "master", "bin"
    if is_as2(d): return "as2", "scb"
    try:
        t = d[:256].decode("utf-8")
        if sum(1 for c in t if c.isprintable() or c in "\r\n\t") > len(t) * 0.9:
            return "text", "txt"
    except Exception:
        pass
    return "bin", "bin"


def is_as2(d):
    if len(d) < 16: return False
    if all(32 <= b < 127 for b in d[:4]): return False
    p, hits, total = 0, 0, 0
    while p + 3 < len(d) and total < 20:
        b = d[p]
        if b == 0x96:
            n = struct.unpack_from("<H", d, p+1)[0]
            if 1 <= n <= 300:
                p += 3+n; hits += 1; total += 1; continue
        elif b in (0x9b, 0x8e):
            n = struct.unpack_from("<H", d, p+1)[0]
            if 1 <= n <= 300:
                p += 3+n+2; hits += 1; total += 1; continue
        elif b in AS2_STARTERS:
            p += 1; total += 1; continue
        break
    return hits >= 3 and total >= 5


def safe(s):
    s = s.replace("\\", "/")
    s = re.sub(r'[<>:"|?*\x00-\x1f]', "_", s)
    return s.strip("/").strip(".") or "unnamed"


# ============================================================ extract
def cmd_extract(pac="res.pac", out="res_extracted_v2"):
    if not os.path.exists(pac):
        print(f"{pac} がありません"); return
    print(f"[extract] {pac} -> {out}/")
    os.makedirs(out, exist_ok=True)
    blocks = scan_blocks(pac)
    print(f"  {len(blocks)} 個の zlib ブロック")

    # .scb 目次を探す
    scb_names = []
    with open(pac, "rb") as f:
        for i, (off, comp, dec, head) in enumerate(blocks):
            if dec > 32_000_000: continue
            f.seek(off)
            try:
                d = zlib.decompress(f.read(comp))
            except Exception:
                continue
            if d.count(b".scb") < 5: continue
            names = [m.decode("latin1") for m in
                     re.findall(rb"res/script/[A-Za-z0-9_/]+\.scb", d)]
            if len(names) >= 10:
                scb_names = names
                print(f"  .scb 目次: ブロック {i} ({len(names)} 件)")
                break

    cats = ["texture","audio","font","json","as2","voxel","master",
            "image","archive","text","script","bin"]
    for c in cats:
        os.makedirs(os.path.join(out, c), exist_ok=True)

    manifest = []
    scb_map  = []
    pending = None
    scb_i = 0

    with open(pac, "rb") as f:
        for i, (off, comp, dec, head) in enumerate(blocks):
            f.seek(off)
            try:
                d = zlib.decompress(f.read(comp))
            except Exception:
                continue

            name = extract_name(d)
            if name and dec < 8192:
                pending = name
                manifest.append(dict(i=i, off=off, comp=comp, dec=dec,
                                     kind="name", name=name))
                continue

            kind, ext = guess_kind(d)

            if kind == "as2":
                base = f"{i:05d}_{off:08x}.scb"
                logical = scb_names[scb_i] if scb_i < len(scb_names) else ""
                if scb_i < len(scb_names): scb_i += 1
                scb_map.append((base, logical))
                save_name = base
                logical_name = logical or base
            else:
                if name:
                    save_name = safe(name)
                    if not os.path.splitext(save_name)[1]:
                        save_name += "." + ext
                else:
                    save_name = f"{i:05d}_{off:08x}.{ext}"
                logical_name = save_name

            pending = None
            path = os.path.join(out, kind, save_name)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            root, e = os.path.splitext(path)
            k, p2 = 1, path
            while os.path.exists(p2):
                p2 = f"{root}_{k}{e}"; k += 1
            with open(p2, "wb") as g:
                g.write(d)
            manifest.append(dict(i=i, off=off, comp=comp, dec=dec,
                                 kind=kind, name=logical_name,
                                 path=os.path.relpath(p2, out)))

    # マニフェスト
    with open(os.path.join(out, "_manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=1, ensure_ascii=False)

    # .scb 対応表
    map_path = os.path.join(out, "as2", "_scb_map.txt")
    with open(map_path, "w", encoding="utf-8") as f:
        f.write("# block_file\tlogical_name\n")
        for bn, lg in scb_map:
            f.write(f"{bn}\t{lg}\n")
    print(f"  .scb 対応表: {map_path} ({len(scb_map)} 件)")

    c = Counter(m["kind"] for m in manifest)
    print("  内訳:")
    for k, v in c.most_common():
        print(f"    {v:5d}  {k}")
    print(f"  -> {out}/")


# ============================================================ AS2 逆アセンブラ
def _decode_push(body):
    if not body: return "?", ""
    t = body[0]
    if t == 0x00:
        return "str", '"' + body[1:].rstrip(b"\0").decode("utf-8","replace") + '"'
    if t == 0x02: return "null", ""
    if t == 0x03: return "undefined", ""
    if t == 0x04: return "reg", str(body[1]) if len(body)>1 else "?"
    if t == 0x05: return "bool", ("true" if body[1] else "false") if len(body)>1 else "?"
    if t == 0x07:
        return "int", str(struct.unpack_from("<i", body, 1)[0]) if len(body)>=5 else "?"
    if t == 0x08: return "const8", str(body[1]) if len(body)>1 else "?"
    if t == 0x09:
        return "const16", str(struct.unpack_from("<H", body, 1)[0]) if len(body)>=3 else "?"
    if t == 0x01:
        return "float", str(struct.unpack_from("<f", body, 1)[0]) if len(body)>=5 else "?"
    if t == 0x06:
        return "double", str(struct.unpack_from("<d", body, 1)[0]) if len(body)>=9 else "?"
    return f"type=0x{t:02x}", body[:8].hex(" ")


def _disasm(d, indent=0):
    rows, p = [], 0
    ind = "    " * indent
    while p < len(d):
        start, b = p, d[p]
        if b == 0x96:
            if p+3 > len(d): break
            n = struct.unpack_from("<H", d, p+1)[0]
            if p+3+n > len(d): break
            tname, val = _decode_push(d[p+3:p+3+n])
            if tname == "str":
                rows.append((start, 3+n, f'{ind}Push {val}'))
            elif tname in ("null","undefined"):
                rows.append((start, 3+n, f'{ind}Push {tname}'))
            else:
                rows.append((start, 3+n, f'{ind}Push {tname} {val}'))
            p += 3+n; continue

        if b in (0x9b, 0x8e):
            if p+3 > len(d): break
            nl = struct.unpack_from("<H", d, p+1)[0]
            name = d[p+3:p+3+nl].rstrip(b"\0").decode("utf-8","replace")
            q = p+3+nl
            if q+8 > len(d): break
            argc = struct.unpack_from("<H", d, q)[0]
            regc = struct.unpack_from("<H", d, q+2)[0]
            q += 4
            blen = struct.unpack_from("<H", d, q)[0]
            body = d[q+2:q+2+blen]
            tag = "function" if b == 0x9b else "function2"
            rows.append((start, 3+nl+4+2+blen,
                         f'{ind}{tag} {name}({argc} args, {regc} regs) {{'))
            for sub in _disasm(body, indent+1):
                rows.append(sub)
            rows.append((q+2+blen, 0, f'{ind}}}'))
            p = q+2+blen; continue

        if b == 0x94:
            if p+3 > len(d): break
            blen = struct.unpack_from("<H", d, p+1)[0]
            rows.append((start, 3+blen, f'{ind}With ({blen}B)'))
            p += 3+blen; continue

        if b in (0x99, 0x9d):
            if p+3 > len(d): break
            off = struct.unpack_from("<h", d, p+1)[0]
            tgt = p+3+off
            nm = "Jump" if b == 0x99 else "If"
            rows.append((start, 3, f'{ind}{nm}  -> L{tgt:04x}'))
            p += 3; continue

        if b in (0x81,0x83,0x8B,0x8C,0x8D,0x8F,0x9E,0x9F):
            e = d.find(b"\0", p+1)
            if e < 0: e = len(d)
            s = d[p+1:e].decode("utf-8","replace")
            rows.append((start, e+1-p, f'{ind}<0x{b:02x}> "{s}"'))
            p = e+1; continue

        if b == 0x9A:
            if p+2 > len(d): break
            rows.append((start, 2, f'{ind}GetURL2 flags=0x{d[p+1]:02x}'))
            p += 2; continue

        if b in AS2_OPS:
            rows.append((start, 1, f'{ind}{AS2_OPS[b]}'))
            p += 1; continue

        rows.append((start, 1, f'{ind}<unk 0x{b:02x}>'))
        p += 1
    return rows


def _format(rows):
    labels = set()
    for off, sz, txt in rows:
        if "-> L" in txt:
            try:
                labels.add(int(txt.split("-> L")[1].split()[0], 16))
            except ValueError:
                pass
    out = []
    for off, sz, txt in rows:
        if off in labels:
            out.append(f"L{off:04x}:")
        out.append(f"  {off:06x}  {txt}")
    return "\n".join(out)


def _lookup_logical(scb_path, map_path):
    """_scb_map.txt から論理名を引く"""
    if not os.path.exists(map_path):
        return ""
    bn = os.path.basename(scb_path)
    try:
        with open(map_path, encoding="utf-8") as f:
            for line in f:
                if line.startswith("#"): continue
                p = line.rstrip("\n").split("\t")
                if len(p) == 2 and p[0] == bn:
                    return p[1]
    except Exception:
        pass
    return ""


def cmd_disasm(src, outdir="as2_disasm"):
    os.makedirs(outdir, exist_ok=True)
    if os.path.isfile(src):
        files = [src]
    elif os.path.isdir(src):
        files = []
        for root, _, fs in os.walk(src):
            for fn in fs:
                if fn.endswith(".scb"):
                    files.append(os.path.join(root, fn))
    else:
        print(f"{src} がありません"); return

    # 対応表の場所 (src が dir ならその直下、file なら親)
    if os.path.isdir(src):
        map_path = os.path.join(src, "_scb_map.txt")
    else:
        map_path = os.path.join(os.path.dirname(src), "_scb_map.txt")

    n_ok = 0
    for path in sorted(files):
        try:
            with open(path, "rb") as f:
                d = f.read()
        except Exception:
            continue
        if not is_as2(d):
            continue
        rows = _disasm(d)
        if not rows: continue
        name = os.path.splitext(os.path.basename(path))[0] + ".txt"
        logical = _lookup_logical(path, map_path)
        with open(os.path.join(outdir, name), "w", encoding="utf-8") as g:
            if logical:
                g.write(f"// {logical}\n")
            g.write(f"// block: {os.path.basename(path)}\n\n")
            g.write(_format(rows) + "\n")
        n_ok += 1
        print(f"  {name}  ({len(d)}B, {len(rows)} 命令)  {logical}")
    print(f"-> {outdir}/  ({n_ok} ファイル)")


# ============================================================ repack
def cmd_repack(src, pac="res.pac"):
    print(f"[repack] {src} -> {pac}")
    if not os.path.exists(src): print(f"{src} がありません"); return
    if not os.path.exists(pac): print(f"{pac} がありません"); return

    bn = os.path.basename(src)
    m = re.match(r"(\d+)_([0-9a-fA-F]+)", bn)
    if m:
        off = int(m.group(2), 16)
    else:
        # マニフェストから探す
        mf = os.path.normpath(os.path.join(os.path.dirname(src), "..", "_manifest.json"))
        if not os.path.exists(mf):
            print(f"  エラー: {bn} から位置を取れません")
            print("  extract が付けた 'NNNNN_XXXXXXXX.bin' を使ってください")
            return
        with open(mf, encoding="utf-8") as f:
            manifest = json.load(f)
        rel = os.path.relpath(src, os.path.dirname(mf))
        entry = next((x for x in manifest if x.get("path") == rel), None)
        if not entry:
            print(f"  エラー: manifest に {rel} がありません"); return
        off = entry["off"]

    with open(src, "rb") as f:
        new_data = f.read()

    with open(pac, "rb") as f:
        f.seek(off - 8)
        orig_dec = struct.unpack("<Q", f.read(8))[0]
        f.seek(off)
        d = zlib.decompressobj(); got = 0
        while True:
            chunk = f.read(1 << 18)
            if not chunk: break
            d.decompress(chunk); got += len(chunk)
            if d.eof:
                got -= len(d.unused_data); break

    print(f"  @0x{off:x}  元展開 {orig_dec}B / 元圧縮 {got}B / 新 {len(new_data)}B")
    z = zlib.compress(new_data, 9)
    print(f"  新圧縮 {len(z)}B")

    page_end = ((off - HDR) // PAGE + 1) * PAGE + HDR
    room = page_end - off
    if len(z) > room:
        print(f"  エラー: ページに収まりません ({len(z)} > {room})")
        return

    bak = pac + ".repack.bak"
    if not os.path.exists(bak):
        shutil.copy2(pac, bak)
        print(f"  バックアップ: {bak}")

    with open(pac, "r+b") as f:
        f.seek(off - 8)
        f.write(struct.pack("<Q", len(new_data)))
        f.write(z)
        if len(z) < got:
            f.write(b"\0" * (got - len(z)))
    print("  書き込み完了")


# ============================================================ find / list
def _load_map(out="res_extracted_v2"):
    p = os.path.join(out, "as2", "_scb_map.txt")
    rows = []
    if not os.path.exists(p):
        return rows
    with open(p, encoding="utf-8") as f:
        for line in f:
            if line.startswith("#"): continue
            parts = line.rstrip("\n").split("\t")
            if len(parts) == 2:
                rows.append(tuple(parts))
    return rows


def cmd_find(query, out="res_extracted_v2"):
    rows = _load_map(out)
    if not rows:
        print(f"{out}/as2/_scb_map.txt がありません。先に extract を実行してください")
        return
    q = query.lower()
    hits = [(bn, lg) for bn, lg in rows if q in bn.lower() or q in lg.lower()]
    print(f"{len(hits)} 件ヒット:")
    for bn, lg in hits:
        print(f"  {bn}  <-  {lg}")


def cmd_list(out="res_extracted_v2"):
    rows = _load_map(out)
    if not rows:
        print(f"{out}/as2/_scb_map.txt がありません。先に extract を実行してください")
        return
    print(f"{'#':>3}  {'block_file':<26}  logical_name")
    print("-" * 90)
    for i, (bn, lg) in enumerate(rows):
        print(f"{i:3d}  {bn:<26}  {lg}")


# ============================================================ main
def main():
    if len(sys.argv) < 2:
        print(__doc__); return
    cmd = sys.argv[1]
    args = sys.argv[2:]
    if cmd == "extract":
        cmd_extract(*(args or ["res.pac", "res_extracted_v2"]))
    elif cmd == "disasm":
        if not args:
            print("使い方: ccx.py disasm <scb|dir> [outdir]"); return
        cmd_disasm(*args)
    elif cmd == "repack":
        if not args:
            print("使い方: ccx.py repack <file> [res.pac]"); return
        cmd_repack(*args)
    elif cmd == "find":
        if not args:
            print("使い方: ccx.py find <名前の一部> [outdir]"); return
        cmd_find(*args)
    elif cmd == "list":
        cmd_list(*(args or ["res_extracted_v2"]))
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
