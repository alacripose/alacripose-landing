#!/usr/bin/env python3
"""Match Drive VPKs to GameBanana mods by VPK *content*, not filenames.

Drive names are frequently arbitrary ("limbus.vpk" is GameBanana's "Sancho Mod
(Apollo)"), so comparing names misses real duplicates. Both sides ship a VPK
whose internal listing names the materials, models and textures the mod
overrides, so the listing is the identity.

Reads  tools/vpk_scan_results.json     (Drive VPK listings)
       tools/gb_vpk_fingerprints.json  (GameBanana VPK listings)
Writes tools/drive_gb_matches.json
"""
import io
import json
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DRIVE = os.path.join(ROOT, "tools", "vpk_scan_results.json")
GB = os.path.join(ROOT, "tools", "gb_vpk_fingerprints.json")
OUT = os.path.join(ROOT, "tools", "drive_gb_matches.json")

HASH = re.compile(r"_[0-9a-f]{8}(?=\.vtex_c$)", re.I)


def fp_from_files(files):
    vmats = {os.path.basename(f) for f in files if f.endswith(".vmat_c")}
    vmdls = {f for f in files if f.endswith(".vmdl_c")}
    tex = {HASH.sub("", f) for f in files if f.endswith(".vtex_c")}
    return {"vmats": vmats, "vmdls": vmdls, "tex": tex}


def jaccard(a, b):
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def main():
    drive = json.load(io.open(DRIVE, encoding="utf-8"))
    gb = json.load(io.open(GB, encoding="utf-8"))

    gbfp = {}
    for k, v in gb.items():
        gbfp[k] = {
            "name": v.get("name"),
            "vmats": {os.path.basename(x) for x in v["vmats"]},
            "vmdls": set(v["vmdls"]),
            "tex": set(v["tex"]),
        }

    rows = []
    for d in drive:
        dfp = fp_from_files(d.get("files") or [])
        if not (dfp["vmats"] or dfp["tex"]):
            continue
        for k, g in gbfp.items():
            tj, vj = jaccard(dfp["tex"], g["tex"]), jaccard(dfp["vmats"], g["vmats"])
            same_model = bool(dfp["vmdls"] & g["vmdls"])
            # both the overridden textures and materials must line up
            if tj >= 0.5 and vj >= 0.5:
                rows.append({
                    "drive": d["file"], "gb": k, "gbName": g["name"],
                    "texJaccard": round(tj, 3), "vmatJaccard": round(vj, 3),
                    "sameModel": same_model,
                    "driveVmats": sorted(dfp["vmats"]), "gbVmats": sorted(g["vmats"]),
                })
    rows.sort(key=lambda r: -(r["texJaccard"] + r["vmatJaccard"]))
    json.dump(rows, io.open(OUT, "w", encoding="utf-8"), indent=1)

    print(f"{len(rows)} content match(es)\n")
    for r in rows:
        print(f"  drive {r['drive']}")
        print(f"     == GB {r['gb']}  {r['gbName']}")
        print(f"     tex {r['texJaccard']}  vmat {r['vmatJaccard']}  sameModel={r['sameModel']}")
        print(f"     {r['driveVmats']}")
    print(f"\nwrote {OUT}")
    # which Drive VPKs matched nothing at all?
    matched = {r["drive"] for r in rows}
    scanned = [d["file"] for d in drive if (d.get("files") or [])]
    print(f"drive VPKs with listings: {len(scanned)}   unmatched: {len(scanned)-len(matched)}")


if __name__ == "__main__":
    main()
