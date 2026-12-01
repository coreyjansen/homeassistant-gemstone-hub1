# Gemstone Hub1 (gen 1) — reverse engineering findings

Date: 2026-11-30. Target: a spare Gemstone **Hub1** ("GM Controller") owned by the author. Goal: get it into Home Assistant, patterns included.

Secrets (device id, local key) are in `gemstone-hub1.local.json` in this folder. **Never commit it, never paste the key in chat or notes.**

## Summary (lead)

- Local Tuya key extracted and confirmed working.
- **Everything works locally, patterns included.** The hub speaks local Tuya v3.4 on the LAN. Basic control and the full animated patterns are all local DP writes — no cloud needed.
- **Patterns = DP 101**, a base64 blob. Decoded the blob format and built a generator that reproduces the app's exact bytes, so all 1,159 built-in patterns can be played from Home Assistant.

Earlier in the session I wrongly concluded patterns were cloud-only. That was because the app controls over local Tuya but the pattern payload is sent on DP 101, which the normal status query does not return, and the command is assembled in native code (invisible to Java/Frida hooks). Packet-capturing the local socket and decrypting it with the key revealed the truth.

## Device / network

| Item | Value |
|---|---|
| App name | GM Controller (Hub1 / gen 1, app `com.gemstonehub.gemstonehub`) |
| LAN IP | `<hub ip>` (whatever your router assigned) |
| Protocol | **Tuya local v3.4** (NOT 3.3) |
| Port | TCP 6668 |
| Product id | `l4rlmt9ko5v1xq8o` |
| Firmware offered | 1.9.1 (declined — a firmware update can rotate the local key) |

## Data points

| DP | Meaning | Notes |
|---|---|---|
| 20 | on/off (bool) | works locally |
| 21 | mode: `white` / `colour` | works |
| 22 | brightness 0–1000 | works |
| 23 | color temp | present |
| 24 | colour, 12-hex HSV `HHHHSSSSVVVV` | works (e.g. red `000003e803e8`) |
| 26 | countdown | present |
| **101** | **pattern blob (base64)** | **write-only; not returned by status query. This is the pattern channel.** |

## DP 101 pattern blob format (decoded)

`dp101 = base64(blob)` where blob is:

```
offset 0 : 0x03            constant (format marker)
offset 1 : 0x00 0x00       constant / reserved
offset 3 : bgR bgG bgB bgW background colour (RGBW, 0-255 each)
offset 7 : anim            animation id (library uses 0-20; id 0 covers 576 patterns; id-to-name mapping unknown)
offset 8 : direction       mostly 0; library values go up to 14
offset 9 : speed           0-255
offset 10: brightness      0-255
offset 11: 0x03            constant
offset 12: pieceCount      number of colour pieces N
offset 13: N x (R,G,B,W)   the repeating colour sequence the animation scrolls
```

Verified by regenerating captured blobs byte-for-byte (Barbie World, Barbie Land, Live Your Dream, Barbie & Ken all matched their database rows). Turning patterns off = set DP 20 false.

The app stores every pattern in its own SQLite DB (`GMSTONE-DB.db`, copied into this folder): 60 folders, 1,160 builders, 5,183 colour pieces. `gemstone_patterns.py` reads that DB and builds the DP 101 blob for any pattern.

## Tools delivered (in this folder)

- **`gemstone_patterns.py`** — generate/play patterns locally. Usage:
  - `python gemstone_patterns.py list [filter]` — list patterns (e.g. `list christmas`).
  - `python gemstone_patterns.py play "Christmas-1" "Candycane"` — play a pattern (writes DP 101).
  - `python gemstone_patterns.py off` / `on` — DP 20.
  - `python gemstone_patterns.py export out.json` — dump every pattern's blob.
  - Needs `pip install tinytuya`. Reads credentials from `gemstone-hub1.local.json` and patterns from `GMSTONE-DB.db`.
- **`gemstone-patterns.json`** — all patterns pre-exported as `{folder, name, dp101}` (1,389 after adding the holiday + sports packs on 2026-11-30). Drop-in for Home Assistant.
- **`GMSTONE-DB.db`** — the app's pattern database (no secrets, pattern definitions only).

## Home Assistant setup

1. **Add the hub with LocalTuya** (HACS): device id + local key from `gemstone-hub1.local.json`, IP `<hub ip>`, protocol **3.4**.
2. **Basic light:** map DP 20 (switch), 22 (brightness, scale 0-1000), 24 (colour), 21 (mode), 23 (color temp). Gives on/off, dimming, solid colour, white.
3. **Patterns:** add DP 101 as a manual/raw string datapoint (or control it via the LocalTuya `set_dp` service). To play a pattern, set DP 101 to that pattern's base64 string from `gemstone-patterns.json`. Build a dropdown (input_select of pattern names) + an automation that calls `localtuya.set_dp` with the matching blob, and an "off" that sets DP 20 false. Each pattern is one local command, instant.
   - Example service call: `localtuya.set_dp` with `dp: 101`, `value: "<base64 from gemstone-patterns.json>"`.

## Downloading new pattern packs (holiday, sports, etc.)

The app's "Download" screen offers extra pattern packs (Holidays, Sports, Kids, Best Of, etc.), each with **Install** (not yet added) or **Re-Write** (re-download + re-push to hub). Installed 2026-11-30: all Holidays packs (Halloween 2026/2024, Christmas Movies, Easter Eggs, Hanukkah, Juneteenth, Valentines, Holidays 2023/2025, Friday the 13th) and the new Sports packs (Super Bowl LVIII, F1). The library went from 60 folders / 1,160 patterns to **72 folders / 1,390 patterns**.

**How the download works (corrected):** an earlier version of these notes said the pack download rides the Tuya SDK. Reading the app's code shows otherwise: it is a plain HTTPS GET of a public JSON index at `https://www.gemstonelights.com/download/?view=json`, then one small text file per pack. Installing a pack sends nothing to the hub. The Home Assistant integration downloads the same packs directly (see `packs.py` and section 8 of `app-protocol.md`), so no phone is needed to get new patterns.

## Method recap (for another hub)

Key extraction uses Frida on a rooted phone:
- **frida 17** injects cleanly; **frida 16** crashes this app. Run the hook via the frida-tools CLI (`python -m frida_tools.repl -U -p <pid> -l hook.js`). Hook `com.thingclips.smart.sdk.bean.DeviceBean.getLocalKey` + `Java.choose`.
- Hub must be on its real power supply to pair (5V USB browns out → "query timer timeout"). Pair in the app, not Android Bluetooth.
- Pattern capture (only needed to re-derive the format, already done here): tcpdump on the phone's wlan0 for host `<hub> and port 6668`, force the app to reconnect to catch the 3.4 handshake, toggle a pattern, then decrypt with the local key (a small script built on tinytuya's message parser). The format above is reusable, so another hub only needs key extraction + LocalTuya; patterns use the same DP 101 scheme.

## Getting the local key by account login (no rooted phone at run time)

Status 2026-11-30: verified end to end. `tools/gemstone_cloud_key.py` signed in to a real account and returned the same local key the Frida method gave.

The GM Controller app (1.8.10, ThingClips SDK) talks to the Tuya OEM mobile API at `https://a1-us.iotbing.com/api.json`. Every request carries `sign = HMAC-SHA256(key, "k1=v1||k2=v2||...")` over the sorted signed parameters (`postData` is replaced by a shuffled MD5 of itself).

| Input | Where it comes from |
|---|---|
| App key, app secret | `THING_SMART_APPKEY` / `THING_SMART_SECRET` meta-data in `AndroidManifest.xml` (`aapt2 dump xmltree`) |
| Cert SHA-256 | APK signing certificate, colon-separated upper-case hex (`apksigner verify --print-certs`) |
| BMP key (32 chars) | Hidden in `assets/t_s.bmp`, decoded by native code. Read from the running app's memory with Frida: scan for the app secret and take the string in front of it |
| chKey (8 hex) | Return value of `SecureNativeApi.getChKey(context, appKey)`. Constant per app. Must be sent and signed, or the cloud answers `SING_VALIDATE_FALED_4` |

- HMAC key = `package_certSha256_bmpKey_appSecret` (confirmed: it reproduces a signature captured from the app byte-for-byte).
- The app also encrypts `postData` (`et=3`, AES key = first 16 hex of `HMAC-SHA256(key=requestId, msg=hmacKey + "_" + ecode)`), but the cloud still accepts unencrypted requests, so the script skips that.
- These values are the same for every user of the app, so extraction is a one-time job. They are stored in `gemstone-oem.local.json` (git-ignored). An app update that changes the signing certificate or BMP would need a re-extract.

Login flow used by the script: `tuya.m.user.email.token.create` (returns an RSA public key) then `tuya.m.user.email.password.login` with `RSA(md5(password))`, then `tuya.m.location.list` and `tuya.m.my.group.device.list`, whose device records include `localKey`.
