"""Shared credential loader for the example scripts.

Looks for hub credentials in this order:
  1. the path in the GEM_CREDS environment variable
  2. ./gemstone-hub1.local.json  (next to where you run the script)
  3. ../gemstone-hub1.local.json

The JSON must contain at least: {"id": "...", "key": "...", "ip_lan": "10.x.x.x"}
A template is in creds.example.json. The real file holds the SECRET local key —
never commit it.
"""
from __future__ import annotations

import json
import os


def load_creds() -> dict:
    candidates = []
    if os.environ.get("GEM_CREDS"):
        candidates.append(os.environ["GEM_CREDS"])
    candidates += [
        "gemstone-hub1.local.json",
        os.path.join("..", "gemstone-hub1.local.json"),
    ]
    for path in candidates:
        if os.path.exists(path):
            c = json.load(open(path, encoding="utf-8"))
            missing = [k for k in ("id", "key", "ip_lan") if k not in c]
            if missing:
                raise SystemExit(f"{path} is missing keys: {missing}")
            return c
    raise SystemExit(
        "No credentials found. Create gemstone-hub1.local.json "
        "(see creds.example.json) or set GEM_CREDS=/path/to/creds.json"
    )


def device(creds: dict):
    import tinytuya

    d = tinytuya.Device(creds["id"], creds["ip_lan"], creds["key"], version=3.4)
    d.set_socketPersistent(True)
    d.set_socketTimeout(5)
    return d
