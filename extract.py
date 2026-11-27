import os
import re
import zlib

SRC = "res.pac"
BINWALK = "binwalk.txt"
OUTDIR = "extracted_zlib"

os.makedirs(OUTDIR, exist_ok=True)

# binwalk.txt から Zlib compressed data のオフセットを集める
offsets = []
for line in open(BINWALK, encoding="utf-8", errors="ignore"):
    if "Zlib compressed data" not in line:
        continue
    m = re.match(r"\s*(\d+)\s+(0x[0-9A-Fa-f]+)", line)
    if m:
        offsets.append(int(m.group(2), 16))

offsets = sorted(set(offsets))
print("zlib chunks:", len(offsets))

size = os.path.getsize(SRC)

with open(SRC, "rb") as f:
    for i, off in enumerate(offsets):
        # 次の zlib 開始位置までを切り出す。最後はファイル末尾まで。
        end = offsets[i + 1] if i + 1 < len(offsets) else size
        f.seek(off)
        chunk = f.read(end - off)

        d = zlib.decompressobj()
        try:
            out = d.decompress(chunk)
            out += d.flush()
            if not d.eof:
                raise ValueError("zlib stream not finished")
        except Exception as e:
            print(f"[skip] {i:04d} {off:#x}: {e}")
            continue

        name = f"{i:04d}_{off:08x}.bin"
        path = os.path.join(OUTDIR, name)
        with open(path, "wb") as g:
            g.write(out)

        print(f"[ok] {i:04d} {off:#x} -> {path} ({len(out)} bytes)")
