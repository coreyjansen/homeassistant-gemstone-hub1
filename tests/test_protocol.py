"""Tests for custom_components/gemstone_hub1/protocol.py (no Home Assistant needed)."""

from __future__ import annotations

import base64
import dataclasses
import itertools
import json
import sys
from pathlib import Path

import pytest

# Make tests/_pure.py importable whatever pytest's rootdir or import mode.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from _pure import ROOT_PATTERNS_JSON, protocol

Pattern = protocol.Pattern

KNOWN_VECTOR = "AwAAAAAAAAAA5v8DA/8AAAD/AAAA////AA=="


def _real_blobs() -> list[str]:
    data = json.loads(ROOT_PATTERNS_JSON.read_text(encoding="utf-8"))
    return [row["dp101"] for row in data]


def _blob(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


# --- constants ---------------------------------------------------------------


def test_constants() -> None:
    assert (protocol.DP_POWER, protocol.DP_MODE, protocol.DP_BRIGHTNESS) == (20, 21, 22)
    assert (protocol.DP_COLOR_TEMP, protocol.DP_COLOR, protocol.DP_COUNTDOWN) == (
        23,
        24,
        26,
    )
    assert protocol.DP_PATTERN == 101
    assert (protocol.MODE_WHITE, protocol.MODE_COLOUR) == ("white", "colour")
    assert (protocol.TUYA_MIN_BRIGHTNESS, protocol.TUYA_MAX_BRIGHTNESS) == (10, 1000)
    assert protocol.MAX_PATTERN_COLORS == 10


# --- pattern encode / decode -------------------------------------------------


def test_real_library_round_trips_byte_for_byte() -> None:
    blobs = _real_blobs()
    assert len(blobs) == 1389
    failures = [blob for blob in blobs if Pattern.decode(blob).encode() != blob]
    assert failures == []


def test_known_vector() -> None:
    pattern = Pattern.decode(KNOWN_VECTOR)
    assert pattern.animation == 0
    assert pattern.direction == 0
    assert pattern.speed == 0xE6
    assert pattern.brightness == 255
    assert pattern.colors == ((255, 0, 0, 0), (255, 0, 0, 0), (255, 255, 255, 0))
    assert pattern.background == (0, 0, 0, 0)
    assert pattern.encode() == KNOWN_VECTOR


def test_encode_layout() -> None:
    pattern = Pattern(
        colors=((1, 2, 3, 4), (5, 6, 7, 8)),
        animation=9,
        direction=10,
        speed=11,
        brightness=12,
        background=(13, 14, 15, 16),
    )
    raw = base64.b64decode(pattern.encode())
    assert raw == bytes(
        [3, 0, 0, 13, 14, 15, 16, 9, 10, 11, 12, 3, 2, 1, 2, 3, 4, 5, 6, 7, 8]
    )
    assert Pattern.decode(pattern.encode()) == pattern


def test_defaults() -> None:
    pattern = Pattern(colors=((1, 2, 3, 4),))
    assert (
        pattern.animation,
        pattern.direction,
        pattern.speed,
        pattern.brightness,
    ) == (
        0,
        0,
        128,
        255,
    )
    assert pattern.background == (0, 0, 0, 0)


def test_lists_are_normalised_to_tuples() -> None:
    pattern = Pattern(colors=[[1, 2, 3, 4], [5, 6, 7, 8]], background=[0, 0, 0, 1])
    assert pattern.colors == ((1, 2, 3, 4), (5, 6, 7, 8))
    assert isinstance(pattern.colors, tuple)
    assert all(isinstance(color, tuple) for color in pattern.colors)
    assert pattern.background == (0, 0, 0, 1)
    assert isinstance(pattern.background, tuple)
    hash(pattern)


def test_decode_accepts_more_than_max_colours() -> None:
    count = 40
    raw = bytes([3, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 3, count]) + bytes(range(4 * count))
    pattern = Pattern.decode(_blob(raw))
    assert len(pattern.colors) == count
    assert pattern.encode() == _blob(raw)


def test_decode_accepts_255_colours() -> None:
    raw = bytes([3, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 3, 255]) + bytes(4 * 255)
    assert len(Pattern.decode(_blob(raw)).colors) == 255


def test_decode_tolerates_surrounding_whitespace() -> None:
    assert Pattern.decode(f"  {KNOWN_VECTOR}\n") == Pattern.decode(KNOWN_VECTOR)


def test_replace_revalidates() -> None:
    pattern = Pattern.decode(KNOWN_VECTOR)
    faster = dataclasses.replace(pattern, speed=200)
    assert faster.speed == 200
    assert faster.colors == pattern.colors
    with pytest.raises(ValueError, match="speed"):
        dataclasses.replace(pattern, speed=256)
    with pytest.raises(ValueError, match="colours"):
        dataclasses.replace(pattern, colors=())


def test_pattern_is_frozen() -> None:
    pattern = Pattern.decode(KNOWN_VECTOR)
    with pytest.raises(dataclasses.FrozenInstanceError):
        pattern.speed = 1  # type: ignore[misc]


# --- build -------------------------------------------------------------------


def test_build_accepts_rgb_and_rgbw() -> None:
    pattern = Pattern.build(
        [(255, 0, 0), (0, 255, 0, 10)],
        animation=3,
        direction=1,
        speed=200,
        brightness=180,
        background=(1, 2, 3),
    )
    assert pattern.colors == ((255, 0, 0, 0), (0, 255, 0, 10))
    assert pattern.background == (1, 2, 3, 0)
    assert (
        pattern.animation,
        pattern.direction,
        pattern.speed,
        pattern.brightness,
    ) == (
        3,
        1,
        200,
        180,
    )


def test_build_defaults_match_dataclass() -> None:
    assert Pattern.build([(1, 2, 3)]) == Pattern(colors=((1, 2, 3, 0),))


def test_build_accepts_max_colours() -> None:
    colors = [(i, i, i) for i in range(protocol.MAX_PATTERN_COLORS)]
    assert len(Pattern.build(colors).colors) == protocol.MAX_PATTERN_COLORS


def test_build_rejects_more_than_max_colours() -> None:
    colors = [(i, i, i) for i in range(protocol.MAX_PATTERN_COLORS + 1)]
    with pytest.raises(ValueError, match="at most 10"):
        Pattern.build(colors)


def test_build_rejects_empty() -> None:
    with pytest.raises(ValueError, match="at least one"):
        Pattern.build([])


@pytest.mark.parametrize(
    "color",
    [
        (1, 2),
        (1, 2, 3, 4, 5),
        "red",
        7,
        (256, 0, 0),
        (-1, 0, 0),
        (1.0, 0, 0),
        (True, 0, 0),
    ],
)
def test_build_rejects_bad_colours(color: object) -> None:
    with pytest.raises(ValueError):
        Pattern.build([color])


def test_build_rejects_bad_background() -> None:
    with pytest.raises(ValueError, match="background"):
        Pattern.build([(1, 2, 3)], background=(0, 0))


# --- validation --------------------------------------------------------------


@pytest.mark.parametrize("field", ["animation", "direction", "speed", "brightness"])
@pytest.mark.parametrize("value", [-1, 256, 1.5, "1", None, True, False])
def test_scalar_fields_validated(field: str, value: object) -> None:
    with pytest.raises(ValueError, match=field):
        Pattern(colors=((0, 0, 0, 0),), **{field: value})


@pytest.mark.parametrize("field", ["animation", "direction", "speed", "brightness"])
@pytest.mark.parametrize("value", [0, 255])
def test_scalar_field_bounds_accepted(field: str, value: int) -> None:
    assert getattr(Pattern(colors=((0, 0, 0, 0),), **{field: value}), field) == value


def test_empty_colours_rejected() -> None:
    with pytest.raises(ValueError, match="1-255 colours"):
        Pattern(colors=())


def test_more_than_255_colours_rejected() -> None:
    with pytest.raises(ValueError, match="1-255 colours"):
        Pattern(colors=((0, 0, 0, 0),) * 256)


def test_dataclass_allows_more_than_max_colours() -> None:
    assert len(Pattern(colors=((0, 0, 0, 0),) * 11).colors) == 11


@pytest.mark.parametrize(
    "color",
    [
        (0, 0, 0),
        (0, 0, 0, 0, 0),
        (0, 0, 0, 256),
        (0, 0, -1, 0),
        (0, 0, 0, True),
        (0, 0, 0.0, 0),
        "abcd",
        None,
    ],
)
def test_bad_colour_rejected(color: object) -> None:
    with pytest.raises(ValueError, match=r"colors\[0\]"):
        Pattern(colors=(color,))  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "background", [(0, 0, 0), (0, 0, 0, 300), (False, 0, 0, 0), None]
)
def test_bad_background_rejected(background: object) -> None:
    with pytest.raises(ValueError, match="background"):
        Pattern(colors=((0, 0, 0, 0),), background=background)  # type: ignore[arg-type]


def test_colours_must_be_a_sequence() -> None:
    with pytest.raises(ValueError, match="colors"):
        Pattern(colors=None)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="colors"):
        Pattern(colors="ffff")  # type: ignore[arg-type]


# --- decode errors -----------------------------------------------------------


@pytest.mark.parametrize(
    "bad", ["not base64!!", "AwAAAAAAAAAA5v8DA/8AAAD/AAAA////AA=", "A", "@@@@"]
)
def test_decode_rejects_malformed_base64(bad: str) -> None:
    with pytest.raises(ValueError, match="base64"):
        Pattern.decode(bad)


@pytest.mark.parametrize("bad", [None, 123, b"AwAA"])
def test_decode_rejects_non_string(bad: object) -> None:
    with pytest.raises(ValueError):
        Pattern.decode(bad)  # type: ignore[arg-type]


def test_decode_rejects_wrong_format_marker() -> None:
    raw = bytearray(base64.b64decode(KNOWN_VECTOR))
    raw[0] = 0x04
    with pytest.raises(ValueError, match="format marker"):
        Pattern.decode(_blob(bytes(raw)))


def test_decode_rejects_wrong_section_marker() -> None:
    raw = bytearray(base64.b64decode(KNOWN_VECTOR))
    raw[11] = 0x02
    with pytest.raises(ValueError, match="section marker"):
        Pattern.decode(_blob(bytes(raw)))


def test_decode_rejects_nonzero_reserved_bytes() -> None:
    raw = bytearray(base64.b64decode(KNOWN_VECTOR))
    raw[2] = 0x01
    with pytest.raises(ValueError, match="reserved"):
        Pattern.decode(_blob(bytes(raw)))


def test_decode_rejects_truncated_blob() -> None:
    raw = base64.b64decode(KNOWN_VECTOR)
    with pytest.raises(ValueError, match="length"):
        Pattern.decode(_blob(raw[:-1]))


def test_decode_rejects_trailing_bytes() -> None:
    raw = base64.b64decode(KNOWN_VECTOR)
    with pytest.raises(ValueError, match="length"):
        Pattern.decode(_blob(raw + b"\x00"))


def test_decode_rejects_short_header() -> None:
    raw = base64.b64decode(KNOWN_VECTOR)
    with pytest.raises(ValueError, match="too short"):
        Pattern.decode(_blob(raw[:12]))
    with pytest.raises(ValueError, match="too short"):
        Pattern.decode("")


def test_decode_rejects_zero_colours() -> None:
    raw = bytes([3, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 3, 0])
    with pytest.raises(ValueError, match="colours"):
        Pattern.decode(_blob(raw))


# --- HSV (DP 24) ---------------------------------------------------------------


def test_hsv_red_vector() -> None:
    assert protocol.encode_hsv(0, 100, 1000) == "000003e803e8"
    assert protocol.decode_hsv("000003e803e8") == (0.0, 100.0, 1000)


def test_hsv_is_lowercase_twelve_chars() -> None:
    raw = protocol.encode_hsv(300, 55.5, 999)
    assert raw == raw.lower()
    assert len(raw) == 12
    assert raw == "012c022b03e7"


@pytest.mark.parametrize(
    ("hue", "sat", "val"),
    [(0, 0, 0), (360, 100, 1000), (120, 50, 500), (241, 12.3, 10), (17, 99.9, 1)],
)
def test_hsv_round_trip(hue: float, sat: float, val: int) -> None:
    assert protocol.decode_hsv(protocol.encode_hsv(hue, sat, val)) == (
        pytest.approx(hue),
        pytest.approx(sat),
        val,
    )


def test_hsv_round_trip_all_raw_values() -> None:
    for h in range(0, 361, 7):
        for s in range(0, 1001, 37):
            raw = f"{h:04x}{s:04x}{(h * 3) % 1001:04x}"
            assert protocol.encode_hsv(*protocol.decode_hsv(raw)) == raw


def test_hsv_rounds_fractional_input() -> None:
    assert protocol.encode_hsv(119.6, 50.04, 499.6) == protocol.encode_hsv(120, 50, 500)


def test_hsv_clamps() -> None:
    assert protocol.encode_hsv(-10, -5, -1) == "000000000000"
    assert protocol.encode_hsv(400, 150, 5000) == "016803e803e8"


def test_decode_hsv_clamps_out_of_range_fields() -> None:
    assert protocol.decode_hsv("ffffffffffff") == (360.0, 100.0, 1000)


def test_decode_hsv_accepts_uppercase() -> None:
    assert protocol.decode_hsv("000003E803E8") == (0.0, 100.0, 1000)


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "000003e803e",
        "000003e803e8a",
        "000003e803eg",
        "0x0003e803e8",
        "+00003e803e8",
        "0_0003e803e8",
    ],
)
def test_decode_hsv_rejects_malformed(bad: str) -> None:
    with pytest.raises(ValueError):
        protocol.decode_hsv(bad)


@pytest.mark.parametrize("bad", [None, 12, b"000003e803e8"])
def test_decode_hsv_rejects_non_string(bad: object) -> None:
    with pytest.raises(ValueError):
        protocol.decode_hsv(bad)  # type: ignore[arg-type]


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), "red", None, True])
def test_encode_hsv_rejects_non_numbers(bad: object) -> None:
    with pytest.raises(ValueError):
        protocol.encode_hsv(bad, 50, 500)  # type: ignore[arg-type]


# --- brightness ----------------------------------------------------------------


def test_brightness_endpoints() -> None:
    assert protocol.brightness_to_tuya(1) == 10
    assert protocol.brightness_to_tuya(255) == 1000
    assert protocol.tuya_to_brightness(10) == 1
    assert protocol.tuya_to_brightness(1000) == 255


def test_brightness_round_trip_stable() -> None:
    assert protocol.tuya_to_brightness(protocol.brightness_to_tuya(255)) == 255
    assert protocol.tuya_to_brightness(protocol.brightness_to_tuya(1)) == 1
    for value in range(1, 256):
        assert protocol.tuya_to_brightness(protocol.brightness_to_tuya(value)) == value


def test_brightness_clamps() -> None:
    assert protocol.brightness_to_tuya(0) == 10
    assert protocol.brightness_to_tuya(-50) == 10
    assert protocol.brightness_to_tuya(300) == 1000
    assert protocol.tuya_to_brightness(0) == 1
    assert protocol.tuya_to_brightness(5) == 1
    assert protocol.tuya_to_brightness(5000) == 255


def test_brightness_monotonic() -> None:
    to_tuya = [protocol.brightness_to_tuya(value) for value in range(257)]
    assert to_tuya == sorted(to_tuya)
    assert all(10 <= value <= 1000 for value in to_tuya)
    # Strictly increasing over the valid HA range.
    valid = to_tuya[1:256]
    assert all(a < b for a, b in itertools.pairwise(valid))

    to_ha = [protocol.tuya_to_brightness(value) for value in range(1101)]
    assert to_ha == sorted(to_ha)
    assert all(1 <= value <= 255 for value in to_ha)


# --- rgb -------------------------------------------------------------------------


def test_rgb_to_rgbw() -> None:
    assert protocol.rgb_to_rgbw((10, 20, 30)) == (10, 20, 30, 0)


# --- live colour (DP 101 type 0x00) ----------------------------------------------

# Sent to the real hub and echoed back unchanged.
LIVE_VECTORS = [
    ((255, 0, 0, 0), "AAAA/wAAAAA="),
    ((0, 0, 0, 255), "AAAAAAAA/wA="),
    ((0, 0, 255, 128), "AAAAAAD/gAA="),
]


@pytest.mark.parametrize(("rgbw", "dp101"), LIVE_VECTORS)
def test_live_color_vectors(rgbw: tuple[int, int, int, int], dp101: str) -> None:
    assert protocol.encode_live_color(rgbw) == dp101
    assert protocol.decode_live_color(dp101) == rgbw


def test_live_color_layout() -> None:
    raw = base64.b64decode(protocol.encode_live_color((1, 2, 3, 4)))
    assert raw == bytes([0, 0, 0, 1, 2, 3, 4, 0])


def test_encode_restart() -> None:
    """The restart message is DP 101 type 0x08: 08 00 00 00."""
    assert protocol.encode_restart() == "CAAAAA=="
    assert base64.b64decode(protocol.encode_restart()) == bytes([8, 0, 0, 0])


def test_live_color_accepts_lists_and_returns_tuple() -> None:
    assert protocol.encode_live_color([9, 8, 7, 6]) == protocol.encode_live_color(
        (9, 8, 7, 6)
    )
    decoded = protocol.decode_live_color(protocol.encode_live_color([9, 8, 7, 6]))
    assert decoded == (9, 8, 7, 6)
    assert isinstance(decoded, tuple)


def test_live_color_round_trips_channels() -> None:
    for value in range(256):
        rgbw = (value, 255 - value, value // 2, (value * 7) % 256)
        assert protocol.decode_live_color(protocol.encode_live_color(rgbw)) == rgbw


def test_decode_live_color_tolerates_surrounding_whitespace() -> None:
    assert protocol.decode_live_color("  AAAA/wAAAAA=\n") == (255, 0, 0, 0)


@pytest.mark.parametrize(
    "rgbw",
    [
        (0, 0, 0),
        (0, 0, 0, 0, 0),
        (0, 0, 0, 256),
        (0, -1, 0, 0),
        (True, 0, 0, 0),
        (0, 0, 0, False),
        (0, 0, 1.0, 0),
        (0, "1", 0, 0),
        "abcd",
        b"abcd",
        None,
        7,
    ],
)
def test_encode_live_color_rejects_bad_input(rgbw: object) -> None:
    with pytest.raises(ValueError, match="live colour"):
        protocol.encode_live_color(rgbw)  # type: ignore[arg-type]


@pytest.mark.parametrize("bad", ["not base64!!", "AAAA/wAAAAA", "A", "@@@@"])
def test_decode_live_color_rejects_malformed_base64(bad: str) -> None:
    with pytest.raises(ValueError, match="base64"):
        protocol.decode_live_color(bad)


@pytest.mark.parametrize("bad", [None, 123, b"AAAA/wAAAAA="])
def test_decode_live_color_rejects_non_string(bad: object) -> None:
    with pytest.raises(ValueError, match="base64 string"):
        protocol.decode_live_color(bad)  # type: ignore[arg-type]


@pytest.mark.parametrize("length", [0, 7, 9, 13])
def test_decode_live_color_rejects_wrong_length(length: int) -> None:
    with pytest.raises(ValueError, match="length"):
        protocol.decode_live_color(_blob(bytes(length)))


def test_decode_live_color_rejects_pattern_blob() -> None:
    raw = bytes([3, 0, 0, 255, 0, 0, 0, 0])
    with pytest.raises(ValueError, match="message type 0x03"):
        protocol.decode_live_color(_blob(raw))
    with pytest.raises(ValueError, match="length"):
        protocol.decode_live_color(KNOWN_VECTOR)


@pytest.mark.parametrize("offset", [1, 2, 7])
def test_decode_live_color_rejects_nonzero_reserved_bytes(offset: int) -> None:
    raw = bytearray(8)
    raw[offset] = 0x01
    with pytest.raises(ValueError, match="reserved"):
        protocol.decode_live_color(_blob(bytes(raw)))


def test_pattern_decode_rejects_live_color() -> None:
    with pytest.raises(ValueError, match="too short"):
        Pattern.decode("AAAA/wAAAAA=")


# --- scale_rgbw --------------------------------------------------------------------


def test_scale_rgbw_full_brightness_is_identity() -> None:
    assert protocol.scale_rgbw((255, 128, 1, 0), 255) == (255, 128, 1, 0)


def test_scale_rgbw_rounds() -> None:
    # 200 * 64 / 255 = 50.2, 100 * 64 / 255 = 25.1, 255 * 128 / 255 = 128.
    assert protocol.scale_rgbw((200, 100, 255, 0), 64) == (50, 25, 64, 0)
    assert protocol.scale_rgbw((0, 0, 255, 128), 128) == (0, 0, 128, 64)


def test_scale_rgbw_keeps_lit_channels_on() -> None:
    assert protocol.scale_rgbw((1, 2, 255, 0), 1) == (1, 1, 1, 0)
    assert protocol.scale_rgbw((0, 0, 0, 0), 1) == (0, 0, 0, 0)


def test_scale_rgbw_monotonic_and_never_zero() -> None:
    for channel in range(1, 256):
        scaled = [protocol.scale_rgbw((channel, 0, 0, 0), b)[0] for b in range(1, 256)]
        assert scaled == sorted(scaled)
        assert min(scaled) >= 1
        assert scaled[-1] == channel


@pytest.mark.parametrize("brightness", [0, 256, -1, 1.5, "128", None, True])
def test_scale_rgbw_rejects_bad_brightness(brightness: object) -> None:
    with pytest.raises(ValueError, match="brightness"):
        protocol.scale_rgbw((1, 2, 3, 4), brightness)  # type: ignore[arg-type]


def test_scale_rgbw_rejects_bad_colour() -> None:
    with pytest.raises(ValueError, match="colour"):
        protocol.scale_rgbw((1, 2, 3), 128)  # type: ignore[arg-type]
