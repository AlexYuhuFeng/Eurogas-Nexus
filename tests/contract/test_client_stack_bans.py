"""Client storage and stack bans.

* No SQLite (or another embedded database) in a client: the desktop and web clients hold no
  local copy of business data; PostgreSQL behind the API is the one runtime store.
* No map or tile dependency, and no tile host, whose terms exclude commercial use (AGENTS rule
  18; docs/legal/DATA_SOURCE_TERMS.md names the OSM Foundation tile servers and CARTO's public
  tiles as excluded; Mapbox GL JS v2+ is under a proprietary licence).
* No deck.gl dependency unless the client really imports it.
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

CARGO_LOCKS = sorted(
    path
    for path in (ROOT / "clients").rglob("Cargo.lock")
    if "target" not in path.parts and "node_modules" not in path.parts
)
NPM_LOCKS = sorted(
    path
    for path in (ROOT / "clients").glob("*/package-lock.json")
)

SQLITE_CRATES = frozenset({"rusqlite", "libsqlite3-sys", "sqlx-sqlite", "sqlite", "sqlite3-sys",
                           "tauri-plugin-sql", "diesel", "sled", "redb", "rocksdb"})
SQLITE_NPM = frozenset({"sql.js", "better-sqlite3", "sqlite3", "wa-sqlite", "sqlite",
                        "@sqlite.org/sqlite-wasm", "@tauri-apps/plugin-sql", "pouchdb",
                        "dexie", "localforage", "idb", "lowdb"})
NON_COMMERCIAL_MAP_NPM = frozenset({"mapbox-gl", "@mapbox/mapbox-gl-draw"})
#: Tile hosts whose usage policy or licence excludes a commercial product.
NON_COMMERCIAL_TILE_HOSTS = (
    "tile.openstreetmap.org",
    "tile.osm.org",
    "basemaps.cartocdn.com",
    "cartodb-basemaps",
    "api.mapbox.com",
    "tiles.stadiamaps.com",
    "stamen-tiles",
)


def _cargo_packages(lock: Path) -> set[str]:
    return set(re.findall(r'^name = "([^"]+)"', lock.read_text(encoding="utf-8"), re.MULTILINE))


def _npm_packages(lock: Path) -> set[str]:
    packages = json.loads(lock.read_text(encoding="utf-8")).get("packages", {})
    return {key.rsplit("node_modules/", 1)[1] for key in packages if "node_modules/" in key}


def test_the_locks_exist() -> None:
    assert len(NPM_LOCKS) >= 1, NPM_LOCKS
    assert not (ROOT / "clients" / "desktop").exists(), "desktop client was retired"


def test_no_embedded_database_in_a_client() -> None:
    found = [
        f"{lock.relative_to(ROOT)}: {name}"
        for lock in CARGO_LOCKS
        for name in sorted(_cargo_packages(lock) & SQLITE_CRATES)
    ] + [
        f"{lock.relative_to(ROOT)}: {name}"
        for lock in NPM_LOCKS
        for name in sorted(_npm_packages(lock) & SQLITE_NPM)
    ]
    assert not found, (
        "A client holds no local database (SQLite or another embedded store): business data "
        f"lives in PostgreSQL behind the API. Found: {found}"
    )


def test_no_map_dependency_or_tile_host_that_excludes_commercial_use() -> None:
    found = [
        f"{lock.relative_to(ROOT)}: {name}"
        for lock in NPM_LOCKS
        for name in sorted(_npm_packages(lock) & NON_COMMERCIAL_MAP_NPM)
    ]
    tracked = subprocess.run(
        ["git", "ls-files", "clients/web/src", "src", "apps"],
        cwd=ROOT, capture_output=True, text=True, check=True,
    ).stdout.split()
    for relative in tracked:
        if not relative.endswith((".ts", ".tsx", ".js", ".mjs", ".json", ".py", ".rs", ".html",
                                  ".css", ".toml")) or relative.endswith("package-lock.json"):
            continue
        text = (ROOT / relative).read_text(encoding="utf-8", errors="replace")
        found.extend(f"{relative}: {host}" for host in NON_COMMERCIAL_TILE_HOSTS if host in text)
    assert not found, (
        "The product is sold commercially (AGENTS rule 18): no map library or tile service whose "
        f"terms exclude commercial use. Found: {found}"
    )


def test_deck_gl_is_a_dependency_only_if_it_is_imported() -> None:
    web = ROOT / "clients" / "web"
    manifest = json.loads((web / "package.json").read_text(encoding="utf-8"))
    declared = {
        name
        for section in ("dependencies", "devDependencies")
        for name in manifest.get(section, {})
        if name == "deck.gl" or name.startswith("@deck.gl/")
    }
    imported = {
        path.relative_to(ROOT).as_posix()
        for path in (web / "src").rglob("*.ts*")
        if re.search(r"""from\s+["'](?:deck\.gl|@deck\.gl/)""", path.read_text(encoding="utf-8"))
    }
    assert not declared or imported, (
        f"deck.gl is declared ({sorted(declared)}) but no client source imports it; remove it"
    )
