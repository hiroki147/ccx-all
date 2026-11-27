#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""as2 ディレクトリでも bin ディレクトリでも、AS2 バイトコードを全部逆アセンブル"""
import os, sys, struct, glob

OPS = {
    0x04: "NextFrame", 0x05: "PrevFrame", 0x06: "Play", 0x07: "Stop",
    0x08: "ToggleQuality", 0x09: "StopSounds",
    0x0A: "Add", 0x0B: "Subtract", 0x0C: "Multiply", 0x0D: "Divide",
    0x0E: "Equals", 0x0F: "Less", 0x10: "And", 0x11: "Or", 0x12: "Not",
    0x13: "StringEquals", 0x14: "StringLength", 0x15: "StringExtract",
    0x17: "Pop", 0x18: "ToInteger", 0x1A: "ToString", 0x1B: "ToNumber",
    0x1C: "GetVariable", 0x1D: "SetVariable",
    0x20: "SetTarget2", 0x21: "StringAdd",
    0x22: "GetProperty", 0x23: "SetProperty",
    0x24: "CloneSprite", 0x25: "RemoveSprite",
    0x26: "Trace", 0x27: "StartDrag", 0x28: "EndDrag",
    0x29: "StringLess", 0x30: "RandomNumber",
    0x31: "MBStringLength", 0x32: "CharToAscii", 0x33: "AsciiToChar",
    0x34: "GetTime", 0x35: "MBStringExtract",
    0x36: "MBCharToAscii", 0x37: "MBAsciiToChar",
    0x3A: "Return", 0x3D: "CallFunction", 0x3E: "Return2", 0x3F: "Modulo",
    0x40: "NewObject", 0x41: "DefineLocal2",
    0x42: "InitArray", 0x43: "InitObject",
    0x44: "TypeOf", 0x45: "TargetPath", 0x46: "Enumerate",
    0x47: "Add2", 0x48: "Less2", 0x49: "Equals2",
    0x4A: "ToNumber2", 0x4B: "ToString2",
    0x4C: "PushDuplicate", 0x4D: "StackSwap",
    0x4E: "GetMember", 0x4F: "SetMember",
    0x50: "Increment", 0x51: "Decrement",
    0x52: "CallMethod", 0x53: "NewMethod",
    0x54: "InstanceOf", 0x55: "Enumerate2",
    0x60: "BitAnd", 0x61: "BitOr", 0x62: "BitXor",
    0x63: "BitLShift", 0x64: "BitRShift", 0x65: "BitURShift",
    0x66: "StrictEquals", 0x67: "Greater", 0x68: "StringGreater",
    0x69: "Extends",
    0xF6: "End", 0xF7: "Nop",
}

AS2_STARTERS = {0x88, 0x96, 0x9b, 0x8e, 0x3e, 0x52, 0x1c, 0x1d, 0x4e, 0x4f,
                0x99, 0x9d, 0x3a, 0x17, 0x60, 0x49, 0x12, 0x47, 0x42, 0x43}


def decode_push(body):
    if not body:
        return "?", ""
    t = body[0]
    if t == 0x00:
        s = body[1:].rstrip(b"\0").decode("utf-8", "replace")
        return "str", f'"{s}"'
    if t == 0x02: return "null", ""
    if t == 0x03: return "undefined", ""
    if t == 0x04: return "reg", str(body[1]) if len(body) > 1 else "?"
    if t == 0x05: return "bool", ("true" if body[1] else "false") if len(body) > 1 else "?"
    if t == 0x07:
        return "int", str(struct.unpack_from("<i", body, 1)[0]) if len(body) >= 5 else "?"
    if t == 0x08: return "const8", str(body[1]) if len(body) > 1 else "?"
    if t == 0x09:
        return "const16", str(struct.unpack_from("<H", body, 1)[0]) if len(body) >= 3 else "?"
    if t == 0x01:
        return "float", str(struct.unpack_from("<f", body, 1)[0]) if len(body) >= 5 else "?"
    if t == 0x06:
        return "double", str(struct.unpack_from("<d", body, 1)[0]) if len(body) >= 9 else "?"
    return f"type=0x{t:02x}", body[:8].hex(" ")


def read_nulstr(d, p):
    e = d.find(b"\0", p)
    if e < 0: e = len(d)
    return d[p:e].decode("utf-8", "replace"), e + 1


def disasm_stream(d, indent=0):
    rows, p = [], 0
    ind = "    " * indent
    while p < len(d):
        start, b = p, d[p]

        if b == 0x96:
            if p + 3 > len(d): break
            n = struct.unpack_from("<H", d, p + 1)[0]
            if p + 3 + n > len(d): break
            body = d[p + 3:p + 3 + n]
            tname, val = decode_push(body)
            if tname == "str":
                rows.append((start, 3 + n, f'{ind}Push {val}'))
            elif tname in ("null", "undefined"):
                rows.append((start, 3 + n, f'{ind}Push {tname}'))
            else:
                rows.append((start, 3 + n, f'{ind}Push {tname} {val}'))
            p += 3 + n
            continue

        if b in (0x9b, 0x8e):
            if p + 3 > len(d): break
            nl = struct.unpack_from("<H", d, p + 1)[0]
            name = d[p + 3:p + 3 + nl].rstrip(b"\0").decode("utf-8", "replace")
            q = p + 3 + nl
            if q + 8 > len(d): break
            argc = struct.unpack_from("<H", d, q)[0]
            regc = struct.unpack_from("<H", d, q + 2)[0]
            q += 4
            blen = struct.unpack_from("<H", d, q)[0]
            body = d[q + 2:q + 2 + blen]
            tag = "function" if b == 0x9b else "function2"
            rows.append((start, 3 + nl + 4 + 2 + blen,
                         f'{ind}{tag} {name}({argc} args, {regc} regs) {{'))
            for sub in disasm_stream(body, indent=indent + 1):
                rows.append(sub)
            rows.append((q + 2 + blen, 0, f'{ind}}}'))
            p = q + 2 + blen
            continue

        if b == 0x94:
            if p + 3 > len(d): break
            blen = struct.unpack_from("<H", d, p + 1)[0]
            rows.append((start, 3 + blen, f'{ind}With (body {blen}B)'))
            p += 3 + blen
            continue

        if b in (0x99, 0x9d):
            if p + 3 > len(d): break
            off = struct.unpack_from("<h", d, p + 1)[0]
            tgt = p + 3 + off
            nm = "Jump" if b == 0x99 else "If"
            rows.append((start, 3, f'{ind}{nm}  -> L{tgt:04x}'))
            p += 3
            continue

        if b in (0x81, 0x83, 0x8B, 0x8C, 0x8D, 0x8F, 0x9E, 0x9F):
            s, np_ = read_nulstr(d, p + 1)
            rows.append((start, np_ - p, f'{ind}<0x{b:02x}> "{s}"'))
            p = np_
            continue

        if b == 0x9A:
            if p + 2 > len(d): break
            rows.append((start, 2, f'{ind}GetURL2 (flags=0x{d[p+1]:02x})'))
            p += 2
            continue

        if b in OPS:
            rows.append((start, 1, f'{ind}{OPS[b]}'))
            p += 1
            continue

        rows.append((start, 1, f'{ind}<unk 0x{b:02x}>'))
        p += 1
    return rows


def format_disasm(rows):
    labels = set()
    for off, sz, txt in rows:
        if "-> L" in txt:
            try:
                tgt = int(txt.split("-> L")[1].split()[0], 16)
                labels.add(tgt)
            except ValueError:
                pass
    out = []
    for off, sz, txt in rows:
        if off in labels:
            out.append(f"L{off:04x}:")
        out.append(f"  {off:06x}  {txt}")
    return "\n".join(out)


def is_as2(d):
    if len(d) < 16: return False
    if all(32 <= b < 127 for b in d[:4]): return False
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


def main():
    # 探す場所: res_extracted_v2 全体、なければ as2_only、なければ res_extracted
    search_dirs = ["res_extracted_v2", "as2_only", "as2_blocks", "res_extracted"]
    src = sys.argv[1] if len(sys.argv) > 1 else None
    outdir = "as2_disasm_v2"
    os.makedirs(outdir, exist_ok=True)

    candidates = []
    if src and os.path.isfile(src):
        candidates = [src]
    elif src and os.path.isdir(src):
        for root, _, files in os.walk(src):
            for fn in files:
                candidates.append(os.path.join(root, fn))
    else:
        for d in search_dirs:
            if not os.path.isdir(d): continue
            for root, _, files in os.walk(d):
                for fn in files:
                    candidates.append(os.path.join(root, fn))

    print(f"候補ファイル数: {len(candidates)}")

    n_ok = 0
    for path in candidates:
        try:
            with open(path, "rb") as f:
                d = f.read()
        except Exception:
            continue
        if not is_as2(d):
            continue
        rows = disasm_stream(d)
        if not rows:
            continue
        text = format_disasm(rows)
        # ファイル名はパスを平坦化
        base = os.path.basename(path)
        if not base.endswith(".scb"):
            base = os.path.splitext(base)[0] + ".scb"
        out_name = os.path.splitext(base)[0] + ".txt"
        with open(os.path.join(outdir, out_name), "w", encoding="utf-8") as g:
            g.write(text + "\n")
        n_ok += 1

    print(f"逆アセンブル完了: {n_ok} ファイル -> {outdir}/")


if __name__ == "__main__":
    main()
