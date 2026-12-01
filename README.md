# Gemstone Lights Hub1 for Home Assistant

Local control of a **first-generation Gemstone Lights hub** ("GM Controller") from
Home Assistant: on/off, colour, true RGBW white, and the animated patterns. Commands
go straight to the hub over your LAN. No cloud is needed at run time.

This is for the older, Tuya-based **Hub1**. For the newer Hub2, see
[xagon0/ha-gemstone-lights](https://github.com/xagon0/ha-gemstone-lights). The two hubs
use completely different protocols.

> **Unofficial.** This project is not affiliated with, endorsed by, or supported by
> Gemstone Lights or Tuya. It was built by reverse engineering one hub (firmware
> offered 1.9.1, app 1.8.10) and may break with a firmware or app update. Use it at
> your own risk.

## Install

Requires **Home Assistant 2026.2 or later**.

### One click (recommended)

[![Open your Home Assistant instance and open a repository in the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=coreyjansen&repository=homeassistant-gemstone-hub1&category=integration)

1. Click the button. It opens this repository in your own Home Assistant.
2. This is a custom repository, so Home Assistant offers to add it first. Accept.
3. Select **Download**, then restart Home Assistant.
4. Continue with [Set up](#set-up).

The button opens the **Marketplace** on Home Assistant 2026.11 and later. On older
versions, use this one, which opens HACS (HACS must already be installed):

[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=coreyjansen&repository=homeassistant-gemstone-hub1&category=integration)

### Add the custom repository by hand

1. Open **Settings → Marketplace** (Home Assistant 2026.11 and later) or **HACS** (older).
2. Open the three-dot menu in the top right and choose **Custom repositories**.
3. Repository: `https://github.com/coreyjansen/homeassistant-gemstone-hub1`. Type: **Integration**. Select **Add**.
4. Search for **Gemstone Lights Hub1**, select **Download**, then restart Home Assistant.

### Manual

1. Download the latest release from the [releases page](https://github.com/coreyjansen/homeassistant-gemstone-hub1/releases).
2. Copy the `custom_components/gemstone_hub1` folder into `<config>/custom_components/`.
3. Restart Home Assistant.

### Update and remove

- **Update:** the Marketplace or HACS shows an update when a new release is published.
- **Remove:** delete the hub under **Settings → Devices & Services**, then remove the
  integration in the Marketplace or HACS (or delete the folder), and restart.

## Set up

**Settings → Devices & Services → Add Integration → Gemstone Lights Hub1**, then pick one:

- **Sign in with Gemstone account** (easiest). Enter the email and password of the
  Gemstone Lights app and the account's phone country code (1 for the US and Canada).
  Home Assistant fetches the hub's device id and local key from the Gemstone cloud.
  The email and password are used once and are not stored. The cloud is not contacted
  again after setup.
- **Enter device ID and local key**, if you already have them.

**Finding the hub's address.** Leave **Host** empty and Home Assistant searches for the
hub. It listens a few seconds for the hub's own broadcast, then scans for TCP port 6668
and checks each open address with the local key, so only your hub can match.

- If the hub is on the same network as Home Assistant, nothing else is needed.
- If it is on another subnet (a separate IoT VLAN, say), put that network in
  **Network to search**, for example `192.168.20.0/24`.
- Only private IPv4 networks of up to 1024 addresses are accepted.
- Give the hub a fixed address in your router. The address found is stored like a typed one.

## What you get

| Entity / action | Does |
|---|---|
| Light | On/off, brightness, solid colour, white, RGBW colour with a true white channel. Effects are the app's 21 animations by name (Motionless, Pulse, Fade, Chase, ...). |
| Library folder / Library pattern selects | Browse and play the bundled patterns (1,389 in 72 folders), plus downloaded packs and your own file. |
| Direction select | Direction of the running pattern (Right, Left, Left & Right, In, Out & In; the spacing for IsoFade). Options follow the animation. Never turns the lights on. |
| Effect speed number | 0-255, re-applies a running pattern. |
| Update pattern library button | Downloads every pack from the Gemstone Lights website into the library. No restart needed. |
| Restart controller button | Reboots the hub. It drops off the network for about 5 seconds. |
| `gemstone_hub1.play_library_pattern` | Play by `pattern` name, optional `folder`. |
| `gemstone_hub1.play_pattern` | Build a pattern from `colors`, `animation`, `speed`, `direction`, `brightness`, `background`. |
| `gemstone_hub1.send_raw_pattern` | Write a raw `dp101` base64 blob. |
| `gemstone_hub1.update_library` | Same as the Update pattern library button. Returns `packs`, `patterns`, `failed` and `library_patterns`. |

## Good to know

- **"Now playing" is what Home Assistant last sent.** The hub never reports which
  pattern is running, so a pattern started from the phone app is not shown.
- **`rgb_color` and colour names use the RGBW path**, so pure white lights the white
  channel. `hs_color` and `xy_color` use the hub's HSV colour.
- **New packs:** press **Update pattern library**. It fetches the public pack list from
  gemstonelights.com and downloads each pack. Only that site is contacted, with a
  generic User-Agent, and only when you press the button. Your own patterns can go in
  `<config>/gemstone_hub1/patterns.json` and are merged on top.
- **Key changed after a firmware update?** Use **Reconfigure** and sign in again, or
  enter the new key by hand.
- **Account sign-in** uses the Gemstone app's own Tuya cloud API credentials, built into
  `oem.py`. An app update that changes them would need a new release. Manual entry keeps
  working regardless.
- **Do not enable debug logging for `tinytuya`.** That library can write the local key
  to the log. This integration never logs it.

## Not supported

- Timers and schedules stored on the hub. Use Home Assistant automations.
- Per-pixel "custom" scenes and zones.
- Changing hub settings (LED chip type, pixel count, colour order).
- Music mode, firmware updates, first-time pairing.

## How it works

The hub speaks **local Tuya v3.4** on TCP 6668.

| DP | Meaning |
|---|---|
| 20 | on/off |
| 21 | mode `white` / `colour` |
| 22 | brightness 10-1000 |
| 24 | colour, 12-hex HSV `HHHHSSSSVVVV` |
| **101** | commands as a base64 blob, write-only. First byte is the type: `00` live RGBW colour, `03` pattern, `08` restart. |

A pattern blob is `03 00 00 bgR bgG bgB bgW animation direction speed brightness 03 N`
followed by N × `R G B W`.

- [docs/findings.md](docs/findings.md): how the hub was reverse engineered.
- [docs/app-protocol.md](docs/app-protocol.md): the app's full command set, read from its code.

## Scripts (no Home Assistant)

```bash
pip install tinytuya
cp creds.example.json gemstone-hub1.local.json   # then fill in id / key / ip_lan
cd examples
python basic_control.py status
python basic_control.py color 255 0 0
python play_pattern.py play "Christmas-1" "Candycane"
```

`gemstone-hub1.local.json` holds your hub's **secret local key** and is git-ignored.
Never commit it. `tools/gemstone_cloud_key.py` fetches the key by account sign-in from
the command line; it needs the app credentials in a local `gemstone-oem.local.json`.

## Development

```bash
pip install -r requirements-test.txt
ruff check custom_components tests
pytest
```

The Home Assistant tests run as-is on Linux. On Windows they also need empty `fcntl.py`
and `resource.py` stub modules in the venv's site-packages.

## License

[MIT](LICENSE). Gemstone Lights is a trademark of its owner. Pattern names and colour
data come from the vendor's public pattern packs.
