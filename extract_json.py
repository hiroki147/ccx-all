#!/usr/bin/env python3
import os, json
SRC = "res_extracted"
OUT = "json_out"
os.makedirs(OUT, exist_ok=True)
for fn in sorted(os.listdir(SRC)):
    if not fn.endswith(".bin"): continue
    p = os.path.join(SRC, fn)
    with open(p, "rb") as f:
        d = f.read()
    if not d.lstrip().startswith(b"{"):
        continue
    try:
        j = json.loads(d.decode("utf-8"))
    except Exception as e:
        print(f"[skip] {fn}: {e}")
        continue
    with open(os.path.join(OUT, fn.replace(".bin", ".json")), "w", encoding="utf-8") as g:
        json.dump(j, g, indent=1, ensure_ascii=False)
    print(f"[ok] {fn} -> {fn.replace('.bin','.json')}  top_keys={list(j)[:5]}")
