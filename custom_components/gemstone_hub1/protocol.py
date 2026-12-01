"""Pure protocol helpers for the first-generation Gemstone Lights hub (Hub1).

The hub speaks Tuya local v3.4. This module knows nothing about networking or
Home Assistant; it only converts between Python values and data point payloads.

Data points:
    20  power (bool)
    21  mode, "white" or "colour"
    22  brightness, 10-1000
    23  colour temperature
    24  colour, 12 hex chars HHHHSSSSVVVV (hue 0-360, sat 0-1000, val 0-1000)
    26  countdown
    101 raw message, write-only base64 blob; the first byte is the message type

DP 101 message types:
    0x00  live colour: one solid RGBW colour with a real white channel
          (encode_live_color, decode_live_color)
    0x03  pattern: an animated colour sequence (see Pattern)
    0x08  restart the controller: 08 00 00 00 (encode_restart). Taken from the
          vendor app's code and confirmed on a real hub.

Live colour layout (DP 101 type 0x00, base64 encoded, 8 bytes):
    offset 0     0x00                  message type
    offset 1-2   0x00 0x00             reserved
    offset 3-6   R G B W               colour, each channel 0-255
    offset 7     0x00                  reserved
There is no brightness field; dim by scaling the channels (scale_rgbw).

Pattern blob layout (DP 101 type 0x03, base64 encoded):
    offset 0     0x03                  message type (format marker)
    offset 1-2   0x00 0x00             reserved
    offset 3-6   bgR bgG bgB bgW       background colour
    offset 7     animation id
    offset 8     direction
    offset 9     speed
    offset 10    brightness
    offset 11    0x03                  section marker
    offset 12    N                     number of colour pieces
    offset 13    N x (R, G, B, W)      colour sequence the animation scrolls
"""

from __future__ import annotations

import base64
import binascii
import math
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

DP_POWER = 20
DP_MODE = 21
DP_BRIGHTNESS = 22
DP_COLOR_TEMP = 23
DP_COLOR = 24
DP_COUNTDOWN = 26
DP_PATTERN = 101

MODE_WHITE = "white"
MODE_COLOUR = "colour"

TUYA_MIN_BRIGHTNESS = 10
TUYA_MAX_BRIGHTNESS = 1000

# Largest colour count observed in the vendor library; the hub's real limit is unknown.
MAX_PATTERN_COLORS = 10

RGBW = tuple[int, int, int, int]

_BLOB_MARKER = 0x03
_SECTION_MARKER = 0x03
_HEADER_LEN = 13
# The blob stores the colour count in one byte.
_MAX_BLOB_COLORS = 255

_LIVE_MARKER = 0x00
_LIVE_LEN = 8

_RESTART_MARKER = 0x08

_HA_MIN_BRIGHTNESS = 1
_HA_MAX_BRIGHTNESS = 255

_HSV_RE = re.compile(r"[0-9a-fA-F]{12}")

# Every bad input raises ValueError, wrong types included, so callers handle a
# single exception type. That is why TRY004 (prefer TypeError) is suppressed.


def _check_byte(value: Any, what: str) -> int:
    """Return value if it is an int in 0-255, else raise ValueError."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{what} must be an int 0-255, got {value!r}")  # noqa: TRY004
    if not 0 <= value <= 255:
        raise ValueError(f"{what} must be in 0-255, got {value}")
    return value


def _check_rgbw(value: Any, what: str) -> RGBW:
    """Validate a 4-channel colour and return it as a tuple."""
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise ValueError(f"{what} must be a 4-tuple (R, G, B, W), got {value!r}")  # noqa: TRY004
    if len(value) != 4:
        raise ValueError(
            f"{what} must have 4 channels (R, G, B, W), got {len(value)}: {value!r}"
        )
    r, g, b, w = (
        _check_byte(channel, f"{what} channel {label}")
        for channel, label in zip(value, "RGBW", strict=True)
    )
    return (r, g, b, w)


def _to_rgbw(value: Any, what: str) -> RGBW:
    """Accept a 3-tuple (RGB, white = 0) or a 4-tuple (RGBW)."""
    if (
        not isinstance(value, (str, bytes))
        and isinstance(value, Sequence)
        and len(value) == 3
    ):
        value = (*value, 0)
    return _check_rgbw(value, what)


@dataclass(frozen=True, slots=True)
class Pattern:
    """One DP 101 pattern.

    The dataclass accepts 1-255 colours so that any blob the hub format can carry
    decodes cleanly. Use Pattern.build() for user input; it also enforces
    MAX_PATTERN_COLORS.
    """

    colors: tuple[RGBW, ...]
    animation: int = 0
    direction: int = 0
    speed: int = 128
    brightness: int = 255
    background: RGBW = (0, 0, 0, 0)

    def __post_init__(self) -> None:
        colors = self.colors
        if isinstance(colors, (str, bytes)) or not isinstance(colors, Iterable):
            raise ValueError(  # noqa: TRY004
                f"colors must be a sequence of RGBW tuples, got {colors!r}"
            )
        checked = tuple(
            _check_rgbw(color, f"colors[{index}]") for index, color in enumerate(colors)
        )
        if not 1 <= len(checked) <= _MAX_BLOB_COLORS:
            raise ValueError(
                f"a pattern needs 1-{_MAX_BLOB_COLORS} colours, got {len(checked)}"
            )
        object.__setattr__(self, "colors", checked)
        object.__setattr__(
            self, "background", _check_rgbw(self.background, "background")
        )
        for field_name in ("animation", "direction", "speed", "brightness"):
            _check_byte(getattr(self, field_name), field_name)

    @classmethod
    def build(
        cls,
        colors: Iterable[Sequence[int]],
        animation: int = 0,
        direction: int = 0,
        speed: int = 128,
        brightness: int = 255,
        background: Sequence[int] = (0, 0, 0, 0),
    ) -> Pattern:
        """Build a pattern from user input.

        Colours and background may be RGB 3-tuples (white channel 0) or RGBW
        4-tuples. Enforces 1 <= len(colors) <= MAX_PATTERN_COLORS.
        """
        if isinstance(colors, (str, bytes)) or not isinstance(colors, Iterable):
            raise ValueError(  # noqa: TRY004
                f"colors must be a list of RGB or RGBW tuples, got {colors!r}"
            )
        rgbw = tuple(
            _to_rgbw(color, f"colors[{index}]") for index, color in enumerate(colors)
        )
        if not rgbw:
            raise ValueError("a pattern needs at least one colour")
        if len(rgbw) > MAX_PATTERN_COLORS:
            raise ValueError(
                f"a pattern can have at most {MAX_PATTERN_COLORS} colours, got {len(rgbw)}"
            )
        return cls(
            colors=rgbw,
            animation=animation,
            direction=direction,
            speed=speed,
            brightness=brightness,
            background=_to_rgbw(background, "background"),
        )

    def to_bytes(self) -> bytes:
        """Return the raw (not base64) DP 101 blob."""
        blob = bytearray(
            [
                _BLOB_MARKER,
                0x00,
                0x00,
                *self.background,
                self.animation,
                self.direction,
                self.speed,
                self.brightness,
                _SECTION_MARKER,
                len(self.colors),
            ]
        )
        for color in self.colors:
            blob.extend(color)
        return bytes(blob)

    def encode(self) -> str:
        """Return the base64 string to write to DP 101."""
        return base64.b64encode(self.to_bytes()).decode("ascii")

    @classmethod
    def decode(cls, dp101: str) -> Pattern:
        """Parse a base64 DP 101 string.

        Raises ValueError on bad base64, bad markers or a length that does not
        match the colour count. Does not enforce MAX_PATTERN_COLORS.
        """
        blob = _b64decode(dp101, "pattern blob")
        if len(blob) < _HEADER_LEN:
            raise ValueError(
                f"pattern blob is too short: {len(blob)} bytes, header needs {_HEADER_LEN}"
            )
        if blob[0] != _BLOB_MARKER:
            raise ValueError(
                f"pattern blob has wrong format marker 0x{blob[0]:02x} at offset 0, "
                f"expected 0x{_BLOB_MARKER:02x}"
            )
        if blob[1] != 0 or blob[2] != 0:
            raise ValueError(
                f"pattern blob has non-zero reserved bytes 0x{blob[1]:02x} 0x{blob[2]:02x} "
                "at offsets 1-2"
            )
        if blob[11] != _SECTION_MARKER:
            raise ValueError(
                f"pattern blob has wrong section marker 0x{blob[11]:02x} at offset 11, "
                f"expected 0x{_SECTION_MARKER:02x}"
            )
        count = blob[12]
        expected = _HEADER_LEN + 4 * count
        if len(blob) != expected:
            raise ValueError(
                f"pattern blob length {len(blob)} does not match {count} colours "
                f"(expected {expected} bytes)"
            )
        colors = tuple(
            (blob[i], blob[i + 1], blob[i + 2], blob[i + 3])
            for i in range(_HEADER_LEN, expected, 4)
        )
        return cls(
            colors=colors,
            animation=blob[7],
            direction=blob[8],
            speed=blob[9],
            brightness=blob[10],
            background=(blob[3], blob[4], blob[5], blob[6]),
        )


def _b64decode(dp101: Any, what: str) -> bytes:
    """Decode a base64 DP 101 string, raising ValueError on bad input."""
    if not isinstance(dp101, str):
        raise ValueError(  # noqa: TRY004
            f"{what} must be a base64 string, got {type(dp101).__name__}"
        )
    try:
        return base64.b64decode(dp101.strip(), validate=True)
    except (binascii.Error, ValueError) as err:
        raise ValueError(f"{what} is not valid base64: {err}") from err


def encode_live_color(rgbw: Sequence[int]) -> str:
    """Return the base64 DP 101 live colour message (type 0x00).

    rgbw is a 4-tuple (R, G, B, W) of ints 0-255. For example red (255, 0, 0, 0) is
    "AAAA/wAAAAA=".
    """
    r, g, b, w = _check_rgbw(rgbw, "live colour")
    blob = bytes([_LIVE_MARKER, 0x00, 0x00, r, g, b, w, 0x00])
    return base64.b64encode(blob).decode("ascii")


def encode_restart() -> str:
    """Return the base64 DP 101 restart message (type 0x08): "CAAAAA==".

    The bytes 08 00 00 00 come from the vendor app's code. Confirmed on a real
    hub: it drops off the network for about 5 seconds and comes back on its own.
    """
    return base64.b64encode(bytes([_RESTART_MARKER, 0x00, 0x00, 0x00])).decode("ascii")


def decode_live_color(dp101: str) -> RGBW:
    """Parse a base64 DP 101 live colour message into (R, G, B, W).

    Raises ValueError on bad base64, a length other than 8 bytes, a message
    type other than 0x00 or non-zero reserved bytes.
    """
    blob = _b64decode(dp101, "live colour")
    if len(blob) != _LIVE_LEN:
        raise ValueError(
            f"live colour length {len(blob)} is wrong, expected {_LIVE_LEN} bytes"
        )
    if blob[0] != _LIVE_MARKER:
        raise ValueError(
            f"live colour has wrong message type 0x{blob[0]:02x} at offset 0, "
            f"expected 0x{_LIVE_MARKER:02x}"
        )
    if blob[1] != 0 or blob[2] != 0 or blob[7] != 0:
        raise ValueError(
            f"live colour has non-zero reserved bytes 0x{blob[1]:02x} 0x{blob[2]:02x} "
            f"0x{blob[7]:02x} at offsets 1, 2 and 7"
        )
    return (blob[3], blob[4], blob[5], blob[6])


def scale_rgbw(rgbw: Sequence[int], brightness: int) -> RGBW:
    """Scale every channel of an RGBW colour by brightness / 255.

    brightness is Home Assistant's 1-255. Channels are rounded, but a channel
    that is on stays at least 1, so dimming never turns a channel fully off.
    """
    color = _check_rgbw(rgbw, "colour")
    if (
        isinstance(brightness, bool)
        or not isinstance(brightness, int)
        or not 1 <= brightness <= 255
    ):
        raise ValueError(f"brightness must be an int 1-255, got {brightness!r}")
    r, g, b, w = (
        max(1, round(channel * brightness / 255)) if channel else 0 for channel in color
    )
    return (r, g, b, w)


def _finite(value: Any, what: str) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{what} must be a number, got {value!r}")  # noqa: TRY004
    try:
        number = float(value)
    except (TypeError, ValueError) as err:
        raise ValueError(f"{what} must be a number, got {value!r}") from err
    if not math.isfinite(number):
        raise ValueError(f"{what} must be finite, got {value!r}")
    return number


def _clamp(value: float, low: int, high: int) -> int:
    return max(low, min(high, round(value)))


def encode_hsv(hue: float, saturation: float, value: int) -> str:
    """Encode a DP 24 colour.

    hue 0-360 and saturation 0-100 use Home Assistant's hs_color scale; value is
    the Tuya 0-1000 scale. Out-of-range inputs are clamped. Returns 12 lowercase
    hex chars, for example red is "000003e803e8".
    """
    h = _clamp(_finite(hue, "hue"), 0, 360)
    s = _clamp(_finite(saturation, "saturation") * 10, 0, 1000)
    v = _clamp(_finite(value, "value"), 0, 1000)
    return f"{h:04x}{s:04x}{v:04x}"


def decode_hsv(raw: str) -> tuple[float, float, int]:
    """Decode a DP 24 colour into (hue 0-360, saturation 0-100, value 0-1000).

    Raises ValueError unless raw is exactly 12 hex chars. Fields outside the
    documented ranges are clamped rather than rejected.
    """
    if not isinstance(raw, str):
        raise ValueError(f"colour must be a 12 char hex string, got {raw!r}")  # noqa: TRY004
    text = raw.strip()
    if not _HSV_RE.fullmatch(text):
        raise ValueError(f"colour must be 12 hex chars HHHHSSSSVVVV, got {raw!r}")
    h = min(int(text[0:4], 16), 360)
    s = min(int(text[4:8], 16), 1000)
    v = min(int(text[8:12], 16), 1000)
    return float(h), s / 10, v


def brightness_to_tuya(brightness: int) -> int:
    """Map Home Assistant brightness 1-255 to Tuya 10-1000 (clamped, monotonic)."""
    ha = _clamp(
        _finite(brightness, "brightness"), _HA_MIN_BRIGHTNESS, _HA_MAX_BRIGHTNESS
    )
    span_ha = _HA_MAX_BRIGHTNESS - _HA_MIN_BRIGHTNESS
    span_tuya = TUYA_MAX_BRIGHTNESS - TUYA_MIN_BRIGHTNESS
    return TUYA_MIN_BRIGHTNESS + round((ha - _HA_MIN_BRIGHTNESS) * span_tuya / span_ha)


def tuya_to_brightness(value: int) -> int:
    """Map Tuya brightness 10-1000 to Home Assistant 1-255 (clamped, monotonic)."""
    tuya = _clamp(_finite(value, "value"), TUYA_MIN_BRIGHTNESS, TUYA_MAX_BRIGHTNESS)
    span_ha = _HA_MAX_BRIGHTNESS - _HA_MIN_BRIGHTNESS
    span_tuya = TUYA_MAX_BRIGHTNESS - TUYA_MIN_BRIGHTNESS
    return _HA_MIN_BRIGHTNESS + round(
        (tuya - TUYA_MIN_BRIGHTNESS) * span_ha / span_tuya
    )


def rgb_to_rgbw(rgb: tuple[int, int, int]) -> RGBW:
    """Return (r, g, b, 0)."""
    r, g, b = rgb
    return (r, g, b, 0)
