#!/usr/bin/env python3
"""
Gemstone Hub1 (gen 1) local pattern control for Home Assistant / scripts.

Patterns are written to Tuya local DP 101 as a base64 blob:
  blob = [0x03, 0x00, 0x00, bgR, bgG, bgB, bgW, anim, direction, speed, brightness, 0x03, pieceCount]
         + pieceCount * (R, G, B, W)
  dp101 = base64(blob)

Other DPs (basic control):
  20 on/off | 21 mode white/colour | 22 brightness 0-1000 | 23 color temp | 24 colour HSV hex

Usage:
  python gemstone_patterns.py list [filter]
  python gemstone_patterns.py play "Folder" "Pattern name"
  python gemstone_patterns.py export patterns.json
  python gemstone_patterns.py off
Credentials come from gemstone-hub1.local.json next to this file.
"""
import sys, os, json, base64, sqlite3

HERE = os.path.dirname(os.path.abspath(__file__))
CFG = json.load(open(os.path.join(HERE, "gemstone-hub1.local.json")))
DB = os.environ.get("GEM_DB", os.path.join(HERE, "GMSTONE-DB.db"))

def build_blob(bg, anim, direction, speed, bright, pieces):
    b = bytearray([3, 0, 0, bg[0], bg[1], bg[2], bg[3],
                   anim & 0xff, direction & 0xff, speed & 0xff, bright & 0xff, 3, len(pieces)])
    for (r, g, bl, w) in pieces:
        b += bytes([r & 0xff, g & 0xff, bl & 0xff, w & 0xff])
    return base64.b64encode(bytes(b)).decode()

def load_patterns(db_path):
    con = sqlite3.connect(db_path); cur = con.cursor()
    folders = {fid: name.replace("\x00", "").strip()
               for fid, name in cur.execute("SELECT _id,FOLDER_NAME FROM V2_FOLDER_BEAN")}
    out = []
    builders = cur.execute("SELECT _id,FOLDER_ID,BUILDER_NAME,BACKGROUND_RED,BACKGROUND_GREEN,"
                           "BACKGROUND_BLUE,BACKGROUND_WHITE,ANIMATION,ANIMATION_SPEED,DIRECTION,"
                           "BRIGHTNESS,START FROM V2_BUILDER_BEAN").fetchall()
    for row in builders:
        bid, fid, name = row[0], row[1], row[2].replace("\x00", "").strip()
        pcs = cur.execute("SELECT RED,GREEN,BLUE,WHITE FROM V2_BUILDER_PIECE_BEAN "
                          "WHERE BUILDER_ID=? ORDER BY _id", (bid,)).fetchall()
        if not pcs:
            continue
        blob = build_blob(row[3:7], row[7], row[9], row[8], row[10], pcs)
        out.append({"folder": folders.get(fid, str(fid)), "name": name, "dp101": blob})
    con.close()
    return out

def device():
    import tinytuya
    d = tinytuya.Device(CFG["id"], CFG["ip_lan"], CFG["key"], version=3.4)
    d.set_socketPersistent(True); d.set_socketTimeout(6)
    return d

def main():
    if len(sys.argv) < 2:
        print(__doc__); return
    cmd = sys.argv[1]
    if cmd == "list":
        filt = (sys.argv[2].lower() if len(sys.argv) > 2 else "")
        for p in load_patterns(DB):
            if filt in p["folder"].lower() or filt in p["name"].lower():
                print(f'{p["folder"]:<22} | {p["name"]}')
    elif cmd == "export":
        pats = load_patterns(DB)
        json.dump(pats, open(sys.argv[2], "w"), indent=1)
        print(f"exported {len(pats)} patterns -> {sys.argv[2]}")
    elif cmd == "play":
        folder, name = sys.argv[2], sys.argv[3]
        pats = [p for p in load_patterns(DB)
                if p["folder"].lower() == folder.lower() and p["name"].lower() == name.lower()]
        if not pats:
            print("not found"); return
        d = device()
        r = d.set_value(101, pats[0]["dp101"])
        print("played:", pats[0]["folder"], "/", pats[0]["name"], "->", r.get("dps") if isinstance(r, dict) else r)
    elif cmd == "off":
        print(device().set_value(20, False))
    elif cmd == "on":
        print(device().set_value(20, True))
    else:
        print(__doc__)

if __name__ == "__main__":
    main()
