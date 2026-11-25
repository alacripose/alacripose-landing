#!/usr/bin/env python3
"""Find Drive releases that are the same mod as a GameBanana release.

Drive VPK names are frequently arbitrary ("limbus.vpk" is GameBanana's "Sancho
Mod (Apollo)"), so filenames cannot be trusted. Both releases ship a VPK, and
that VPK *is* the mod, so this compares content in three tiers:

  exact       a payload file (model/material) is byte-identical on both sides
  strong      the same materials are overridden and the texture sets line up
  model-only  both sides ship geometry only, so only the model path can be
              compared - reported as probable, never as certain
  title       nothing in the payload is comparable (post-processing packs ship
              no models or materials, and a repack moves every path), so the
              curated Drive name is matched against the GameBanana title. The
              weakest tier: tools/gb_precedence.py applies it only after the
              content passes above have failed to place the release.

A release that ships no materials at all is matched on its model and textures
rather than scored 0 on materials: two card-only builds of the same hero share
no .vmat_c files to compare, which is agreement, not a mismatch.

Reads   tools/vpk_scan_results.json     Drive VPK listings
        tools/gb_vpk_fingerprints.json  GameBanana VPK listings
        tools/drive_index.json          Drive file ids, for fetching
        tools/catalog.json              curated Drive names, for the title tier
        _gbpkg/                         cached GameBanana packages
Writes  tools/drive_gb_matches.json
"""
import hashlib
import io
import json
import os
import re
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from drive_vpk_scan import drive_download  # noqa: E402  (reuse the confirm flow)
import vpk as vpkmod  # noqa: E402

CACHE = os.path.join(os.environ["LOCALAPPDATA"], "Temp", "awa3d-vpks")
PKGS = os.path.join(ROOT, "_gbpkg")
HASH = re.compile(r"_[0-9a-f]{8}(?=\.vtex_c$)", re.I)
PAYLOAD = (".vmdl_c", ".vmat_c")


def listing(path):
    f = vpkmod.VPK(path)
    out = []
    for item in f:
        out.append(item if isinstance(item, str) else str(item[0]))
    return out


def payload_hashes(path, keep=PAYLOAD):
    """size + sha256 per payload file, so two copies can be compared exactly."""
    v = vpkmod.VPK(path)
    out = {}
    for name in listing(path):
        if not name.endswith(keep):
            continue
        try:
            data = v.get_file(name).read()
        except Exception:
            continue
        out[name] = [len(data), hashlib.sha256(data).hexdigest()[:16]]
    return out


def drive_path(name, file_id):
    dest = os.path.join(CACHE, name)
    if not (os.path.exists(dest) and os.path.getsize(dest) > 1000):
        os.makedirs(CACHE, exist_ok=True)
        status = drive_download(file_id, dest)
        if status not in ("ok", "cached", "zip"):
            return None, status
    return dest, "cached"


def gb_vpk_path(mod_id, pkg_name):
    """The VPK inside a cached GameBanana package."""
    if not pkg_name:
        return None
    pkg = os.path.join(PKGS, f"{mod_id}_{pkg_name}")
    if not os.path.exists(pkg):
        return None
    if pkg.lower().endswith(".vpk"):
        return pkg
    if not zipfile.is_zipfile(pkg):
        return None
    z = zipfile.ZipFile(pkg)
    inner = [n for n in z.namelist() if n.lower().endswith(".vpk")]
    if not inner:
        return None
    os.makedirs(os.path.join(PKGS, "_x"), exist_ok=True)
    tmp = os.path.join(PKGS, "_x", f"{mod_id}.vpk")
    if not os.path.exists(tmp):
        with z.open(inner[0]) as s, open(tmp, "wb") as d:
            d.write(s.read())
    return tmp


def fp_of(files):
    return {
        "vmats": {os.path.basename(f) for f in files if f.endswith(".vmat_c")},
        "vmdls": {f for f in files if f.endswith(".vmdl_c")},
        "tex": {HASH.sub("", f) for f in files if f.endswith(".vtex_c")},
    }


def jac(a, b):
    return len(a & b) / len(a | b) if a and b else 0.0


def norm_name(s):
    """Compare names on words and digits only, so punctuation stops mattering."""
    return " ".join(re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).split())


def main():
    drive = json.load(io.open(os.path.join(ROOT, "tools", "vpk_scan_results.json"), encoding="utf-8"))
    gb = json.load(io.open(os.path.join(ROOT, "tools", "gb_vpk_fingerprints.json"), encoding="utf-8"))
    index = json.load(io.open(os.path.join(ROOT, "tools", "drive_index.json"), encoding="utf-8"))
    ids = {f["name"]: f["id"] for f in index["files"]}
    cat = json.load(io.open(os.path.join(ROOT, "tools", "catalog.json"), encoding="utf-8"))
    # the curated name the Drive card shows, which is what the title tier reads
    drive_names = {}
    for key in ("drive_only", "nsfw_drive_only"):
        for e in cat.get(key) or []:
            if e.get("file"):
                drive_names[e["file"]] = e.get("name") or e["file"]

    # GameBanana side: listing fingerprint + payload hashes, read once from the
    # packages already downloaded by tools/gb_intake.py
    # payload hashes were persisted by tools/gb_payload_hash.py so this step no
    # longer needs the 400 MB of GameBanana packages kept on disk
    gbhashes = json.load(io.open(os.path.join(ROOT, "tools", "gb_payload_hashes.json"), encoding="utf-8"))
    gbside = {}
    for k, v in gb.items():
        fp = {"vmats": {os.path.basename(x) for x in v["vmats"]},
              "vmdls": set(v["vmdls"]), "tex": set(v["tex"])}
        gbside[k] = {"name": v.get("name"), "fp": fp, "hashes": gbhashes.get(k, {})}
    print(f"GameBanana side ready: {len(gbside)} mods\n")

    matches = []
    for d in drive:
        files = d.get("files") or []
        fp = fp_of(files)
        name = d["file"]
        has_identity = bool(fp["vmats"] or fp["tex"])

        # content the listing alone cannot identify -> fetch the VPK and hash it
        dhashes = {}
        if not has_identity and fp["vmdls"]:
            path, status = drive_path(name, ids.get(name))
            if path:
                try:
                    dhashes = payload_hashes(path)
                except Exception as e:
                    print(f"  {name}: hash failed ({e})")
            else:
                print(f"  {name}: download failed ({status})")

        for k, g in gbside.items():
            # tier 1: identical payload bytes prove the same release
            exact = {p: dhashes[p] for p in dhashes
                     if p in g["hashes"] and g["hashes"][p] == dhashes[p]}
            if exact:
                matches.append({"drive": name, "gb": k, "gbName": g["name"], "tier": "exact",
                                "evidence": sorted(exact)[:4],
                                "bytes": [dhashes[p][0] for p in sorted(exact)[:4]]})
                break
            if has_identity:
                tj, vj = jac(fp["tex"], g["fp"]["tex"]), jac(fp["vmats"], g["fp"]["vmats"])
                same_model = bool(fp["vmdls"] & g["fp"]["vmdls"])
                # jac({}, {}) is 0.0, but two releases that ship no materials at
                # all agree on materials; they are tied together by the model
                # and textures instead (a cards-only rebuild of the same hero)
                no_mats = not fp["vmats"] and not g["fp"]["vmats"]
                if tj >= 0.5 and (vj >= 0.5 or (no_mats and same_model)):
                    shared = sorted(fp["vmats"] & g["fp"]["vmats"]) or sorted(
                        {os.path.basename(t) for t in fp["tex"] & g["fp"]["tex"]})
                    matches.append({"drive": name, "gb": k, "gbName": g["name"], "tier": "strong",
                                    "texJaccard": round(tj, 3),
                                    "vmatJaccard": None if no_mats else round(vj, 3),
                                    "noMaterials": no_mats, "sameModel": same_model,
                                    "evidence": shared[:4]})
                    break
            elif fp["vmdls"] and fp["vmdls"] == g["fp"]["vmdls"] and not g["fp"]["vmats"]:
                matches.append({"drive": name, "gb": k, "gbName": g["name"], "tier": "model-only",
                                "evidence": sorted(fp["vmdls"]), "sameModel": True})
                break
        else:
            # nothing in this release can be compared (see the title tier in
            # the module docstring), so fall back to the names agreeing
            want = norm_name(drive_names.get(name) or name)
            gbn = {k: norm_name(g["name"]) for k, g in gbside.items()}
            hit = next((k for k, n in gbn.items() if want and (want == n or want in n)), None)
            if hit:
                matches.append({"drive": name, "gb": hit, "gbName": gbside[hit]["name"],
                                "tier": "title",
                                "evidence": ["%s == %s" % (drive_names.get(name) or name,
                                                           gbside[hit]["name"])]})

    out = os.path.join(ROOT, "tools", "drive_gb_matches.json")
    json.dump(matches, io.open(out, "w", encoding="utf-8"), indent=1)

    for tier in ("exact", "strong", "model-only", "title"):
        rows = [m for m in matches if m["tier"] == tier]
        print(f"\n=== {tier}: {len(rows)} ===")
        for m in rows:
            print(f"  {m['drive']}")
            print(f"     == GB {m['gb']}  {m['gbName']}")
            if tier == "exact":
                print(f"     identical: {list(zip(m['evidence'], m['bytes']))}")
            elif tier == "strong":
                print(f"     tex {m['texJaccard']}  vmat {m['vmatJaccard']}  "
                      f"sameModel={m['sameModel']}  noMaterials={m.get('noMaterials')}")
                print(f"     {m['evidence']}")
            elif tier == "model-only":
                print(f"     same model only: {m['evidence']}")
            else:
                print(f"     title only: {m['evidence']}")
    print(f"\nwrote {out} ({len(matches)} matches)")


if __name__ == "__main__":
    main()
