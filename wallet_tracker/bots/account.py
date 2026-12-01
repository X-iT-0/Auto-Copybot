"""The user's own Polymarket account, from the project's .env (read-only view).

The live engine shows the address linked in the web UI's account settings when one is set (data/auth.db), else this one.

Only POLYMARKET_ADDRESS is read here. The private key, relayer key and Telegram token in the same file are
never read, copied, logged, stored in the DB or sent to the UI: real orders (stage 4) are not built yet.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from ..paths import ENV_FILE

ADDRESS_KEY = "POLYMARKET_ADDRESS"


def address(env_file: Path = ENV_FILE) -> str | None:
    """The account's address (lower case), or None when .env or the key is missing or malformed."""
    v = os.environ.get(ADDRESS_KEY)
    if not v and env_file.exists():
        for line in env_file.read_text(encoding="utf8").splitlines():
            k, sep, rest = line.partition("=")
            if sep and k.strip() == ADDRESS_KEY:
                v = rest.split("#", 1)[0].strip().strip("'\"")
                break
    return v.lower() if v and re.fullmatch(r"0x[0-9a-fA-F]{40}", v) else None
