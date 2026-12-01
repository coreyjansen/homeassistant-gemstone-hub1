#!/usr/bin/env python3
"""Play a Gemstone pattern on the hub by writing its base64 blob to DP 101.

Reads patterns from gemstone-patterns.json (pre-exported, 1,389 patterns). No
app or cloud needed at play time. Needs: pip install tinytuya + credentials
(see creds.example.json).

Examples:
  python play_pattern.py list                        # all patterns
  python play_pattern.py list christmas              # filter
  python play_pattern.py play "Christmas-1" "Candycane"
  python play_pattern.py play-name "Candycane"       # first match on name only
  python play_pattern.py off

How a pattern blob is built (if you want to make your own) is documented in
../docs/findings.md. gemstone-patterns.json already has every built-in pattern.
"""
from __future__ import annotations

import json
import os
import sys

from _creds import device, load_creds

HERE = os.path.dirname(os.path.abspath(__file__))


def load_patterns() -> list[dict]:
    for path in (
        os.path.join(HERE, "..", "gemstone-patterns.json"),
        os.path.join(HERE, "gemstone-patterns.json"),
        "gemstone-patterns.json",
    ):
        if os.path.exists(path):
            return json.load(open(path, encoding="utf-8"))
    raise SystemExit("gemstone-patterns.json not found")


def main() -> None:
    if len(sys.argv) < 2:
        print(__doc__)
        return
    cmd = sys.argv[1]
    pats = load_patterns()

    if cmd == "list":
        filt = sys.argv[2].lower() if len(sys.argv) > 2 else ""
        for p in pats:
            if filt in p["folder"].lower() or filt in p["name"].lower():
                print(f'{p["folder"]:<24} | {p["name"]}')
        return

    d = device(load_creds())

    if cmd == "off":
        print(d.set_value(20, False).get("dps"))
    elif cmd == "play":
        folder, name = sys.argv[2], sys.argv[3]
        match = [
            p
            for p in pats
            if p["folder"].lower() == folder.lower()
            and p["name"].lower() == name.lower()
        ]
        if not match:
            raise SystemExit("pattern not found")
        d.set_value(20, True)
        print("playing", match[0]["folder"], "/", match[0]["name"])
        print(d.set_value(101, match[0]["dp101"]).get("dps"))
    elif cmd == "play-name":
        name = sys.argv[2]
        match = [p for p in pats if p["name"].lower() == name.lower()]
        if not match:
            raise SystemExit("pattern not found")
        d.set_value(20, True)
        print("playing", match[0]["folder"], "/", match[0]["name"])
        print(d.set_value(101, match[0]["dp101"]).get("dps"))
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
