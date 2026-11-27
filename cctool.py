import csv, os, re, shutil, struct, sys, zlib

PAC, ORIG, BLOCK = "res.pac", "res.pac.orig", 77
ALLOW_GROW = False  # True: 元の圧縮サイズを超えてもページ余白まで書く(未検証)
IDENT = re.compile(rb"[A-Za-z_][A-Za-z0-9_]*")


def load_block():
    rows = list(csv.DictReader(open("blocks.csv")))
    off, comp = int(rows[BLOCK]["offset"]), int(rows[BLOCK]["comp"])
    room = int(rows[BLOCK + 1]["offset"]) - 0x30 - off
    with open(ORIG if os.path.exists(ORIG) else PAC, "rb") as f:
        f.seek(off)
        d = zlib.decompress(f.read(comp))
    return off, comp, room, d


def parse_header(d, pos):
    try:
        L = struct.unpack_from("<I", d, pos)[0]
        if not 3 <= L <= 64:
            return None
        name = d[pos + 4:pos + 4 + L]
        if not IDENT.fullmatch(name):
            return None
        p = pos + 4 + L
        nc = struct.unpack_from("<I", d, p)[0]
        p += 4
        if not 1 <= nc <= 128:
            return None
        cols = []
        for _ in range(nc):
            t, cl = struct.unpack_from("<II", d, p)
            p += 8
            if not 1 <= cl <= 64:
                return None
            cn = d[p:p + cl]
            if not IDENT.fullmatch(cn):
                return None
            p += cl
            cols.append((t, cn.decode()))
        nr = struct.unpack_from("<I", d, p)[0]
        return pos, name.decode(), cols, nr, p + 4
    except struct.error:
        return None


def find_heads(d):
    heads = []
    for m in re.finditer(rb"(?=[\x03-\x40]\x00\x00\x00[A-Za-z_])", d):
        h = parse_header(d, m.start())
        if h:
            heads.append(h)
    n = struct.unpack_from("<I", d, 0)[0]
    print("tables:", len(heads), "expected:", n)
    if len(heads) != n:
        sys.exit("表の数が合いません。中止します")
    return heads


def read_row(d, p, cols):
    v = []
    for t, _ in cols:
        if t == 1:
            v.append(struct.unpack_from("<i", d, p)[0]); p += 4
        elif t == 12:
            v.append(struct.unpack_from("<f", d, p)[0]); p += 4
        elif t == 61:
            v.append(d[p]); p += 1
        elif t == 22:
            n = struct.unpack_from("<I", d, p)[0]; p += 4
            v.append(d[p:p + n].decode("utf-8", "surrogateescape")); p += n
        elif t & 0xFFFF == 21:
            n = (t >> 16) + 1
            v.append(d[p:p + n].split(b"\0")[0].decode("utf-8", "surrogateescape")); p += n
        else:
            raise ValueError(f"unknown type {t}")
    return v, p + 4


def read_rows(d, start, end, cols, nr):
    p, rows = start, []
    for _ in range(nr):
        v, p = read_row(d, p, cols)
        rows.append(v)
    if p != end:
        raise ValueError(f"length mismatch {p - start} / {end - start}")
    return rows


def pack_row(cols, vals):
    o = b""
    for (t, c), x in zip(cols, vals):
        if t == 1:
            o += struct.pack("<i", int(x))
        elif t == 12:
            o += struct.pack("<f", float(x))
        elif t == 61:
            o += bytes([int(x)])
        else:
            b = str(x).encode("utf-8", "surrogateescape")
            if t == 22:
                o += struct.pack("<I", len(b)) + b
            else:
                n = (t >> 16) + 1
                if len(b) > n:
                    raise ValueError(f"{c}: 文字列が長すぎます({len(b)} > {n}バイト)")
                o += b.ljust(n, b"\0")
    return o + b"\0\0\0\0"


def conv(t, s):
    if t in (1, 61):
        return int(s)
    if t == 12:
        return float(s)
    return s


def read_tsv(path, cols):
    with open(path, newline="", encoding="utf-8", errors="surrogateescape") as f:
        r = csv.reader(f, delimiter="\t")
        if next(r) != [c for _, c in cols]:
            raise ValueError(path + ": 列名が変わっています")
        rows = []
        for row in r:
            if not row:
                continue
            if len(row) != len(cols):
                raise ValueError(f"{path}: 列数が違う行があります {row[:3]}")
            rows.append([conv(t, s) for (t, _), s in zip(cols, row)])
        return rows


def export():
    off, comp, room, d = load_block()
    heads = find_heads(d)
    os.makedirs("tables", exist_ok=True)
    ok = 0
    for k, (pos, name, cols, nr, start) in enumerate(heads):
        end = heads[k + 1][0] if k + 1 < len(heads) else len(d)
        try:
            rows = read_rows(d, start, end, cols, nr)
        except (struct.error, ValueError, IndexError) as e:
            print("skip:", name, e)
            continue
        with open(f"tables/{name}.tsv", "w", newline="", encoding="utf-8", errors="surrogateescape") as f:
            w = csv.writer(f, delimiter="\t", lineterminator="\n")
            w.writerow([c for _, c in cols])
            w.writerows(rows)
        ok += 1
    print("exported:", ok)


def build():
    off, comp, room, d = load_block()
    heads = find_heads(d)
    out, diffs, nchg = [d[:heads[0][0]]], [], 0
    for k, (pos, name, cols, nr, start) in enumerate(heads):
        end = heads[k + 1][0] if k + 1 < len(heads) else len(d)
        path = f"tables/{name}.tsv"
        if not os.path.exists(path):
            out.append(d[pos:end])
            continue
        old = read_rows(d, start, end, cols, nr)
        new = read_tsv(path, cols)
        if new == old:
            out.append(d[pos:end])
            continue
        nchg += 1
        if len(new) != len(old):
            diffs.append(f"{name}: 行数 {len(old)} -> {len(new)}")
        else:
            for i, (a, b) in enumerate(zip(old, new)):
                for (t, c), x, y in zip(cols, a, b):
                    if x != y:
                        diffs.append(f"{name} 行{i} {c}: {x!r} -> {y!r}")
        out.append(d[pos:start - 4] + struct.pack("<I", len(new)))
        out.append(b"".join(pack_row(cols, r) for r in new))
    if nchg == 0:
        print("変更がありません")
        return
    print("\n".join(diffs[:60]))
    if len(diffs) > 60:
        print(f"... 他 {len(diffs) - 60} 件")
    nd = b"".join(out)
    z = zlib.compress(nd, 9)
    base = len(zlib.compress(d, 9))
    limit = room if ALLOW_GROW else comp
    print(f"block {BLOCK}: {len(d)} -> {len(nd)} bytes / zlib 元={comp} 無変更で再圧縮={base} 今回={len(z)} 上限={limit}")
    if len(z) > limit:
        print("エラー: 圧縮後が上限を超えました。res.pacは変更していません")
        return
    if not os.path.exists(ORIG):
        shutil.copyfile(PAC, ORIG)
    assert os.path.getsize(PAC) == os.path.getsize(ORIG)
    shutil.copyfile(ORIG, PAC)
    with open(PAC, "r+b") as f:
        f.seek(off - 8)
        f.write(struct.pack("<Q", len(nd)))
        f.seek(off)
        f.write(z + b"\0" * max(comp - len(z), 0))
    print("done")


def restore():
    shutil.copyfile(ORIG, PAC)
    print("restored")


{"export": export, "build": build, "restore": restore}[sys.argv[1]]()
