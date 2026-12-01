"""Where the project keeps its files, in one place (every module finds them from here, whatever its folder depth)."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent  # the repository folder
DATA_DIR = ROOT / "data"  # SQLite databases (tracker.db, m0112.db, auth.db, ...) and proxy.txt; never committed
DEFAULT_DB = DATA_DIR / "tracker.db"
PROXY_FILE = DATA_DIR / "proxy.txt"  # optional HTTP proxy for Gamma, which refuses some IPs (never logged)
ENV_FILE = ROOT / ".env"  # the user's own Polymarket account; only POLYMARKET_ADDRESS is ever read
WEB_DIST = ROOT / "web" / "dist"  # the built React UI that the server hosts
