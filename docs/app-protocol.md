# GM Controller app protocol reference (Hub1, Wi-Fi)

Source: static reading of the decompiled Android app "GM Controller", package `com.gemstonehub.gemstonehub` v1.8.10. Nothing was run; no phone, hub or network was touched. Date: 2026-11-30.

Every statement is tagged:

- **[code]**: read directly from decompiled code or bytecode, with file and line.
- **[inferred]**: my interpretation of code, not proven on hardware.
- **[capture]**: already verified by packet capture (see `findings.md`).

## 0. How to read the citations

| Prefix | Location |
|---|---|
| `src/` | `<scratch>\work\src\` (the original androguard DAD decompile) |
| `src2/` | `<scratch>\work\src2\` (my re-decompile, case-collision safe; line 1 of each file is a `// CLASS L...;` header naming the real class) |
| `tmpY/` | `<scratch>\tmpY\` (a few extra classes decompiled the same way) |
| `asm Lx/y;->m` | Dalvik bytecode disassembly of that method (via `<scratch>\tools\disasm.py`) |
| `G/` | shorthand for `src/com/gemstone/gemstonehub/Activity/playDevice/gemstone/` |

`<scratch>` = the local working folder the APK was decompiled into (not part of this repository).

Two decompiler traps found and worked around:

1. **DAD drops `filled-new-array` contents.** Array literals and some `String.format` argument lists show only the first and last element (for example `j7/m.java` line 160 shows `{"Motionless", "IsoFade"}`). Every table below that comes from such an array was read from bytecode instead.
2. **Windows is case-insensitive.** Obfuscated packages contain both `Z2/E` and `Z2/e`, and both `c3` and `C3`. One overwrote the other in a plain decompile. `src2/` keeps both (`e.java` and `e__1.java`); trust the `// CLASS` header. Files that my first decompile pass wrote into `src/` for packages `A2 A3 B2 B3 C6 G3 I2 J3 M3 N3 O2 Y2 Z2 a3 b3 c3 d3 e3 k7 l7 n3` may hold the wrong class; prefer `src2/`.

## 1. Transport: how a command reaches the hub

| Step | Detail | Tag |
|---|---|---|
| Build | The app builds a hex string (two lowercase hex digits per byte, `String.format("%02x", ...)`) and puts it in a `HashMap` under the DP id as a string, e.g. `{"101": "030000..."}`. `R2.o.b(dp, value)` is only `new HashMap(); put(dp, value)`. | [code] `src/R2/o.java` 9-14 |
| Serialize | `com.alibaba.fastjson.JSON.toJSONString(map)` | [code] `src/R2/p.java` 34, `src/P2/o.java` 90 |
| Send | `IThingDevice.publishDps(json, IResultCallback)` (two-argument form) or `IThingGroup.publishDps(json, cb)` for groups. The app never calls the overload that takes a `ThingDevicePublishModeEnum`. | [code] `src/R2/p.java` 40/43, `src/P2/o.java` 96/99, `src2/Z2/z.java` 18, `src2/M3/H.java` 103-105 |
| Mode | The SDK's two-argument `AbsThingDevice.publishDps` calls `publishDpsInPipeline(dps, orderLocalCommunicationList(...), cb)`, i.e. the SDK picks the channel (LAN, BLE or cloud) from the device's communication modes. Effectively "auto". | [code] `asm Lcom/thingclips/sdk/device/presenter/AbsThingDevice;->publishDps(String, IResultCallback)` |
| Encoding | DPs 101, 102-111, 112 and 114 are raw DPs. The app hands the SDK hex text; the SDK sends raw bytes (base64 inside the v3.4 JSON). When the app reads these DPs back from the SDK cache they are hex strings again (it parses them with `Integer.parseInt(s.substring(i,i+2),16)`). | [capture] for DP 101; [code] for read-back as hex: `src2/G4/a.java` 175-188; [inferred] for 102-114 on the wire |

So for a local client: take the hex the app would build, convert to bytes, base64 it, write the DP.

## 2. DP map as used by the app (Gemstone product ids)

The app treats product ids `l4rlmt9ko5v1xq8o` and `bjr7uftmd9swzhc9` as Gemstone Wi-Fi hubs (opens `GmMainActivity`); `bo02quiit01gm0vw` is also "Gemstone" for power DP selection. Anything else is a generic Tuya lamp using DPs 1-5. [code] `src2/B2/m.java` 49-66, 79-90, `src/com/gemstone/gemstonehub/Activity/main/home/HomeDeviceAdapter.java` 22-27

| DP | Type | Written by app | Read by app | Meaning |
|---|---|---|---|---|
| 20 | bool | yes | yes | Power. [code] `src2/B2/a.java` 32/53 (home-screen switch), `src/P2/o.java` 42, `src/S2/f.java` 16, `src2/c3/k.java` 90/118 |
| 21-26 | std | **never** | never | No `"21"`..`"26"` literal exists anywhere in app code (grep over all decompiled app packages). Solid colour does not use DP 24 in this app. [code] |
| 101 | raw | yes | only as echo/ack | Command channel, see section 3. |
| 102-111 | raw | yes | yes | Ten hub-side timer slots, see section 7. [code] `src2/G4/a.java` 173-174 |
| 112 | raw | yes | yes | Strip config + firmware version + time zone, see section 6. |
| 113 | - | no | no | Not referenced. |
| 114 | raw | yes | no | IC driver upload, see section 6.3. |

## 3. DP 101 command set

All DP 101 messages start with a type byte. Byte 1 is always `00` in every message the app builds. [code, see each row]

| Type | Hex template (as built by the app) | Purpose | Sent from |
|---|---|---|---|
| `00` | `000000 RR GG BB WW 00` | Solid colour (RGBW) on all pixels | Colour wheel / static colour, Edit Color, builder editor preview |
| `03` | `030000 bgR bgG bgB bgW AN DI SP BR 03 NN` + NN x `RR GG BB WW` | Play an animated pattern | Library list, builder editor |
| `04` | `0400 NN` + NN x `HHLL` | Highlight (identify) a set of pixels; `040000` clears | Custom editor, Custom zone editor |
| `05` | `0500 SS TT II` + up to 100 data bytes | Upload one chunk of a per-pixel frame ("custom") into slot SS and show it | Custom list play, custom editor preview, timer custom picker |
| `06` | `06000000` | Reset Bluetooth name and password | Settings |
| `07` | `07000000` | Reset (erase) all timers | Settings |
| `08` | `08000000` | Controller restart | Settings |
| `0a` | `0a000000` | Factory reset command (sent by the generic settings screen's "Reset to factory default settings?") | `TuyaSettingsActivity` / settings fragment |

Types `01`, `02`, `09` are never written to DP 101. (`08` and `09` prefixes also appear on DPs 112 and 114 with different layouts.) [code] string-literal cross-reference of the whole dex, every hit listed in this section.

### 3.1 Type 00: solid colour

| Byte | Value | Meaning | Tag |
|---|---|---|---|
| 0 | `00` | type | [code] |
| 1-2 | `00 00` | constant | [code] |
| 3 | R 0-255 | red | [code] |
| 4 | G 0-255 | green | [code] |
| 5 | B 0-255 | blue | [code] |
| 6 | W 0-255 | white channel | [code] |
| 7 | `00` | constant, meaning unknown | [code] |

Builders: `src/R2/p.java` 88-94 (`"000000"` + 4 x `%02x` + `"00"`), `src2/c3/k.java` 68-76, `src/X2/c.java` 46-50.

- Throttling: `R2.p.l` sends at most one per 50 ms (`src/R2/p.java` 86); `c3.k.j` at most one per 100 ms (`src2/c3/k.java` 59). [code]
- For a group that is off, the colour-wheel screen adds `"20": true` to the same publish. [code] `src2/c3/k.java` 88-91
- `X2.c` (Edit Color screen) sends type 00 only for the three Gemstone product ids; for other products it sends `{"2":"colour","5":0}` (it computes an RGB hex string but never sends it, an app bug). [code] `src/X2/c.java` 38-52
- No separate "white" command: white is just W > 0 in type 00 (or in pattern colours). [code]

### 3.2 Type 03: pattern

| Byte | Field | Range / meaning | Tag |
|---|---|---|---|
| 0 | `03` | type | [code] |
| 1-2 | `00 00` | constant (always literal `"030000"`) | [code] `src/P2/o.java` 63 |
| 3-6 | bgR bgG bgB bgW | background colour, 0-255 each | [code] |
| 7 | animation | 0-20, see section 4 | [code] |
| 8 | direction | per-animation option index, see section 4 | [code] |
| 9 | speed | 0-255, raw slider value | [code] |
| 10 | brightness | 0-255, raw slider value | [code] |
| 11 | `03` | constant literal `"03"` | [code] `src/P2/o.java` 72, `src/R2/p.java` 22 |
| 12 | N | number of colours; the editor limits it to 1-10 | [code] `src/R2/j.java` 19/28, `src/R2/i.java` 18 |
| 13.. | N x R G B W | colour sequence | [code] |

Builders: `src/P2/o.java` 59-100 (library play, colours re-read from DB), `src/R2/p.java` 6-44 (builder editor). This confirms the layout in `findings.md` exactly. [code]

- **Bytes 1-2**: always `00 00` here. In type 04 byte 2 is the count and in type 05 byte 2 is the slot, so byte 2 looks like a per-type parameter and byte 1 is always zero. [inferred]
- **Byte 11 (`03`)**: the same `03` sits between the 8 pattern parameters and the colour count in the hub timer record (section 7, byte 25) and in downloaded pack files (section 8, offset 23, not read by the app). It is a fixed marker; its meaning is not visible in code. [code] for placement, [inferred] that it is a format/section marker.
- **`START` (V2BuilderBean.start)** is the "favourite" star. The star button toggles it (`G/builder/BuilderActivity_b.java` 121-130) and the "Favs" folder lists builders with `Start == TRUE` (`G/builder/BuilderActivity.java` 230-236). It is **not sent over Wi-Fi**. Only the BLE path packs it (10-byte header `bgR bgG bgB bgW AN DI SP BR START N`, then exactly 10 colour slots zero-padded) and sends it through `l7.N` (Bluetooth). [code] `src/R2/p.java` 45-70
- Defaults for a new builder: speed 230, brightness 255, direction 0, animation 0 (`src/com/gemstone/gemstonehub/greendao/V2BuilderBean.java` 22-35). The builder editor initialises its speed slider to 235 for a new pattern (`G/builder/newedit/NewEditBuilderActivity.java` 339). [code]

#### How speed, brightness, direction come from the UI

| Field | Control | Mapping | Tag |
|---|---|---|---|
| speed | `PercentageSeekBar` "Speed" in the library list; `EditBuilderSeekBar` "Speed" in the builder editor | Android SeekBar `min=0 max=255`; the byte is `getProgress()` unchanged. No inversion, no scaling. The label shows `value*100/255` percent. | [code] layouts `res/layout/seek_percentage*.xml`, `seek_edit_builder.xml` (`android:max="255"`); `src/com/gemstone/gemstonehub/widget/EditBuilderSeekBar.java` 38-41; `G/builder/newedit/NewEditBuilderActivity_b.java` 14 |
| brightness (byte 10) | `PercentageSeekBar` "Brightness" in the library list only | Same 0-255 raw progress. | [code] `G/builder/BuilderActivity_a.java` 28-29 |
| per-colour brightness | "Brightness" slider in the builder editor | Not byte 10. It rescales the selected colour: `ch = orig_ch * slider / max(orig R,G,B,W)`. Title becomes "Warm White" when only W is non-zero. | [code] `G/builder/newedit/NewEditBuilderActivity_a.java` 15-19, `..._c.java` 36-41 |
| direction | popup of icons | byte = position in the popup list for that animation (section 4). Changing animation resets direction to 0 if out of range. | [code] `src/R2/c.java` 23-35 |

When sent:

- Library list: on toggle of a pattern's switch, and on **release** of either slider (`onStopTrackingTouch`). [code] `G/builder/BuilderActivity_b.java` 131-190, `G/builder/BuilderActivity_a.java` 21-37
- Builder editor: on every speed slider move, on animation/direction pick; colour edits send a **type 00** preview of the colour being edited, not a pattern. [code] `NewEditBuilderActivity_b.java` 14, `R2/c.java` 35, `NewEditBuilderActivity.java` 139/147
- Turning a library pattern off sends `{"20": false}`. [code] `src/P2/o.java` 38-57
- Firmware gate: before playing animation 11 or higher the app checks the MCU firmware (Tuya OTA module type 9). Required version, dots removed: animations 11-14 need >= 168, 15-17 need >= 176, 18-20 need >= 181. If older, it shows "Firmware Upgrade Required" (the pattern is still sent). [code] `G/builder/BuilderActivity_b.java` 141-180, `G/builder/BuilderActivity.java` 80-102

### 3.3 Type 04: highlight pixels

| Byte | Value | Tag |
|---|---|---|
| 0 | `04` | [code] |
| 1 | `00` | [code] |
| 2 | N = number of pixels (0-255) | [code] |
| 3.. | N x 2-byte big-endian pixel number, **1-based** | [code] |

`040000` (N = 0) clears the highlight; sent when the selection becomes empty, when leaving the custom editor, and before naming a custom. [code] `G/custom/newedit/NewCustomEditActivity_d.java` 14-37, `G/custom/newedit/NewCustomEditActivity.java` 381, `src/S2/a.java` 62, `G/custom/newedit/zone/CustomZoneActivity.java` 102-119, `..._b.java` 21-38, `G/custom/edit/CustomEditActivity_d.java` 20-34

Used only so the user can see which physical lights they are selecting. [inferred]

### 3.4 Type 05: per-pixel frame ("custom") upload

| Byte | Value | Tag |
|---|---|---|
| 0 | `05` | [code] |
| 1 | `00` | [code] |
| 2 | SS = slot | [code] |
| 3 | TT = total chunk count | [code] |
| 4 | II = this chunk index, 0-based | [code] |
| 5.. | up to 100 data bytes = up to 25 pixels x R G B W | [code] |

- The frame is `pixelCount x (R,G,B,W)`, pixel 1 first. Total bytes = 4 x pixelCount; `TT = ceil(4*pixelCount/100)`. [code] `G/custom/CustomActivity_a.java` 117-155, `src/P2/c.java` 59-93, `G/timer/custom/GMTimerCustomActivity_a.java` 21-58
- `pixelCount` = DP 112 bytes 5-6 (hex chars 10-14). The editor refuses to start if it cannot read it. [code] `src/S2/a.java` 35-53, `G/custom/CustomActivity_a.java` 97-99
- Slot SS: position of the custom in the app's custom list (0-9, max 10 customs) when playing from the list or picking for a timer; the custom's DB index, or `0xff` (255) for an unsaved one, when previewing from the editor. [code] `G/custom/CustomActivity_a.java` 32/142, `src/P2/c.java` 30-36/81
- Flow control: chunks go one at a time. After each publish the app waits for an `onDpUpdate` whose JSON contains the exact `{"101":"<same hex>"}` it sent, then sends the next chunk. If no echo within 3 s it resends the same chunk, up to 6 sends, then reports "Failed to send data, please resend". [code] `src/U2/q_a.java` 22-33, `src/U2/n.java` 14-24, `src/S2/f_e.java` 22-33, `src/S2/g.java` 14-24
  - This implies the hub reports DP 101 back with the same bytes after accepting a chunk. [inferred]
- No separate "play slot N" command exists; every play from the list re-uploads the whole frame. Timers reference a custom by slot (section 7), and picking a custom for a timer uploads it to that slot first, so the hub must keep frames per slot. [code] for the upload; [inferred] that the hub persists slots.
- Zones (`V2CustomZoneBean`: `name`, `positions` = CSV of 1-based pixel numbers) are **app-only** selection helpers. They are never sent; they only drive type 04 highlights and bulk colouring in the editor. [code] `G/custom/newedit/NewCustomEditActivity.java` 161-187, 312-357

### 3.5 Types 06, 07, 08, 0a: maintenance

| Hex | Trigger (dialog text) | Code | Tag |
|---|---|---|---|
| `06000000` | Settings, "Reset Bluetooth name and password?" | `src2/O4/G__1.java` 47 via `src2/Z2/m.java` 25 | [code] |
| `07000000` | Settings, "Reset Timers? All the saved timers will be erased." | `src2/R1/b.java` 66 via `src2/Z2/n.java` 25 | [code] |
| `08000000` | Settings, "Restart controller? The controller will restart immediately." | `src2/J4/P0.java` 38 via `src2/Z2/o.java` 25 | [code] |
| `0a000000` | `TuyaSettingsActivity` and its fragment, "Reset to factory default settings?" | `tmpY/H1/d.java` 75, `src2/O4/G__1.java` 50 | [code] |

Dialog titles: `G/settings/GMSettingsActivity_b.java` 98-121. The Gemstone settings screen's own "Restore Factory Defaults" instead calls the Tuya SDK `resetFactory` (cloud), not DP 101. [code] `src2/D2/a.java` 24-30, `tmpY/u9/g.java` 85-86

## 4. Animation ids and directions

Name list `j7.m.c`, read from bytecode (`asm Lj7/m;-><clinit>` at 0x068c-0x06e8). The animation id is the index in this list: the animation popup is built from this array and the picked position is written to `animation`. [code] `src/R2/d.java` 21-24, `src/R2/c.java` 23-29. This matches the existing `const.py`.

Direction options per animation come from `j7.m.c(int)` (`src/j7/m.java` 238-286, arrays read from bytecode). Labels: `j7.m.d` = Right, Left, Left & Right, In, Out & In (bytecode 0x06ec-0x0708); for animation 20 the labels are `j7.m.e` (bytecode 0x070c-0x0750), chosen in `src/R2/g.java` 11-30. Icon names confirm the order (`mipmap/f_right, f_left, f_left_right, f_in, f_out_in`, `ic_iso1..ic_iso15`). [code]

| Id | Name | Direction options (byte 8) | Min MCU fw (dots removed) |
|---|---|---|---|
| 0 | Motionless | 0 only | - |
| 1 | Pulse | 0 only | - |
| 2 | Fade | 0 only | - |
| 3 | Chase | 0-4 | - |
| 4 | Marquee | 0-4 | - |
| 5 | Flow | 0-4 | - |
| 6 | Around | 0-4 | - |
| 7 | Starry | 0 only | - |
| 8 | Stack | 0 only | - |
| 9 | Ghost | 0-4 | - |
| 10 | Pacman | 0-4 | - |
| 11 | Wave | 0-4 | 168 |
| 12 | Multi Pulse | 0-4 | 168 |
| 13 | Stretch | 0-1 | 168 |
| 14 | Gradient | 0-1 | 168 |
| 15 | Spotlight | 0-1 | 176 |
| 16 | Flicker | 0-1 | 176 |
| 17 | Glitch | 0-1 | 176 |
| 18 | Fireworks | 0 only | 181 |
| 19 | Sway | 0-1 | 181 |
| 20 | IsoFade | 0-14 (spacing) | 181 |

Direction values:

| Value | 5-way animations (3-6, 9-12) | 2-way animations (13-17, 19) | IsoFade (20) |
|---|---|---|---|
| 0 | Right | Right | 1 on, 1 off |
| 1 | Left | Left | 1 on, 2 off |
| 2 | Left & Right | - | 1 on, 3 off |
| 3 | In | - | 1 on, 4 off |
| 4 | Out & In | - | 1 on, 5 off |
| 5 | - | - | 2 on, 1 off |
| 6 | - | - | 2 on, 2 off |
| 7 | - | - | 2 on, 3 off |
| 8 | - | - | 2 on, 4 off |
| 9 | - | - | 2 on, 5 off |
| 10 | - | - | 3 on, 1 off |
| 11 | - | - | 3 on, 2 off |
| 12 | - | - | 3 on, 3 off |
| 13 | - | - | 3 on, 4 off |
| 14 | - | - | 3 on, 5 off |

So the vendor DB's direction values up to 14 are IsoFade spacings. [code] Firmware minimums from section 3.2. [code]

## 5. Solid colour, white and power summary

| Action | DP write | Tag |
|---|---|---|
| Power on/off | `{"20": true/false}` | [code] `src2/B2/a.java` 32/53 |
| Solid RGBW colour | DP 101 type 00 | [code] section 3.1 |
| White only | DP 101 type 00 with R=G=B=0, W=level | [inferred] (W is just the 4th channel) |
| W slider availability | Shown only when IC type index is 5 (UCS2904) or 6 (P9412), the RGBW chips; hidden otherwise | [code] `G/editColor/EditColorActivity.java` 136-140 |
| Default IC when DP 112 unreadable | 5 (UCS2904) | [code] `G/GmMainActivity.java` 153-160, `G/settings/GMSettingsActivity.java` 30-31 |

App quirk: `P2.o.j()` parses the chip from DP 112 only when the string is **14 chars or shorter**, otherwise defaults to 5, so the library screen usually assumes UCS2904. It only affects on-screen colour previews. [code] `asm LP2/o;->j` 0x0084-0x00b4

The `lamp` screens (`TuyaLampActivity`) are for other Tuya bulbs (DPs 1-5). Not used for the Hub1. [code] `src2/B2/m.java` 59-66

## 6. DPs 112 and 114 (settings)

### 6.1 DP 112 as written by the settings screen

Template: `"080000" + %02x IC + %02x SEQ + %04x PIXELS + "000000"` (10 bytes). [code] `G/settings/GMSettingsActivity.java` 50-56

| Byte | Field | Tag |
|---|---|---|
| 0 | `08` | [code] |
| 1-2 | `00 00` | [code] |
| 3 | IC type index | [code] |
| 4 | colour order index | [code] |
| 5-6 | pixel count, big-endian | [code] |
| 7-9 | `00 00 00` | [code] |

Sent after any change of IC type, sequence or pixel count (`G/settings/GMSettingsActivity_b.java` 66-97; `src2/Z2/e__1.java` 26-30, `src2/Z2/k.java` 26-30, `src2/Z2/g__1.java` 21-25). The settings screen only exposes IC type and Sequence after five taps on "General Settings" (hidden "Advanced Settings"). [code] `GMSettingsActivity_b.java` 18-60. Pixel dialog hint "1-1000", input length argument 3. [code] `src2/Z2/l.java` 28

IC type index (`l7.a.a`, from `asm Ll7/a;-><clinit>` 0x0000-0x0028): [code]

| Index | IC |
|---|---|
| 0 | P943 |
| 1 | SM16703P |
| 2 | TM1809 |
| 3 | GW6205 |
| 4 | WS2811(UCS1903) |
| 5 | UCS2904 (default) |
| 6 | P9412 |
| 7 | UCS2903 |

Colour order index (`l7.a.b`, bytecode 0x002c-0x004c): [code]

| Index | Order |
|---|---|
| 0 | Red - Green - Blue |
| 1 | Red - Blue - Green |
| 2 | Green - Red - Blue |
| 3 | Green - Blue - Red |
| 4 | Blue - Red - Green |
| 5 | Blue - Green - Red |

Default pixel count shown before DP 112 is read: 200. [code] `GMSettingsActivity.java` 34-35

### 6.2 DP 112 as reported by the hub, plus time zone

Readers: IC = hex chars 6-8, sequence = 8-10, pixels = 10-14 (`GMSettingsActivity.java` 452-463, `src/S2/a.java` 38). `k7.f` adds: [code] `src2/k7/f.java`

| Byte | Field | Source |
|---|---|---|
| 7-11 | firmware version as 5 ASCII chars, matched against `^[0-9]+\.[0-9]+\.[0-9]+$` | `k7.f.m(7, bytes)` lines 403-421, used by `k7.f.c` 228-238 |
| 15.. | time-zone block (present when length >= 18) | `k7.f.j` 323-335, `k7.f.k` 337-385 |

Time-zone support is enabled only when that version is >= 1.9.0 (`k7.f.g` 266-274). Then the app writes DP 112 as: [code] `k7.f.d` 240-264, `M3.H.e` (`src2/M3/H.java` 101-106)

`"080000" IC SEQ PIXELS(2) "000000" "0000000000" <tz block>`, i.e. 10 config bytes, 5 zero bytes, tz block at byte 15.

Time-zone block (`k7.f.e`, lines 445-476): [code]

| Byte | Bits | Meaning |
|---|---|---|
| 0 | 7-6 | always `01` |
| 0 | 5-4 | source: 1 = phone's zone (BLE path), 2 = derived from the home's lat/lon, 3 = chosen manually |
| 0 | 3 | DST "Auto" on (transitions included) |
| 0 | 2 | currently in DST |
| 0 | 1-0 | number of transitions minus 1 (0 also when none; a single transition is dropped) |
| 1 | - | standard UTC offset in minutes / 15, signed |
| 2 | - | DST shift in minutes / 15 (60 min = 4) |
| 3.. | - | up to 4 transitions, 3 bytes big-endian each: `(utc_ms - 946684800000) / 900000`, i.e. quarter-hours since 2000-01-01 00:00 UTC, scanned up to 3 years ahead |

Source values from `src2/M3/A.java` 19, `src2/M3/z.java` 17, `src2/M3/G.java` 28-40, `src2/l7/e_e.java` 38-41. [code] The app pushes this automatically (owners/admins, device online, at most once a minute per device) when the hub's block differs from the computed one, from the home screen and settings screen. [code] `src2/M3/H.java` 146-190, 229-261, `src/com/gemstone/gemstonehub/Activity/main/MainFragmentActivity.java` 150

### 6.3 DP 114: IC driver upload

Sent only when the IC type actually changed (`if (I != J)`), right after the DP 112 write. [code] `GMSettingsActivity.java` 58-99

- File: APK asset `<IC name>_WIFI.dat` (one per IC in section 6.1). Text of space-separated hex bytes; spaces stripped; split into 208-hex-char (104-byte) pieces. [code] lines 59-87
- Each piece: `"090000" + %02x IC + %02x total + %02x index` + piece. [code] lines 90-96

| Byte | Field |
|---|---|
| 0 | `09` |
| 1-2 | `00 00` |
| 3 | IC index |
| 4 | total chunks |
| 5 | chunk index, 0-based |
| 6.. | up to 104 bytes of the driver |

Every shipped `.dat` is 1024 bytes, so 10 chunks (last one 88 bytes). [code] asset sizes. The bytes start `2D E9 F0 41` (ARM Thumb-2 `push.w {r4-r8, lr}`), so this is executable LED-timing code for the hub MCU. [inferred]

All settings writes (DP 112, then each DP 114 chunk) go through one queue: publish, wait for the SDK `onSuccess`, then the next; on error resend. [code] `src2/Z2/z.java` 14-20, `src2/Z2/y.java` 12-41, `src2/G3/t.java` 36-45

`v4.05(skp)-221123-2.bin` / `v4.06(skp)-221201.bin` are Bluetooth (Telink-style UUID `00010203-...-1912`) OTA images used only by the BLE settings screen. Wi-Fi firmware updates use the Tuya cloud OTA (module type 0 = Wi-Fi, 9 = MCU). [code] `src2/G3/l.java` 18-73, `G/settings/GMSettingsActivity.java` 241-253

## 7. Timers: stored on the hub, DPs 102-111

Timers are **not** Tuya cloud timers. Each of up to 10 timers is a 90-byte raw record in its own DP: slot `n` (1-10) lives in DP `101 + n` (102-111). [code] `src2/k7/g.java` 29-33 (`a = String.format("%d", n + 101)`), `src2/G4/a.java` 173-174, `G/timer/GMTimerActivity_b.java` 33-34 (lowest free slot, max 10)

Writer `k7.g.toString()`, read from bytecode (`asm Lk7/g;->toString` 0x0000-0x0496) because DAD garbles it. Reader: `src2/G4/a.java` 166-350. [code]

| Byte | Field | Values |
|---|---|---|
| 0 | type | `07` |
| 1 | `00` | writer constant; old records carried the sun code here (reader uses byte 1 if byte 89 is absent) |
| 2 | d | unknown, default 0, preserved |
| 3 | f | unknown, default 0, preserved |
| 4 | e = action | 1 = pattern or single colour, 2 = custom slot, 3 = accepted by reader with a pattern payload (meaning unknown) |
| 5 | g = slot number | 1-10; 0 = empty |
| 6 | `00` | constant |
| 7 | start month | 1-12 |
| 8 | start day | 1-31 |
| 9 | start hour | 0-23, **25 = sunrise, 26 = sunset** |
| 10 | start minute | 0-59 |
| 11 | `63` | constant 99 |
| 12 | end month | |
| 13 | end day | |
| 14 | end hour | 0-23, 25 = sunrise, 26 = sunset |
| 15 | end minute | |
| 16 | day mask | bit0 Mon, bit1 Tue, bit2 Wed, bit3 Thu, bit4 Fri, bit5 Sat, bit6 Sun; 127 every day, 31 weekdays, 0 once, 128 "every year" (date mode) |
| 17-20 | bgR bgG bgB bgW | pattern background |
| 21 | animation | 0-20 (reader forces > 20 to 0) |
| 22 | direction | |
| 23 | speed | |
| 24 | brightness | |
| 25 | `03` | constant |
| 26 | colour count | 0-10 |
| 27-66 | 10 x R G B W | unused slots zero |
| 67 | enabled | 1/0 |
| 68 | custom slot | used when action = 2 |
| 69-88 | name | UTF-8, 20 bytes, zero padded |
| 89 | c = schedule kind | 0 = daily/weekday times, 1 = date range (month/day used) |

- For action 2 (custom), bytes 17-66 are all zero. [code] bytecode 0x00f6-0x010e
- Sunrise/sunset: the editor writes 25/26 directly into the hour bytes (`src2/C6/W0.java` 28-34, `src2/C6/X0.java` 38-44). The reader also understands a legacy encoding with byte 89 (or byte 1) = 2..7: 2 start sunrise, 3 end sunrise, 4 start sunset, 5 end sunset, 6 sunrise to sunset, 7 sunset to sunrise (`src2/G4/a.java` 271-298). [code] Display strings "ON Sunrise", "OFF Sunset" (`G4/a.java` 312-338). [code]
- Save: the edit screen forces enabled = 1 and publishes `{"<dp>": "<hex>"}`; it then waits for the hub's report and resends every 3 s, up to 3 retries, then "Failed to set timer". [code] `G/timer/edit/GMTimerEditActivity_a.java` 25-30, `src2/e3/g__1.java` 26, `src2/e3/h_a.java` 15-30
- Enable switch in the list rewrites the whole record with byte 67 changed. [code] `tmpY/Y/j.java` 146-147
- Delete writes `"0700000001" + zeros` (89 bytes, slot 0 = empty) to that timer's DP. [code] `src2/B3/f__1.java` 17
- Reset all: DP 101 `07000000`. [code] section 3.5
- Picking a custom for a timer uploads its frame (type 05) to slot = its list position, then stores that slot in byte 68. [code] `G/timer/custom/GMTimerCustomActivity_a.java` 15-70, `G/timer/edit/GMTimerEditActivity.java` 227-235
- Location: before opening timers the app calls `ThingSdk.setLatAndLong(home lat, lon)` and warns "The location must be set for sunrise and sunset to work properly." No DP carries lat/lon. [code] `G/GmMainActivity.java` 170-173, 311-318. How the hub learns its location is not visible. [inferred: from Tuya cloud]

## 8. Pattern packs: Download, Install, Re-Write

- Index: plain HTTPS GET via okhttp to `https://gemstonelights.com/download/?view=json`, parsed as a JSON array of `{category_name, files:[{title, filename, icon, link, url}]}`. [code] `G/download/DownloadActivity.java` 158-161, `src/W2/j.java` 39, `G/bean/DownloadFilesBean.java`, `G/bean/FileBean.java`
- File: okhttp GET of each file's `url`, saved to `<external files>/GemstoneLights_Download/<filename>`. [code] `src/W2/l.java` 10-28, `src/W2/m.java` 24-45
- **Install and Re-Write run the same code** (re-download and import; an existing folder with the same name is replaced after a prompt). Neither sends anything to the hub. [code] `G/download/DownloadActivity_d.java` 16-21, `DownloadActivity.java` 34-47, 58-104
- File name: 2 decimal digits = folder icon id (must be < 97), rest = folder name, `.dat` stripped. Names starting `pix_` are rejected ("Can't support custom right now"). [code] `DownloadActivity.java` 194-207
- Content: text, space-separated hex bytes, CR/LF ignored. Records of 65 bytes: [code] `DownloadActivity.java` 222-264

| Offset | Field |
|---|---|
| 0-14 | pattern name, 15 bytes |
| 15-18 | bgR bgG bgB bgW |
| 19 | animation |
| 20 | direction |
| 21 | speed |
| 22 | brightness |
| 23 | not read (presumably `03`, the marker of section 3.2) |
| 24 | colour count |
| 25-64 | 10 x R G B W |

Note: this contradicts `findings.md`, which says pack download rides the Tuya mtop SDK and "Re-Write" re-pushes to the hub. In 1.8.10 code it is ordinary okhttp to gemstonelights.com and nothing goes to the hub. [code]

## 9. What the hub reports back (state the app reads)

| DP | Read where | Use |
|---|---|---|
| 20 | home and room adapters, builder listener | on/off state [code] `HomeDeviceAdapter.java` 25, `src2/R2/p_e.java` 21 |
| 101 | `onDpUpdate` in custom/upload presenters | only as the per-chunk acknowledgement (exact echo); never parsed for "now playing" [code] section 3.4 |
| 102-111 | timer list | timer records [code] section 7 |
| 112 | main, settings, custom, timer screens | IC, colour order, pixel count, firmware version, time zone [code] section 6 |

No code reads anything that says which pattern or custom is playing. [code] If the hub pushes DP 101 reports for every accepted command (the type 05 ack logic implies it does at least for 05), a local listener could track the last command sent by any client, including the phone app. [inferred, needs a capture]

## 10. Bluetooth variants (for completeness)

The `bluetooth/` screens build similar payloads but send them through `l7.N` over BLE with different framing (pattern header carries `START`, fixed 10 colour slots; custom header `slot, ceil(pixels/4)` then 14 zero bytes then RGBW). Not used on the Wi-Fi Hub1. [code] `src/R2/p.java` 45-70, `src/P2/c.java` 38-55

## 11. What this means for the Home Assistant integration

All [inferred]; each needs a hardware check before shipping.

1. Solid colour: the app never touches DPs 21-24. DP 101 type 00 (`00 00 00 R G B W 00`) gives true RGBW with an independent white channel; it could replace HSV-on-DP-24 and enable an RGBW colour mode.
2. Effects: expose direction per animation (table in section 4) instead of a free 0-255 number, including IsoFade spacing 0-14; warn or hide animations 11-20 on old MCU firmware.
3. Schedules: timers live on the hub in DPs 102-111 with a fully known 90-byte format, sunrise/sunset included. HA can list, toggle, create and delete them locally.
4. Per-pixel "custom" frames (type 05, 25 pixels per chunk, echo-acknowledged) allow arbitrary static per-pixel scenes from HA, plus type 04 to identify pixels. Needs a send-wait-for-echo loop, not the current fixed write gap.
5. Read DP 112 for diagnostics (IC type, colour order, pixel count, firmware version, time zone). Do not write DP 112/114 casually: DP 114 uploads executable driver code. Maintenance buttons are cheap: restart `08000000`, reset timers `07000000`.

Also: pattern packs can be fetched directly from `https://gemstonelights.com/download/?view=json` and parsed (65-byte records), with no phone DB pull.

## 12. Uncertain / could not determine

1. Meaning of byte 1 (always `00`) in every DP 101 type, and of bytes 1-2 in type 03. Byte 2 is a parameter in types 04/05, so it may be a sub-address or zone; not provable from the app.
2. Meaning of the `03` marker (pattern byte 11, timer byte 25, pack offset 23) and the trailing `00` of type 00.
3. Speed direction (whether 255 is fastest). The app passes the slider through unchanged and shows it as a percentage, which suggests higher = faster, but the hub decides.
4. Whether the hub echoes DP 101 for types 00/03/04/06-0a, and whether it pushes DP 101 unsolicited (status queries do not return it, per `findings.md`).
5. Whether custom frames persist per slot across power cycles, and what slot `0xff` (editor preview) does.
6. How the hub gets its location for sunrise/sunset.
7. Timer bytes 2-3 (`d`, `f`), action 3, and the constant 99 at byte 11.
8. Hub-reported DP 112 bytes 0-2 and 12-14; the version-at-byte-7 rule is from the parser only.
9. Exact effect of `0a000000` and `06000000` on the hub; whether `0a000000` is honoured on Hub1 firmware.
10. Exact pixel-count limit (dialog hint says 1-1000; input-length argument 3 suggests 999).
11. Whether DPs 102-114 are returned by a local v3.4 status query.
12. The SDK's exact channel order for the "auto" publish (LAN before cloud is likely, not traced through `orderLocalCommunicationList`).
13. Group publishes (`IThingGroup.publishDps`) route through the SDK group model; I did not trace whether that is LAN or cloud.
