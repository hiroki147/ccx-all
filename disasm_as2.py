#!/usr/bin/env python3
"""AS2 バイトコード逆アセンブラ (Cube Creator X 独自 VM 版)"""
import os, sys, struct

# 標準 AS2 opcode
OPS = {
    0x04: ("NextFrame", 0), 0x05: ("PrevFrame", 0), 0x06: ("Play", 0),
    0x07: ("Stop", 0), 0x08: ("ToggleQuality", 0), 0x09: ("StopSounds", 0),
    0x0A: ("Add", 0), 0x0B: ("Subtract", 0), 0x0C: ("Multiply", 0),
    0x0D: ("Divide", 0), 0x0E: ("Equals", 0), 0x0F: ("Less", 0),
    0x10: ("And", 0), 0x11: ("Or", 0), 0x12: ("Not", 0),
    0x13: ("StringEquals", 0), 0x14: ("StringLength", 0), 0x15: ("StringExtract", 0),
    0x17: ("Pop", 0), 0x18: ("ToInteger", 0), 0x1A: ("ToString", 0),
    0x1B: ("ToNumber", 0), 0x1C: ("GetVariable", 0), 0x1D: ("SetVariable", 0),
    0x20: ("SetTarget2", 0), 0x21: ("StringAdd", 0), 0x22: ("GetProperty", 0),
    0x23: ("SetProperty", 0), 0x24: ("CloneSprite", 0), 0x25: ("RemoveSprite", 0),
    0x26: ("Trace", 0), 0x27: ("StartDrag", 0), 0x28: ("EndDrag", 0),
    0x29: ("StringLess", 0), 0x30: ("RandomNumber", 0), 0x31: ("MBStringLength", 0),
    0x32: ("CharToAscii", 0), 0x33: ("AsciiToChar", 0), 0x34: ("GetTime", 0),
    0x35: ("MBStringExtract", 0), 0x36: ("MBCharToAscii", 0), 0x37: ("MBAsciiToChar", 0),
    0x3A: ("Return", 0),
    0x3D: ("CallFunction", 0), 0x3E: ("Return2", 0), 0x3F: ("Modulo", 0),
    0x40: ("NewObject", 0), 0x41: ("DefineLocal2", 0),
    0x42: ("InitArray", 0), 0x43: ("InitObject", 0), 0x44: ("TypeOf", 0),
    0x45: ("TargetPath", 0), 0x46: ("Enumerate", 0), 0x47: ("Add2", 0),
    0x48: ("Less2", 0), 0x49: ("Equals2", 0), 0x4A: ("ToNumber2", 0),
    0x4B: ("ToString2", 0), 0x4C: ("PushDuplicate", 0), 0x4D: ("StackSwap", 0),
    0x4E: ("GetMember", 0), 0x4F: ("SetMember", 0), 0x50: ("Increment", 0),
    0x51: ("Decrement", 0), 0x52: ("CallMethod", 0), 0x53: ("NewMethod", 0),
    0x54: ("InstanceOf", 0), 0x55: ("Enumerate2", 0),
    0x60: ("BitAnd", 0), 0x61: ("BitOr", 0), 0x62: ("BitXor", 0),
    0x63: ("BitLShift", 0), 0x64: ("BitRShift", 0), 0x65: ("BitURShift", 0),
    0x66: ("StrictEquals", 0), 0x67: ("Greater", 0), 0x68: ("StringGreater", 0),
    0x69: ("Extends", 0),
}

def read_string(d, p):
    """NUL 終端文字列を読む"""
    end = d.find(b"\0", p)
    if end < 0:
        end = len(d)
    return d[p:end].decode("utf-8", "replace"), end + 1

def disasm(d, base=0):
    out, p = [], 0
    while p < len(d):
        start = p
        b = d[p]

        # Push (0x96) 独自形式
        if b == 0x96:
            if p + 3 > len(d):
                out.append((start, f"<short>"))
                break
            n = struct.unpack_from("<H", d, p + 1)[0]
            body = d[p + 3:p + 3 + n]
            if len(body) < 1:
                out.append((start, f"Push len={n} (truncated)"))
                p += 3 + n
                continue
            t = body[0]
            if t == 0x00:
                s = body[1:].rstrip(b"\0").decode("utf-8", "replace")
                out.append((start, f'Push  str "{s}"'))
            elif t == 0x02:
                out.append((start, "Push  null"))
            elif t == 0x03:
                out.append((start, "Push  undefined"))
            elif t == 0x04:
                out.append((start, f"Push  reg {body[1]}"))
            elif t == 0x05:
                v = "true" if body[1] else "false"
                out.append((start, f"Push  bool {v}"))
            elif t == 0x07:
                v = struct.unpack_from("<i", body, 1)[0]
                out.append((start, f"Push  int {v}"))
            elif t == 0x08:
                out.append((start, f"Push  const8 {body[1]}"))
            else:
                hexbody = body[:16].hex(" ")
                out.append((start, f"Push  type=0x{t:02x} body={hexbody}"))
            p += 3 + n
            continue

        # DefineFunction (0x9b)
        if b == 0x9b:
            if p + 3 > len(d):
                break
            nl = struct.unpack_from("<H", d, p + 1)[0]
            name = d[p + 3:p + 3 + nl].rstrip(b"\0").decode("utf-8", "replace")
            q = p + 3 + nl
            if q + 4 > len(d):
                break
            argc = struct.unpack_from("<H", d, q)[0]
            regc = struct.unpack_from("<H", d, q + 2)[0]
            q += 4
            if q + 2 > len(d):
                break
            blen = struct.unpack_from("<H", d, q)[0]
            body = d[q + 2:q + 2 + blen]
            out.append((start, f'DefineFunction "{name}" args={argc} regs={regc} body={blen}B'))
            # 再帰して関数本体も出す
            for sub in disasm(body):
                out.append((sub[0], "    " + sub[1]))
            p = q + 2 + blen
            continue

        # DefineFunction2 (0x8e)
        if b == 0x8e:
            if p + 3 > len(d):
                break
            nl = struct.unpack_from("<H", d, p + 1)[0]
            name = d[p + 3:p + 3 + nl].rstrip(b"\0").decode("utf-8", "replace")
            q = p + 3 + nl
            if q + 4 > len(d):
                break
            argc = struct.unpack_from("<H", d, q)[0]
            regc = struct.unpack_from("<H", d, q + 2)[0]
            q += 4
            if q + 2 > len(d):
                break
            blen = struct.unpack_from("<H", d, q)[0]
            body = d[q + 2:q + 2 + blen]
            out.append((start, f'DefineFunction2 "{name}" args={argc} regs={regc} body={blen}B'))
            for sub in disasm(body):
                out.append((sub[0], "    " + sub[1]))
            p = q + 2 + blen
            continue

        # If / Jump は 2 バイトオフセット付き
        if b in (0x99, 0x9d):
            if p + 3 > len(d):
                break
            off = struct.unpack_from("<h", d, p + 1)[0]
            name = "Jump" if b == 0x99 else "If"
            out.append((start, f"{name}  -> +{off}"))
            p += 3
            continue

        # GetURL / SetTarget / GotoLabel など文字列引数あり
        if b in (0x81, 0x83, 0x8B, 0x8C, 0x8D, 0x94, 0x8F, 0x9E, 0x9F):
            # 多くは u16 長さ or NUL 文字列。簡易的に読む
            s, np_ = read_string(d, p + 1)
            out.append((start, f"<op 0x{b:02x}> \"{s}\""))
            p = np_
            continue

        # 標準 opcode (引数なし)
        if b in OPS:
            name, _ = OPS[b]
            out.append((start, name))
            p += 1
            continue

        # GetURL2 などの 1 バイト引数
        if b in (0x9A, 0x87, 0x9E):
            out.append((start, f"<op 0x{b:02x}> arg=0x{d[p+1]:02x}" if p + 1 < len(d) else f"<op 0x{b:02x}>"))
            p += 2
            continue

        # 不明
        out.append((start, f"<unk 0x{b:02x}>"))
        p += 1

    return out

def main():
    src = sys.argv[1] if len(sys.argv) > 1 else "as2_only"
    if os.path.isfile(src):
        files = [src]
    else:
        files = sorted(os.path.join(src, f) for f in os.listdir(src) if f.endswith(".scb"))

    outdir = "as2_disasm"
    os.makedirs(outdir, exist_ok=True)

    for path in files:
        with open(path, "rb") as f:
            d = f.read()
        name = os.path.basename(path).replace(".scb", ".txt")
        out = os.path.join(outdir, name)
        rows = disasm(d)
        with open(out, "w", encoding="utf-8") as g:
            for off, line in rows:
                g.write(f"{off:06x}  {line}\n")
        print(f"{name}: {len(rows)} 命令")

if __name__ == "__main__":
    main()
