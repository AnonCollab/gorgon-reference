#!/usr/bin/env python3
"""Project: Gorgon CDN data tools.

Subcommands:
  build-db     Build a SQLite index (with FTS5 search) from cached CDN JSON.
  search       Full-text search the SQLite index.
  get          Print one entry's full JSON by key (e.g. item_5011).
  uses         List recipes that use an item (from itemuses.json data).
  sources      List source entries for an item / recipe / ability.
  export-site  Export trimmed per-type JSON shards for the static site.
               By default downloads the current CDN version; pass
               --source DIR to export from a local cache instead.

Data source: https://cdn.projectgorgon.com/v{version}/data/
Caching and linking are explicitly permitted by the CDN index page.
Some portions copyright Elder Game, LLC.
"""
import argparse
import json
import sqlite3
import sys
import urllib.request
from pathlib import Path

VERSION_URL = "http://client.projectgorgon.com/fileversion.txt"
CDN_BASE = "https://cdn.projectgorgon.com/v{version}/data"

# Files that make up the CDN data set (from the v492 index page).
FILES = [
    "abilities", "abilitykeywords", "abilitydynamicdots",
    "abilitydynamicspecialvalues", "achievements", "advancementtables",
    "ai", "areas", "attributes", "directedgoals", "effects", "items",
    "items_raw", "itemuses", "landmarks", "lorebookinfo", "lorebooks",
    "npcs", "playertitles", "quests", "recipes", "skills",
    "sources_abilities", "sources_items", "sources_recipes",
    "storagevaults", "strings_all", "tsysclientinfo", "tsysprofiles",
    "xptables",
]

# Types shown as tabs on the static site. Other types stay in the
# SQLite index for lookup; they are reference tables, not browsable lists.
SITE_TYPES = ["items", "recipes", "abilities", "skills", "npcs",
              "quests", "effects"]


def flatten_text(value, out, limit=4000):
    """Collect string values from a nested JSON value for search text."""
    if len(out) >= limit:
        return
    if isinstance(value, str):
        out.append(value)
    elif isinstance(value, dict):
        for v in value.values():
            flatten_text(v, out, limit)
    elif isinstance(value, list):
        for v in value:
            flatten_text(v, out, limit)


def entry_name(key, entry):
    if isinstance(entry, dict):
        name = entry.get("Name")
        if isinstance(name, str) and name:
            return name
    return key


def entry_icon(entry):
    if isinstance(entry, dict):
        for field in ("IconId", "IconID"):
            if isinstance(entry.get(field), int):
                return entry[field]
    return None


def load_source(source_dir):
    """Yield (type_name, key, entry) for every entry in a cache dir."""
    for stem in FILES:
        path = Path(source_dir) / f"{stem}.json"
        if not path.exists():
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            for key, entry in data.items():
                yield stem, key, entry
        elif isinstance(data, list):
            for i, entry in enumerate(data):
                yield stem, f"{stem}_{i}", entry


def derive_links(stem, key, entry):
    """Yield (rel_key, kind) cross-references for an entry."""
    if stem == "recipes" and isinstance(entry, dict):
        for ing in entry.get("Ingredients") or []:
            if isinstance(ing, dict) and isinstance(ing.get("ItemCode"), int):
                yield f"item_{ing['ItemCode']}", "ingredient"
        for field in ("ResultItems", "ProtoResultItems"):
            for res in entry.get(field) or []:
                if isinstance(res, dict) and isinstance(res.get("ItemCode"), int):
                    yield f"item_{res['ItemCode']}", "result"
    if stem == "itemuses" and isinstance(entry, dict):
        for rid in entry.get("RecipesThatUseItem") or []:
            yield f"recipe_{rid}", "used_in_recipe"
    if stem.startswith("sources_") and isinstance(entry, dict):
        for src in entry.get("entries") or []:
            if not isinstance(src, dict):
                continue
            if isinstance(src.get("recipeId"), int):
                yield f"recipe_{src['recipeId']}", "source_recipe"
            if isinstance(src.get("questId"), int):
                yield f"quest_{src['questId']}", "source_quest"


def build_db(source_dir, db_path):
    db_path = Path(db_path)
    if db_path.exists():
        db_path.unlink()
    con = sqlite3.connect(db_path)
    con.executescript(
        """
        CREATE TABLE entries(
            type TEXT, key TEXT, name TEXT, icon INTEGER,
            text TEXT, json TEXT, PRIMARY KEY(type, key));
        CREATE TABLE links(
            from_type TEXT, from_key TEXT, rel_key TEXT, kind TEXT);
        CREATE INDEX idx_links_from ON links(from_type, from_key);
        CREATE INDEX idx_links_rel ON links(rel_key);
        CREATE VIRTUAL TABLE fts USING fts5(
            name, text, content='entries', content_rowid='rowid');
        """
    )
    count = 0
    for stem, key, entry in load_source(source_dir):
        parts = []
        flatten_text(entry, parts)
        text = " ".join(parts)
        raw = json.dumps(entry, ensure_ascii=False)
        con.execute(
            "INSERT INTO entries VALUES (?,?,?,?,?,?)",
            (stem, key, entry_name(key, entry), entry_icon(entry), text, raw),
        )
        for rel_key, kind in derive_links(stem, key, entry):
            con.execute("INSERT INTO links VALUES (?,?,?,?)",
                        (stem, key, rel_key, kind))
        count += 1
    con.execute("INSERT INTO fts(fts) VALUES('rebuild')")
    con.commit()
    con.close()
    print(f"indexed {count} entries -> {db_path}")
    return 0


def cmd_search(args):
    con = sqlite3.connect(args.db)
    rows = con.execute(
        "SELECT e.type, e.key, e.name FROM fts "
        "JOIN entries e ON e.rowid = fts.rowid "
        "WHERE fts MATCH ? ORDER BY rank LIMIT ?",
        (args.query, args.limit),
    ).fetchall()
    for t, k, n in rows:
        print(f"{t}\t{k}\t{n}")
    print(f"-- {len(rows)} result(s)", file=sys.stderr)
    return 0


def cmd_get(args):
    con = sqlite3.connect(args.db)
    row = con.execute(
        "SELECT json FROM entries WHERE key = ? LIMIT 1", (args.key,)
    ).fetchone()
    if not row:
        print(f"no entry with key {args.key}", file=sys.stderr)
        return 1
    print(json.dumps(json.loads(row[0]), indent=1, ensure_ascii=False))
    return 0


def cmd_links(args, want_sources):
    con = sqlite3.connect(args.db)
    if want_sources:
        rows = con.execute(
            "SELECT type, json FROM entries WHERE type LIKE 'sources_%' "
            "AND key = ?", (args.key,)).fetchall()
        for t, raw in rows:
            print(f"[{t}]")
            print(json.dumps(json.loads(raw), indent=1, ensure_ascii=False))
        if not rows:
            print(f"no sources recorded for {args.key}", file=sys.stderr)
            return 1
        return 0
    rows = con.execute(
        "SELECT rel_key, kind FROM links WHERE from_key = ? "
        "AND kind = 'used_in_recipe' ORDER BY rel_key",
        (args.key,)).fetchall()
    for rel_key, kind in rows:
        print(f"{kind}\t{rel_key}")
    if not rows:
        print(f"no links recorded for {args.key}", file=sys.stderr)
        return 1
    return 0


def _fetch(url, dest=None):
    # The CDN returns 403 to urllib's default user agent; a named
    # agent string is accepted (verified 2026-12-02). Timeout + retries:
    # a stalled read otherwise hangs the CI export indefinitely.
    import time
    last = None
    for attempt in range(3):
        try:
            req = urllib.request.Request(
                url, headers={"User-Agent": "gorgon-reference/1.0 (+tools)"})
            with urllib.request.urlopen(req, timeout=60) as resp:
                data = resp.read()
            if dest is not None:
                Path(dest).write_bytes(data)
            return data
        except OSError as exc:  # URLError/timeouts: transient CDN stalls
            last = exc
            print(f"fetch failed ({exc}), retry {attempt + 1}/3: {url}",
                  flush=True)
            time.sleep(5)
    raise last


def fetch_current(target_dir):
    """Download the current CDN version into target_dir; return version."""
    version = _fetch(VERSION_URL).decode().strip()
    base = CDN_BASE.format(version=version)
    target = Path(target_dir)
    target.mkdir(parents=True, exist_ok=True)
    for stem in FILES:
        url = f"{base}/{stem}.json"
        print(f"fetch {url}")
        _fetch(url, target / f"{stem}.json")
    (target / "version.txt").write_text(version + "\n")
    return version


def export_site(source_dir, out_dir, version):
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    by_type = {}
    names = {}
    extra = {}
    name_types = SITE_TYPES + ["sources_items", "sources_recipes",
                               "sources_abilities"]
    for stem, key, entry in load_source(source_dir):
        if stem in name_types and not stem.startswith("sources_"):
            names[key] = entry_name(key, entry)
        if stem in SITE_TYPES:
            by_type.setdefault(stem, {})[key] = entry
        if stem in ("itemuses", "sources_items", "sources_recipes",
                    "sources_abilities"):
            extra.setdefault(stem, {})[key] = entry
    xrefs = {}

    def xref(key):
        return xrefs.setdefault(key, {})

    for key, entry in extra.get("itemuses", {}).items():
        if isinstance(entry, dict) and entry.get("RecipesThatUseItem"):
            xref(key)["used_in"] = [
                f"recipe_{r}" for r in entry["RecipesThatUseItem"]]
    for key, entry in by_type.get("recipes", {}).items():
        if not isinstance(entry, dict):
            continue
        for field in ("ResultItems", "ProtoResultItems"):
            for res in entry.get(field) or []:
                if isinstance(res, dict) and isinstance(
                        res.get("ItemCode"), int):
                    xref(f"item_{res['ItemCode']}").setdefault(
                        "produced_by", []).append(key)
    for stem, _type in (("sources_items", "items"),
                        ("sources_recipes", "recipes"),
                        ("sources_abilities", "abilities")):
        for key, entry in extra.get(stem, {}).items():
            if isinstance(entry, dict) and entry.get("entries"):
                xref(key)["sources"] = entry["entries"]
    # NPC gift preferences are keyword-based: an NPC whose preference
    # keywords intersect an item's keywords likes that item.
    kw_to_gift = {}
    for npc_key, npc in by_type.get("npcs", {}).items():
        if not isinstance(npc, dict):
            continue
        for pref in npc.get("Preferences") or []:
            if not isinstance(pref, dict):
                continue
            for kw in pref.get("Keywords") or []:
                kw_to_gift.setdefault(kw, []).append({
                    "npc": npc_key, "pref": pref.get("Name"),
                    "desire": pref.get("Desire")})
    for key, entry in by_type.get("items", {}).items():
        if not isinstance(entry, dict):
            continue
        gifts = []
        for kw in entry.get("Keywords") or []:
            gifts.extend(kw_to_gift.get(kw, []))
        if gifts:
            xref(key)["gift"] = gifts
    # Quest links: items rewarded/needed by quests, quests offered by NPCs.
    # Quests name items by InternalName; FavorNpc is "Area/NPC_Key".
    internal_to_key = {}
    for key, entry in by_type.get("items", {}).items():
        if isinstance(entry, dict) and entry.get("InternalName"):
            internal_to_key[entry["InternalName"]] = key
    npc_key_by_lower = {k.lower(): k for k in by_type.get("npcs", {})}
    for qkey, quest in by_type.get("quests", {}).items():
        if not isinstance(quest, dict):
            continue
        favor = quest.get("FavorNpc")
        if isinstance(favor, str) and "/" in favor:
            npc_key = npc_key_by_lower.get(favor.split("/")[-1].lower())
            if npc_key:
                xref(npc_key).setdefault("quests_from", []).append(qkey)
        for reward in quest.get("Rewards_Items") or []:
            if isinstance(reward, dict) and reward.get("Item") in internal_to_key:
                xref(internal_to_key[reward["Item"]]).setdefault(
                    "rewarded_by", []).append(
                        {"quest": qkey, "stack": reward.get("StackSize")})
        for obj in quest.get("Objectives") or []:
            if isinstance(obj, dict) and obj.get("ItemName") in internal_to_key:
                xref(internal_to_key[obj["ItemName"]]).setdefault(
                    "needed_for", []).append({
                        "quest": qkey, "desc": obj.get("Description"),
                        "number": obj.get("Number"), "type": obj.get("Type")})
    index = []
    for stem in SITE_TYPES:
        shard = {}
        for key, entry in by_type.get(stem, {}).items():
            shard[key] = entry
            # Search text is name + the human-facing fields only; the
            # full-text index lives in the SQLite build, not the site.
            parts = [entry_name(key, entry)]
            if isinstance(entry, dict):
                for field in ("Description", "Desc", "Skill"):
                    if isinstance(entry.get(field), str):
                        parts.append(entry[field])
                kw = entry.get("Keywords")
                if isinstance(kw, list):
                    parts.extend(x for x in kw if isinstance(x, str))
            index.append({
                "t": stem, "k": key, "n": entry_name(key, entry),
                "i": entry_icon(entry), "s": " ".join(parts)[:250],
            })
        (out / f"{stem}.json").write_text(
            json.dumps(shard, ensure_ascii=False))
        print(f"shard {stem}: {len(shard)} entries")
    (out / "search.json").write_text(json.dumps(
        {"version": version, "names": names, "index": index},
        ensure_ascii=False))
    (out / "xrefs.json").write_text(json.dumps(xrefs, ensure_ascii=False))
    print(f"search index: {len(index)} entries, version {version}")
    print(f"xrefs: {len(xrefs)} entries")
    return 0


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)

    b = sub.add_parser("build-db")
    b.add_argument("--source", required=True, help="dir of cached CDN JSON")
    b.add_argument("--db", required=True)

    s = sub.add_parser("search")
    s.add_argument("--db", required=True)
    s.add_argument("query")
    s.add_argument("--limit", type=int, default=25)

    g = sub.add_parser("get")
    g.add_argument("--db", required=True)
    g.add_argument("key")

    u = sub.add_parser("uses")
    u.add_argument("--db", required=True)
    u.add_argument("key")

    so = sub.add_parser("sources")
    so.add_argument("--db", required=True)
    so.add_argument("key")

    e = sub.add_parser("export-site")
    e.add_argument("--source", help="local cache dir; omit to download current")
    e.add_argument("--out", required=True)
    e.add_argument("--cache", default="/tmp/gorgon-cdn",
                   help="download cache dir when --source is omitted")

    args = p.parse_args()
    if args.cmd == "build-db":
        return build_db(args.source, args.db)
    if args.cmd == "search":
        return cmd_search(args)
    if args.cmd == "get":
        return cmd_get(args)
    if args.cmd == "uses":
        return cmd_links(args, want_sources=False)
    if args.cmd == "sources":
        return cmd_links(args, want_sources=True)
    if args.cmd == "export-site":
        if args.source:
            version_file = Path(args.source) / "version.txt"
            version = (version_file.read_text().strip()
                       if version_file.exists() else "unknown")
            return export_site(args.source, args.out, version)
        version = fetch_current(args.cache)
        return export_site(args.cache, args.out, version)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
