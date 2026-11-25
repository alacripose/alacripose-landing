#!/usr/bin/env python3
"""Fingerprint GameBanana mods by VPK *content*.

Drive names are often arbitrary ("Limbus Company over Apollo" is GameBanana's
"Sancho Mod (Apollo)"), so matching on filenames misses duplicates. The VPK
inside each release carries the mod's real identity: its material and model
paths. This module downloads each GameBanana package, opens the VPK inside, and
records that listing so the two catalogues can be compared by content.

Usage:
  python3 tools/gb_intake.py --survey          # metadata + sizes only
  python3 tools/gb_intake.py --fetch [--limit N]
"""
import io
import json
import os
import re
import subprocess
import sys
import time
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
META = os.path.join(ROOT, "_gbmeta")
PKGS = os.path.join(ROOT, "_gbpkg")
OUT = os.path.join(ROOT, "tools", "gb_vpk_fingerprints.json")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"


def page(path):
    return os.path.join(ROOT, path)


def gb_ids():
    s = io.open(page("index.html"), encoding="utf-8").read()
    return sorted({int(x) for x in re.findall(r"gb:(\d+)", s)})


def meta(mod_id):
    os.makedirs(META, exist_ok=True)
    out = os.path.join(META, f"{mod_id}.json")
    if not os.path.exists(out):
        subprocess.run(
            ["curl", "-sS", "--max-time", "60", "-A", UA,
             f"https://gamebanana.com/apiv11/Mod/{mod_id}/ProfilePage", "-o", out],
            check=False,
        )
        time.sleep(0.4)
    try:
        return json.load(io.open(out, encoding="utf-8"))
    except Exception:
        return None


def survey():
    rows = []
    for i in gb_ids():
        d = meta(i)
        if not d:
            rows.append((i, "FETCH FAIL", "", 0, 0, 0))
            continue
        files = sorted((d.get("_aFiles") or []), key=lambda f: -(f.get("_nFilesize") or 0))
        big = files[0] if files else {}
        rows.append((i, d.get("_sName"), big.get("_sFile"), big.get("_nFilesize") or 0,
                     sum(f.get("_nFilesize") or 0 for f in files), len(files)))
    for i, n, f, sz, tot, cnt in rows:
        print(f"{i:>7}  {str(n)[:33]:33s} {str(f)[:33]:33s} {sz/1e6:6.1f}MB  pkg {tot/1e6:6.1f}MB  ({cnt} files)")
    print(f"\nTOTAL biggest-file bytes: {sum(r[3] for r in rows)/1e6:.1f} MB")
    return rows


sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    import vpk as vpkmod
except Exception:
    vpkmod = None


def listing(vpk_path):
    """Internal file listing of a VPK, or None."""
    if vpkmod is None:
        return None
    try:
        f = vpkmod.VPK(vpk_path)
        out = []
        # the module yields bare path strings, but older/newer layouts yield
        # (path, entry) tuples, so accept both rather than unpacking blindly
        for item in f:
            out.append(item if isinstance(item, str) else str(item[0]))
        return out
    except Exception:
        return None


def fingerprint(files):
    """The parts of a listing that identify the mod rather than the base game."""
    vmats = sorted({f for f in files if f.endswith(".vmat_c")})
    vmdls = sorted({f for f in files if f.endswith(".vmdl_c")})
    tex = sorted({re.sub(r"_[0-9a-f]{8}(?=\.vtex_c$)", "", f)
                  for f in files if f.endswith(".vtex_c")})
    return {"vtot": len(files), "vmats": vmats, "vmdls": vmdls, "tex": tex}


def fetch(limit=None):
    results = {}
    if os.path.exists(OUT):
        try:
            results = json.load(io.open(OUT, encoding="utf-8"))
        except Exception:
            results = {}
    os.makedirs(PKGS, exist_ok=True)
    ids = gb_ids()
    if limit:
        ids = ids[:limit]
    for i in ids:
        if str(i) in results:
            print(f"{i}: cached")
            continue
        d = meta(i)
        if not d:
            print(f"{i}: no metadata"); continue
        files = sorted((d.get("_aFiles") or []), key=lambda f: -(f.get("_nFilesize") or 0))
        if not files:
            print(f"{i}: no files"); continue
        big = files[0]
        url, name = big.get("_sDownloadUrl"), big.get("_sFile") or "pkg"
        size = big.get("_nFilesize") or 0
        pkg = os.path.join(PKGS, f"{i}_{name}")
        if not os.path.exists(pkg) or os.path.getsize(pkg) != size:
            r = subprocess.run(["curl", "-sSL", "--max-time", "600", "-A", UA, "-w", "%{http_code}",
                                url, "-o", pkg], capture_output=True, text=True)
            code = (r.stdout or "").strip()[-3:]
            print(f"{i}: downloaded {name} ({size/1e6:.1f}MB) HTTP {code}")
        files_list = None
        if zipfile.is_zipfile(pkg):
            try:
                z = zipfile.ZipFile(pkg)
                inner = [n for n in z.namelist() if n.lower().endswith(".vpk")]
                if inner:
                    tmp = os.path.join(PKGS, f"{i}.vpk")
                    with z.open(inner[0]) as src, open(tmp, "wb") as dst:
                        dst.write(src.read())
                    files_list = listing(tmp)
                    os.remove(tmp)
                else:
                    print(f"{i}: zip has no .vpk (has {z.namelist()[:3]})")
            except Exception as e:
                print(f"{i}: zip error {e}")
        elif pkg.lower().endswith(".vpk"):
            files_list = listing(pkg)
        else:
            print(f"{i}: unsupported container {os.path.basename(pkg)}")
        if files_list:
            fp = fingerprint(files_list)
            fp["name"] = d.get("_sName")
            fp["file"] = name
            results[str(i)] = fp
            print(f"    identity: {len(fp['vmats'])} vmats, {len(fp['tex'])} vtex, {fp['vtot']} entries")
        json.dump(results, io.open(OUT, "w", encoding="utf-8"), indent=1)
    print(f"\nwrote {OUT} with {len(results)} fingerprints")


if __name__ == "__main__":
    if "--survey" in sys.argv:
        survey()
    elif "--fetch" in sys.argv:
        lim = None
        for a in sys.argv:
            if a.startswith("--limit="):
                lim = int(a.split("=")[1])
        fetch(lim)
    else:
        print(__doc__)
