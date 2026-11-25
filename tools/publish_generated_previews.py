"""Promote successful VPK GLB exports from _previews into browser assets."""
import json
import os
import shutil

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STAGE = os.path.join(ROOT, "_previews")
DEST = os.path.join(ROOT, "assets", "preview-models", "generated")
MANIFEST = os.path.join(ROOT, "tools", "model_preview_manifest.json")
INDEX = os.path.join(ROOT, "tools", "drive_index.json")


def stem(name):
    return name[:-4] if name.lower().endswith(".vpk") else name


def main():
    manifest = json.load(open(MANIFEST, encoding="utf-8"))
    index = json.load(open(INDEX, encoding="utf-8"))
    catalog = json.load(open(os.path.join(ROOT, "tools", "catalog.json"), encoding="utf-8"))
    by_id = {str(row["id"]): stem(row["name"]) for row in index.get("files", []) if row.get("ext") == ".vpk"}
    by_file = {row["name"]: stem(row["name"]) for row in index.get("files", []) if row.get("ext") == ".vpk"}
    gb_to_stem = {str(pair["gb"]): by_file.get(file) for file, pair in (catalog.get("also_on_gamebanana") or {}).items() if pair.get("gb") is not None}
    promoted = 0
    copied_textures = 0
    missing = []
    os.makedirs(DEST, exist_ok=True)
    # Source2Viewer's GLB exporter writes texture sidecars beside the staged
    # GLB. Keep those URLs valid when the model is moved into the publish tree.
    for name in os.listdir(STAGE):
        if name.lower().endswith((".png", ".jpg", ".jpeg", ".ktx2")):
            shutil.copy2(os.path.join(STAGE, name), os.path.join(DEST, name))
            copied_textures += 1

    for mod in manifest.get("mods", []):
        key = str(mod.get("id", ""))
        if not key.startswith("drive:"):
            continue
        source_id = key.split(":", 1)[1]
        source_stem = by_id.get(source_id) if key.startswith("drive:") else gb_to_stem.get(source_id)
        if not source_stem:
            continue
        src = os.path.join(STAGE, source_stem + ".glb")
        if not os.path.exists(src) or os.path.getsize(src) < 12:
            missing.append((key, source_stem))
            continue
        safe = source_stem.replace("/", "_")
        dst = os.path.join(DEST, safe + ".glb")
        shutil.copy2(src, dst)
        mod["browserModel"] = "assets/preview-models/generated/" + safe + ".glb"
        mod["browserMaterialSource"] = "embedded-glb"
        promoted += 1

    with open(MANIFEST, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(manifest, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    print("promoted", promoted, "generated GLBs and copied", copied_textures, "texture sidecars")
    print("still missing", len(missing), "model exports")
    for key, source_stem in missing:
        print("  missing", key, "from", source_stem)


if __name__ == "__main__":
    main()
