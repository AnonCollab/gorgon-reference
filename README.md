# Project: Gorgon Reference

A searchable reference for Project: Gorgon game data — items, recipes,
abilities, skills, NPCs, quests, and effects — built from the official
CDN data that Elder Game, LLC publishes for third-party tools.

**Live site:** https://anoncollab.github.io/gorgon-reference/

## How it works

- `tools/gorgon.py` downloads the current data version from
  `cdn.projectgorgon.com` (the version number comes from
  `client.projectgorgon.com/fileversion.txt`) and can:
  - `build-db` — build a SQLite index with full-text search over every
    CDN file, for local/offline queries (`search`, `get`, `uses`,
    `sources` subcommands).
  - `export-site` — export per-type JSON shards plus a compact search
    index for the static site.
- `site/` is a plain static site (no build step, no framework). Search
  runs client-side over the generated index; each type's data shard is
  loaded only when needed. Icons are linked directly from the CDN.
- A GitHub Action rebuilds and redeploys the site daily and on every
  push, always from the current CDN version, so the site tracks game
  updates automatically.

## Local use

```sh
# build the SQLite index from a downloaded CDN cache
python3 tools/gorgon.py build-db --source /path/to/cdn/data --db gorgon.db
python3 tools/gorgon.py search --db gorgon.db "butter"
python3 tools/gorgon.py get --db gorgon.db item_5011
python3 tools/gorgon.py uses --db gorgon.db item_1
python3 tools/gorgon.py sources --db gorgon.db item_1

# regenerate the site data from the live CDN and preview
python3 tools/gorgon.py export-site --out site/data
python3 -m http.server --directory site
```

## Data and copyright

Game data is copyright Elder Game, LLC. The CDN terms permit linking
to and caching the data for third-party tools, with a credit line when
player-visible text is displayed; the site footer carries it:

Some portions copyright Elder Game, LLC.
