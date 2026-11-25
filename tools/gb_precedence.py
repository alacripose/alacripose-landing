#!/usr/bin/env python3
"""Drop Drive cards for mods that are also published on GameBanana.

When a mod exists in both places the GameBanana card wins: it carries the
curated name, the credits, a thumbnail and a stable download. The Drive copy
usually has an arbitrary filename ("limbus.vpk") and a name derived from it, so
keeping it duplicates the mod under a name nobody recognises.

Pairs come from tools/drive_gb_matches.json (see tools/content_match.py). Every
evidence tier is applied: "exact" (a payload file is byte-identical on both
sides), "strong" (the same materials and textures are overridden), "model-only"
(both sides ship only the same geometry) and "title" (nothing in the payload is
comparable, so only the names agree). A pair whose GameBanana card is hidden by
the nsfwx sentinel is held rather than applied, because removing the Drive card
would hide the mod instead of de-duplicating it.

Applied pairs are recorded in drive_sync_config.json under gbDuplicates, which
tools/drive_scan.py treats as deliberately uncatalogued so a re-scan does not
put them back. The pair also carries the Drive file id, so the page can link the
GameBanana card to the Drive copy of the same mod rather than the mod being
reachable from one side only.

Usage: python3 tools/gb_precedence.py [--dry]
"""
import io
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DRY = "--dry" in sys.argv
NL = chr(10)


def path(*p):
    return os.path.join(ROOT, *p)


def load(p):
    return json.load(io.open(p, encoding="utf-8"))


def save(p, data):
    crlf = b"\r\n" in io.open(p, "rb").read()
    json.dump(data, io.open(p, "w", encoding="utf-8", newline=("\r\n" if crlf else "\n")),
              indent=1, ensure_ascii=False)


def array_lines(src, name):
    m = re.search(r"const %s = \[" % name + NL + "(.*?)" + NL + r"\];", src, re.S)
    return m, (m.group(1).split(NL) if m else [])


def main():
    matches = load(path("tools", "drive_gb_matches.json"))
    index = load(path("tools", "drive_index.json"))
    by_name = {f["name"]: f for f in index["files"]}
    applied = ("exact", "strong", "model-only", "title")
    confirmed = [m for m in matches if m["tier"] in applied]

    page = path("index.html")
    src = io.open(page, encoding="utf-8").read()

    # a GameBanana card marked nsfwx is deliberately kept out of the grid
    _, pub_lines = array_lines(src, "PUB")
    hidden_gb = set()
    for line in pub_lines:
        g = re.search(r"gb:(\d+)", line)
        if g and "nsfwx" in line:
            hidden_gb.add(g.group(1))

    ids, mapping, held = {}, {}, {}
    for m in confirmed:
        f = by_name.get(m["drive"])
        if not f:
            print("  %s: not in the Drive index, skipped" % m["drive"])
            continue
        if str(m["gb"]) in hidden_gb:
            held[m["drive"]] = {
                "gb": m["gb"], "gbName": m["gbName"], "tier": m["tier"],
                "reason": "the GameBanana card is hidden (nsfwx), so removing the Drive card would hide the mod",
            }
            continue
        ids[f["id"]] = m
        # driveId travels with the pair so the page can link the surviving
        # GameBanana card to the Drive release of the same mod, which is still in
        # the folder even though it no longer gets its own card.
        mapping[m["drive"]] = {"gb": m["gb"], "gbName": m["gbName"], "tier": m["tier"],
                               "driveId": f["id"], "evidence": m["evidence"][:4]}

    print("pairs to apply: %d (%s)" % (
        len(mapping),
        ", ".join("%s %d" % (t, sum(1 for m in confirmed if m["tier"] == t))
                  for t in applied)))
    for f, h in sorted(held.items()):
        print("  HELD %s (GB %s %s): %s" % (f, h["gb"], h["gbName"], h["reason"]))

    removed = []
    for name in ("DRIVE", "NSFW"):
        m, lines = array_lines(src, name)
        if not m:
            continue
        keep = []
        for line in lines:
            hit = next((i for i in ids if 'id:"%s"' % i in line), None)
            if hit:
                removed.append((name, ids[hit]["drive"]))
            else:
                keep.append(line)
        src = src[:m.start(1)] + NL.join(keep) + src[m.end(1):]
    print("cards to remove: %d" % len(removed))
    for arr, f in removed:
        print("   [%s] %s" % (arr, f))
    if not DRY:
        io.open(page, "w", encoding="utf-8", newline="\n").write(src)

    cat_path = path("tools", "catalog.json")
    cat = load(cat_path)
    for key in ("drive_only", "nsfw_drive_only"):
        before = cat.get(key) or []
        cat[key] = [e for e in before if e.get("id") not in ids]
        n = len(before) - len(cat[key])
        if n:
            print("catalog %s: -%d" % (key, n))
    cat["also_on_gamebanana"] = dict(sorted(mapping.items()))
    if not DRY:
        save(cat_path, cat)

    cfg_path = path("tools", "drive_sync_config.json")
    cfg = load(cfg_path)
    cfg["gbDuplicates"] = dict(sorted(mapping.items()))
    cfg["gbDuplicatesHeld"] = dict(sorted(held.items()))
    if not DRY:
        save(cfg_path, cfg)
    print("recorded %d applied and %d held pair(s) in drive_sync_config.json"
          % (len(mapping), len(held)))
    if DRY:
        print("(dry run - nothing written)")


if __name__ == "__main__":
    main()
