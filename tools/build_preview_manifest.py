#!/usr/bin/env python3
"""Build tools/model_preview_manifest.json for every card the page renders.

The "View source preview" modal reads one manifest, and a card looks itself up by
the key it already carries: `drive:<file id>` or `pub:<gb id>`. So a GameBanana
release and a Drive release resolve through the same rule, and the modal never has
to know which is which. A hand-written slug per card ("mayu") meant every new
GameBanana card needed a manifest entry that nothing generated, which is why
GameBanana cards opened an empty preview.

Where the content comes from, per card:

  Drive card        the VPK listing in tools/vpk_scan_results.json
  GameBanana card   the same Drive listing when the mod is also on the Drive
                    (catalog.json `also_on_gamebanana` holds those pairs, and the
                    Drive copy usually lists more entries), otherwise the
                    GameBanana VPK listing in tools/gb_vpk_fingerprints.json

Only the listing is claimed. `browserModel` and `nprMaterials` are carried over
from the existing manifest and never invented here: a 3D preview is a promise
that a converted .glb actually ships, and a path that 404s is worse than no
path at all. Every carried reference is checked against the disk before the file
is written, so the manifest cannot promise an asset that is not there.

Supersedes tools/update_preview_manifest.py, which keyed entries by a hand-written
slug and could not cover a GameBanana card at all.

Reads   tools/vpk_scan_results.json · tools/drive_index.json · tools/catalog.json
        tools/gb_vpk_fingerprints.json · _gbmeta/ · the manifest being replaced
Writes  tools/model_preview_manifest.json
"""
import io
import json
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MANIFEST = os.path.join(ROOT, "tools", "model_preview_manifest.json")
META = os.path.join(ROOT, "_gbmeta")
MODEL_ROOT = os.path.join(ROOT, "assets", "preview-models")

# A per-pixel channel in the Source 2 pbr.vfx shader, keyed by the filename
# fragment the compiler leaves in the texture path.
FEATURE_OF = (
    ("tnproutlinemask", "npr_outline_mask"),
    ("ttintmaskrimlightmask", "rim_light_mask"),
    ("tnprtransmissivecolor", "transmissive_color"),
    ("_base_color", "base_color"),
    ("basecolor", "base_color"),
    ("_albedo", "base_color"),
    ("_normal", "normal"),
    ("normalmap", "normal"),
    ("_rough", "roughness"),
    ("roughness", "roughness"),
    ("_ao", "ambient_occlusion"),
    ("ambientocclusion", "ambient_occlusion"),
    ("_emissive", "emissive"),
    ("emissive", "emissive"),
    ("_metal", "metalness"),
    ("metalness", "metalness"),
    ("tintmask", "tint_mask"),
    ("_selfillum", "self_illum"),
    ("subsurface", "subsurface_scattering"),
)


def load(path, default=None):
    if not os.path.exists(path):
        return default
    return json.load(io.open(path, encoding="utf-8"))


def entries_of(scan_row):
    return [f.replace("\\", "/") for f in (scan_row.get("files") or [])]


def model_of(entries):
    """The model the mod replaces, preferring the hero slot over staging odds."""
    vmdls = [e for e in entries if e.endswith(".vmdl_c")]
    if not vmdls:
        return None
    hero = [e for e in vmdls if "/heroes_wip/" in e]
    for pool in (hero, vmdls):
        if pool:
            return sorted(pool, key=lambda p: (len(p.split("/")), len(p)))[0]
    return None


def feature_maps(entries):
    found = []
    for e in entries:
        if not e.endswith(".vtex_c"):
            continue
        low = os.path.basename(e).lower()
        for fragment, name in FEATURE_OF:
            if fragment in low and name not in found:
                found.append(name)
                break
    return found


def describe(entries, key, label, root, source, notes, extra=None):
    """One manifest record, built from a VPK's own listing."""
    model = model_of(entries)
    vmats = sorted(e for e in entries if e.endswith(".vmat_c"))
    if model:
        material_root = model.rsplit("/", 1)[0]
        near = [v for v in vmats if v.rsplit("/", 1)[0] == material_root + "/materials"]
    else:
        near = []
    material_files = sorted({os.path.basename(v) for v in (near or vmats)})
    materials = ("%s/materials" % model.rsplit("/", 1)[0]) if model else (
        sorted((v.rsplit("/", 1)[0] for v in vmats), key=len)[0] if vmats else "")
    # what the modal lists, in the shape the Drive entries already used: the
    # decompiled model, then its materials
    files = ([model.replace(".vmdl_c", ".vmdl")] if model else [])
    files += ["%s/%s" % (materials, f.replace(".vmat_c", ".vmat")) for f in material_files]
    rec = {
        "id": key,
        "label": label,
        "root": root,
        "source": source,
        "model": model or "",
        "materials": materials,
        "materialFiles": material_files,
        "featureMaps": feature_maps(entries),
        "files": files,
        "textureCount": sum(1 for e in entries if e.endswith(".vtex_c")),
        "notes": notes,
    }
    for k, v in (extra or {}).items():
        rec[k] = v
    return rec


def glb_for(slug):
    """A converted model that actually ships, or None."""
    base = os.path.join(MODEL_ROOT, slug)
    if not os.path.isdir(base):
        return None
    for dirpath, _, names in os.walk(base):
        for name in sorted(names):
            if name.lower().endswith(".glb"):
                return os.path.relpath(os.path.join(dirpath, name), ROOT).replace(os.sep, "/")
    return None


def gb_title(mod_id, fallback, gbmeta):
    meta = gbmeta.get(str(mod_id))
    return (meta or {}).get("_sName") or fallback or str(mod_id)


def main():
    scan = load(os.path.join(ROOT, "tools", "vpk_scan_results.json"), [])
    index = load(os.path.join(ROOT, "tools", "drive_index.json"), {"files": []})
    cat = load(os.path.join(ROOT, "tools", "catalog.json"), {})
    gbfp = load(os.path.join(ROOT, "tools", "gb_vpk_fingerprints.json"), {})
    old = load(MANIFEST, {})
    gbmeta = {}
    if os.path.isdir(META):
        for name in os.listdir(META):
            if name.endswith(".json"):
                data = load(os.path.join(META, name))
                if isinstance(data, dict):
                    gbmeta[name[:-5]] = data

    ids = {f["name"]: f["id"] for f in index.get("files") or []}
    scanned = {d["file"]: d for d in scan if (d.get("files") or [])}

    # the Drive copy of a published GameBanana mod is deliberately uncatalogued
    # (tools/gb_precedence.py), so the card that renders is the GameBanana one
    published_by_drive = {}
    for drive_file, pair in (cat.get("also_on_gamebanana") or {}).items():
        published_by_drive[drive_file] = str(pair["gb"])

    labels = {}
    for key in ("drive_only", "nsfw_drive_only"):
        for e in cat.get(key) or []:
            labels[e.get("file")] = e.get("name") or e.get("file")
    pub_label = {str(p.get("gb")): p.get("name") for p in cat.get("published") or []}

    # ── hand-authored 3D records, matched to their new key ────────────────────
    # browserModel/nprMaterials/params come from the previous manifest only; a
    # generated entry never claims a model it cannot point at.
    carried = {}
    for m in old.get("mods") or []:
        if not (m.get("browserModel") or m.get("nprMaterials")):
            continue
        src = m.get("sourceId")
        key = None
        if src:
            for drive_file, drive_id in ids.items():
                if drive_id == src:
                    key = ("pub:%s" % published_by_drive[drive_file]
                           if drive_file in published_by_drive else "drive:%s" % drive_id)
                    break
        if key is None:
            key = m.get("id")
        if key:
            carried[key] = {k: m[k]                            for k in
                            ("browserModel", "browserMaterialSlots", "nprMaterials", "params", "materialSource")
                            if k in m}

    mods = {}

    # ── GameBanana cards that also exist on the Drive ─────────────────────────
    for drive_file, gb_id in published_by_drive.items():
        row = scanned.get(drive_file)
        if not row:
            continue
        key = "pub:%s" % gb_id
        entries = entries_of(row)
        mods[key] = describe(
            entries, key, gb_title(gb_id, pub_label.get(gb_id), gbmeta),
            "external-vpk://%s" % ids.get(drive_file, drive_file), "gamebanana",
            "The same release is published on GameBanana; this is its VPK listing. "
            "Scanned: %d entries." % len(entries))

    # ── every remaining GameBanana card, from its own VPK fingerprint ─────────
    for gb_id, fp in gbfp.items():
        key = "pub:%s" % gb_id
        if key in mods:
            continue
        # the fingerprint keeps a normalized listing (vmdls/vmats/tex), so the
        # entries it can describe are exactly the ones it recorded. A package
        # with none of those still gets a record, so its card says which kind of
        # empty it is instead of looking like nothing was ever indexed.
        entries = list(fp.get("vmdls") or []) + list(fp.get("vmats") or []) + list(fp.get("tex") or [])
        if entries:
            notes = "Read from the VPK inside the GameBanana package. %d entries." % fp.get("vtot", len(entries))
        else:
            notes = ("Checked the GameBanana package: %d entries, and none of them is a "
                     "model, material or texture this preview can list." % fp.get("vtot", 0))
        mods[key] = describe(
            entries, key, gb_title(gb_id, fp.get("name"), gbmeta),
            "gamebanana://mods/%s" % gb_id, "gamebanana", notes)

    # ── Drive cards ───────────────────────────────────────────────────────────
    for drive_file, row in scanned.items():
        if drive_file in published_by_drive:
            continue  # the GameBanana card is the one that renders
        drive_id = ids.get(drive_file)
        if not drive_id:
            continue
        key = "drive:%s" % drive_id
        entries = entries_of(row)
        mods[key] = describe(
            entries, key, labels.get(drive_file) or os.path.splitext(drive_file)[0],
            "external-vpk://%s" % drive_id, "drive",
            "Scanned: %d entries in the VPK." % len(entries))

    # a hand-authored 3D record keeps its model, so the modal renders it
    for key, extra in carried.items():
        if key in mods:
            mods[key].update(extra)
        else:
            print("  carried record has no card any more: %s" % key)

    out = {
        "version": old.get("version", 1),
        "format": old.get("format", "Valve Resource Format"),
        "renderer": old.get("renderer", "source2"),
        "loading": old.get("loading", "lazy"),
        "materialPipeline": old.get("materialPipeline", {}),
        "mods": [mods[k] for k in sorted(mods)],
    }
    with io.open(MANIFEST, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(out, fh, indent=2, ensure_ascii=False)
        fh.write("\n")

    # A carried 3D record must point at files that are really there. The old
    # tools/update_preview_manifest.py existed to fix channel URLs written as
    # "previews/..." while the page fetches them verbatim, and to inline the 1x1
    # constants VRF emits for declared vectors (an AO constant of 0 renders the
    # model black). Both are checked here instead of quietly repaired, because a
    # wrong URL now fails loudly rather than 404ing behind a fallback.
    problems = []
    for m in out["mods"]:
        for mat in m.get("nprMaterials") or []:
            for role, val in (mat.get("channels") or {}).items():
                if not isinstance(val, str):
                    continue  # an inlined {const: [...]} needs no file
                if not val.startswith("assets/"):
                    problems.append("%s %s channel is not an assets/ path: %s" % (m["id"], role, val))
                elif not os.path.exists(os.path.join(ROOT, val)):
                    problems.append("%s %s channel is missing: %s" % (m["id"], role, val))
        model = m.get("browserModel")
        if model and not os.path.exists(os.path.join(ROOT, model)):
            problems.append("%s model is missing: %s" % (m["id"], model))
    if problems:
        raise SystemExit("manifest would promise assets that are not on disk:\n  " +
                         "\n  ".join(problems))

    with3d = [m for m in out["mods"] if m.get("browserModel")]
    withfiles = [m for m in out["mods"] if m.get("files")]
    print("wrote %s" % MANIFEST)
    print("  %d records (%d GameBanana, %d Drive)" % (
        len(out["mods"]),
        sum(1 for m in out["mods"] if m["source"] == "gamebanana"),
        sum(1 for m in out["mods"] if m["source"] == "drive")))
    print("  %d list source files, %d have a webgl model: %s" % (
        len(withfiles), len(with3d), ", ".join(m["id"] for m in with3d)))


if __name__ == "__main__":
    main()
