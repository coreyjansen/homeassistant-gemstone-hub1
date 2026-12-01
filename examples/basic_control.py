#!/usr/bin/env python3
"""Basic local control of the Gemstone Hub1 (gen 1) over Tuya v3.4.

Needs: pip install tinytuya   and a gemstone-hub1.local.json (see creds.example.json).

Examples:
  python basic_control.py status
  python basic_control.py on
  python basic_control.py off
  python basic_control.py brightness 50          # percent
  python basic_control.py color 255 0 0          # R G B (solid colour)
  python basic_control.py white 70               # warm/bright white at 70%

Data points (see ../docs/findings.md):
  20 on/off | 21 mode white|colour | 22 brightness 0-1000 | 23 color temp | 24 colour HSV hex
"""
from __future__ import annotations

import colorsys
import sys

from _creds import device, load_creds


def pct_to_tuya(pct: float) -> int:
    return max(10, min(1000, round(pct / 100 * 1000)))


def rgb_to_dp24(r: int, g: int, b: int) -> str:
    """RGB (0-255) -> Tuya v3.4 colour string HHHHSSSSVVVV (hue 0-360, sat/val 0-1000)."""
    h, s, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
    hue = round(h * 360)
    sat = round(s * 1000)
    val = round(v * 1000)
    return f"{hue:04x}{sat:04x}{val:04x}"


def main() -> None:
    if len(sys.argv) < 2:
        print(__doc__)
        return
    d = device(load_creds())
    cmd = sys.argv[1]

    if cmd == "status":
        s = d.status()
        print(s.get("dps") if isinstance(s, dict) else s)
    elif cmd == "on":
        print(d.set_value(20, True).get("dps"))
    elif cmd == "off":
        print(d.set_value(20, False).get("dps"))
    elif cmd == "brightness":
        pct = float(sys.argv[2])
        d.set_value(20, True)
        print(d.set_value(22, pct_to_tuya(pct)).get("dps"))
    elif cmd == "white":
        pct = float(sys.argv[2]) if len(sys.argv) > 2 else 100
        d.set_value(20, True)
        d.set_value(21, "white")
        print(d.set_value(22, pct_to_tuya(pct)).get("dps"))
    elif cmd == "color":
        r, g, b = (int(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4]))
        d.set_value(20, True)
        d.set_value(21, "colour")
        print(d.set_value(24, rgb_to_dp24(r, g, b)).get("dps"))
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
