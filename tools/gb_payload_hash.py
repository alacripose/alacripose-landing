#!/usr/bin/env python3
"""Hash the model/material payload of each cached GameBanana package.

Extracts the VPK from one package at a time, hashes its .vmdl_c/.vmat_c files,
then deletes the extraction, so peak disk use stays at a single VPK. The result
is what lets a Drive release be proven identical to a GameBanana one byte for
byte, which is the only way to match releases that ship geometry with no
materials (nothing else in them is comparable).

Usage: python3 tools/gb_payload_hash.py
Writes tools/gb_payload_hashes.json
"""
import hashlib
import io
import json
import os
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import vpk as vpkmod  # noqa: E402

PKGS = os.path.join(ROOT, "_gbpkg")
TMP = os.path.join(PKGS, "_one.vpk")
OUT = os.path.join(ROOT, "tools", "gb_payload_hashes.json")
PAYLOAD = (".vmdl_c", ".vmat_c")


def hashes_of(path):
    v = vpkmod.VPK(path)
    out = {}
    for item in v:
        name = item if isinstance(item, str) else str(item[0])
        if not name.endswith(PAYLOAD):
            continue
        try:
            data = v.get_file(name).read()
        except Exception:
            continue
        out[name] = [len(data), hashlib.sha256(data).hexdigest()[:16]]
    return out


def main():
    fp = json.load(io.open(os.path.join(ROOT, "tools", "gb_vpk_fingerprints.json"), encoding="utf-8"))
    results = {}
    if os.path.exists(OUT):
        results = json.load(io.open(OUT, encoding="utf-8"))
    for mod_id, v in fp.items():
        if mod_id in results:
            continue
        pkg = os.path.join(PKGS, f"{mod_id}_{v.get('file')}")
        if not os.path.exists(pkg):
            print(f"{mod_id}: package not cached, skipped")
            continue
        try:
            if zipfile.is_zipfile(pkg):
                z = zipfile.ZipFile(pkg)
                inner = [n for n in z.namelist() if n.lower().endswith(".vpk")]
                if not inner:
                    print(f"{mod_id}: no vpk inside"); continue
                if os.path.exists(TMP):
                    os.remove(TMP)
                with z.open(inner[0]) as s, open(TMP, "wb") as d:
                    while True:
                        chunk = s.read(1 << 22)
                        if not chunk:
                            break
                        d.write(chunk)
                results[mod_id] = hashes_of(TMP)
                os.remove(TMP)
            else:
                results[mod_id] = hashes_of(pkg)
            print(f"{mod_id}: {len(results[mod_id])} payload hash(es)  {v.get('name')}")
        except Exception as e:
            print(f"{mod_id}: {type(e).__name__}: {e}")
        json.dump(results, io.open(OUT, "w", encoding="utf-8"), indent=1)
    json.dump(results, io.open(OUT, "w", encoding="utf-8"), indent=1)
    print(f"\nwrote {OUT} with {len(results)} mods")


if __name__ == "__main__":
    main()
