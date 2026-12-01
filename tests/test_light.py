"""Tests for the light: solid colour, white, brightness, effects and patterns.

Every command asserts the exact, ordered DP writes the fake hub received.
"""

from __future__ import annotations

from typing import Any

import pytest

pytest.importorskip("pytest_homeassistant_custom_component")

from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_COLOR_MODE,
    ATTR_EFFECT,
    ATTR_EFFECT_LIST,
    ATTR_HS_COLOR,
    ATTR_RGB_COLOR,
    ATTR_RGBW_COLOR,
    ATTR_WHITE,
)
from homeassistant.const import ATTR_ENTITY_ID, STATE_OFF, STATE_ON
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.gemstone_hub1.const import (
    ANIMATION_NAMES,
    SCAN_INTERVAL,
)
from custom_components.gemstone_hub1.coordinator import LiveColor
from custom_components.gemstone_hub1.hub import CannotConnect
from custom_components.gemstone_hub1.protocol import (
    Pattern,
    brightness_to_tuya,
    encode_hsv,
    encode_live_color,
)

from .conftest import FakeHub

LIGHT = "light.backyard"
WHITE_PATTERN_COLOR = (0, 0, 0, 255)


async def _light(hass: HomeAssistant, service: str, **data: Any) -> None:
    await hass.services.async_call(
        "light", service, {ATTR_ENTITY_ID: LIGHT, **data}, blocking=True
    )
    await hass.async_block_till_done()


async def _poll(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    freezer.tick(SCAN_INTERVAL)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


@pytest.fixture
async def coordinator(init_integration: MockConfigEntry) -> Any:
    """The hub's coordinator."""
    return init_integration.runtime_data


async def test_initial_state(
    hass: HomeAssistant, init_integration: MockConfigEntry
) -> None:
    """The real hub's status shape maps to a white light at full brightness."""
    state = hass.states.get(LIGHT)
    assert state.state == STATE_ON
    assert state.attributes[ATTR_COLOR_MODE] == "white"
    assert state.attributes[ATTR_BRIGHTNESS] == 255
    assert state.attributes[ATTR_EFFECT] == "Solid"
    assert state.attributes[ATTR_EFFECT_LIST] == ["Solid", *ANIMATION_NAMES.values()]
    assert len(state.attributes[ATTR_EFFECT_LIST]) == 22
    assert state.attributes["pattern"] is None
    assert set(state.attributes["supported_color_modes"]) == {"hs", "rgbw", "white"}
    assert state.attributes[ATTR_RGBW_COLOR] is None


async def test_turn_off_and_on(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_hub: FakeHub
) -> None:
    """Plain off and on write DP 20 only."""
    await _light(hass, "turn_off")
    assert fake_hub.writes == [(20, False)]
    assert hass.states.get(LIGHT).state == STATE_OFF

    fake_hub.writes.clear()
    await _light(hass, "turn_on")
    assert fake_hub.writes == [(20, True)]
    assert hass.states.get(LIGHT).state == STATE_ON


async def test_set_color(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_hub: FakeHub
) -> None:
    """A colour writes power, colour mode and DP 24, keeping the brightness."""
    await _light(hass, "turn_on", **{ATTR_HS_COLOR: (120, 50)})
    assert fake_hub.writes == [
        (20, True),
        (21, "colour"),
        (24, encode_hsv(120, 50, 1000)),
    ]
    assert fake_hub.writes[2][1] == "007801f403e8"
    state = hass.states.get(LIGHT)
    assert state.attributes[ATTR_COLOR_MODE] == "hs"
    assert state.attributes[ATTR_HS_COLOR] == (120.0, 50.0)


async def test_brightness_colour_mode(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_hub: FakeHub
) -> None:
    """In colour mode brightness is the V of DP 24."""
    await _light(hass, "turn_on", **{ATTR_HS_COLOR: (240, 100)})
    fake_hub.writes.clear()
    await _light(hass, "turn_on", **{ATTR_BRIGHTNESS: 128})
    assert fake_hub.writes == [
        (20, True),
        (21, "colour"),
        (24, encode_hsv(240, 100, brightness_to_tuya(128))),
    ]
    assert hass.states.get(LIGHT).attributes[ATTR_BRIGHTNESS] == 128

    # Colour and brightness together.
    fake_hub.writes.clear()
    await _light(hass, "turn_on", **{ATTR_HS_COLOR: (0, 100), ATTR_BRIGHTNESS: 26})
    assert fake_hub.writes == [
        (20, True),
        (21, "colour"),
        (24, encode_hsv(0, 100, brightness_to_tuya(26))),
    ]


async def test_brightness_white_mode(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_hub: FakeHub
) -> None:
    """In white mode brightness is DP 22."""
    await _light(hass, "turn_on", **{ATTR_BRIGHTNESS: 128})
    assert fake_hub.writes == [(20, True), (21, "white"), (22, brightness_to_tuya(128))]
    state = hass.states.get(LIGHT)
    assert state.attributes[ATTR_COLOR_MODE] == "white"
    assert state.attributes[ATTR_BRIGHTNESS] == 128


async def test_set_white(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_hub: FakeHub
) -> None:
    """The white attribute switches from colour to white mode."""
    await _light(hass, "turn_on", **{ATTR_HS_COLOR: (0, 100)})
    fake_hub.writes.clear()
    await _light(hass, "turn_on", **{ATTR_WHITE: 200})
    assert fake_hub.writes == [(20, True), (21, "white"), (22, brightness_to_tuya(200))]
    assert hass.states.get(LIGHT).attributes[ATTR_COLOR_MODE] == "white"


async def test_effect_without_pattern_animates_current_colour(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_hub: FakeHub
) -> None:
    """With nothing playing, an effect animates the current solid colour."""
    await _light(hass, "turn_on", **{ATTR_EFFECT: "Chase"})
    expected = Pattern(
        colors=(WHITE_PATTERN_COLOR,), animation=3, speed=128, brightness=255
    )
    assert fake_hub.writes == [(20, True), (101, expected.encode())]
    state = hass.states.get(LIGHT)
    assert state.attributes[ATTR_EFFECT] == "Chase"
    assert state.attributes["animation_id"] == 3
    assert state.attributes["speed"] == 128
    assert state.attributes["direction"] == 0
    assert state.attributes["pattern_colors"] == [[0, 0, 0, 255]]
    assert state.attributes["pattern"] is None

    # From a solid colour: the colour at full value, at the current brightness.
    await _light(hass, "turn_on", **{ATTR_HS_COLOR: (0, 100), ATTR_BRIGHTNESS: 128})
    fake_hub.writes.clear()
    await _light(hass, "turn_on", **{ATTR_EFFECT: "Starry"})
    expected = Pattern(colors=((255, 0, 0, 0),), animation=7, speed=128, brightness=128)
    assert fake_hub.writes == [(20, True), (101, expected.encode())]


async def test_effect_with_colour(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_hub: FakeHub
) -> None:
    """Effect plus colour animates that colour."""
    await _light(hass, "turn_on", **{ATTR_EFFECT: "Fade", ATTR_HS_COLOR: (240, 100)})
    expected = Pattern(colors=((0, 0, 255, 0),), animation=2, speed=128, brightness=255)
    assert fake_hub.writes == [(20, True), (101, expected.encode())]


async def test_effect_changes_running_pattern(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_hub: FakeHub,
    coordinator: Any,
) -> None:
    """With a pattern playing, an effect re-sends it with the new animation id."""
    pattern = Pattern(
        colors=((255, 0, 0, 0), (0, 255, 0, 0)), animation=1, direction=2, speed=40
    )
    await coordinator.async_play(pattern, "Test / Two")
    fake_hub.writes.clear()
    await _light(hass, "turn_on", **{ATTR_EFFECT: "Ghost"})
    expected = Pattern(
        colors=((255, 0, 0, 0), (0, 255, 0, 0)), animation=9, direction=2, speed=40
    )
    assert fake_hub.writes == [(20, True), (101, expected.encode())]
    state = hass.states.get(LIGHT)
    assert state.attributes[ATTR_EFFECT] == "Ghost"
    assert state.attributes["pattern"] == "Test / Two"


async def test_solid_effect_returns_to_colour(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_hub: FakeHub,
    coordinator: Any,
) -> None:
    """Solid stops the pattern and re-sends the current solid colour or white."""
    await coordinator.async_play(Pattern(colors=((1, 2, 3, 0),)))
    fake_hub.writes.clear()
    await _light(hass, "turn_on", **{ATTR_EFFECT: "Solid"})
    assert fake_hub.writes == [(20, True), (21, "white"), (22, 1000)]
    assert coordinator.active is None
    assert hass.states.get(LIGHT).attributes[ATTR_EFFECT] == "Solid"

    await _light(hass, "turn_on", **{ATTR_HS_COLOR: (30, 40)})
    await coordinator.async_play(Pattern(colors=((1, 2, 3, 0),)))
    fake_hub.writes.clear()
    await _light(hass, "turn_on", **{ATTR_EFFECT: "Solid"})
    assert fake_hub.writes == [
        (20, True),
        (21, "colour"),
        (24, encode_hsv(30, 40, 1000)),
    ]


async def test_colour_clears_pattern(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_hub: FakeHub,
    coordinator: Any,
) -> None:
    """Setting a solid colour forgets the pattern."""
    await coordinator.async_play(Pattern(colors=((1, 2, 3, 0),), animation=4))
    await _light(hass, "turn_on", **{ATTR_HS_COLOR: (10, 10)})
    assert coordinator.active is None
    assert hass.states.get(LIGHT).attributes[ATTR_EFFECT] == "Solid"


async def test_unknown_effect(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_hub: FakeHub
) -> None:
    """An effect that is not in the list is rejected without writes."""
    with pytest.raises(HomeAssistantError):
        await _light(hass, "turn_on", **{ATTR_EFFECT: "Disco"})
    assert fake_hub.writes == []


async def test_brightness_with_pattern(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_hub: FakeHub,
    coordinator: Any,
) -> None:
    """With a pattern playing, brightness re-sends the blob with a new brightness byte."""
    pattern = Pattern(colors=((9, 8, 7, 6),), animation=5, speed=70)
    await coordinator.async_play(pattern)
    fake_hub.writes.clear()
    await _light(hass, "turn_on", **{ATTR_BRIGHTNESS: 100})
    expected = Pattern(colors=((9, 8, 7, 6),), animation=5, speed=70, brightness=100)
    assert fake_hub.writes == [(20, True), (101, expected.encode())]
    assert hass.states.get(LIGHT).attributes[ATTR_BRIGHTNESS] == 100


async def test_off_then_on_resumes_pattern(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_hub: FakeHub,
    coordinator: Any,
) -> None:
    """Off keeps the pattern remembered; on re-sends power then the blob."""
    pattern = Pattern(colors=((9, 8, 7, 6),), animation=5)
    await coordinator.async_play(pattern)
    fake_hub.writes.clear()
    await _light(hass, "turn_off")
    assert fake_hub.writes == [(20, False)]
    assert hass.states.get(LIGHT).attributes is not None
    fake_hub.writes.clear()
    await _light(hass, "turn_on")
    assert fake_hub.writes == [(20, True), (101, pattern.encode())]
    assert hass.states.get(LIGHT).attributes[ATTR_EFFECT] == "Flow"


async def test_external_change_clears_pattern(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_hub: FakeHub,
    coordinator: Any,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A later poll showing a different mode or colour means another controller took over."""
    await coordinator.async_play(Pattern(colors=((1, 2, 3, 0),), animation=6))
    # Polls with unchanged mode and colour keep the pattern.
    await _poll(hass, freezer)
    await _poll(hass, freezer)
    assert coordinator.active is not None
    assert hass.states.get(LIGHT).attributes[ATTR_EFFECT] == "Around"

    # Someone sets a colour from the phone app.
    fake_hub.dps[21] = "colour"
    fake_hub.dps[24] = "000003e803e8"
    await _poll(hass, freezer)
    assert coordinator.active is None
    assert hass.states.get(LIGHT).attributes[ATTR_EFFECT] == "Solid"


async def test_external_change_colour_only(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_hub: FakeHub,
    coordinator: Any,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A colour change alone (same mode) also clears the pattern."""
    await coordinator.async_play(Pattern(colors=((1, 2, 3, 0),)))
    await _poll(hass, freezer)
    fake_hub.dps[24] = "007803e803e8"
    await _poll(hass, freezer)
    assert coordinator.active is None


async def test_write_failure_raises_and_keeps_state(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_hub: FakeHub,
    coordinator: Any,
) -> None:
    """A failed write raises a translated error and leaves the pattern alone."""
    pattern = Pattern(colors=((1, 2, 3, 0),), animation=2)
    await coordinator.async_play(pattern)
    fake_hub.write_error = CannotConnect("Network Error: Device Unreachable (code 905)")
    with pytest.raises(HomeAssistantError) as err:
        await _light(hass, "turn_on", **{ATTR_HS_COLOR: (10, 10)})
    assert err.value.translation_key == "cannot_connect"
    assert coordinator.active is not None
    assert coordinator.active.pattern == pattern


# --- live RGBW colour (DP 101 message type 0x00) -----------------------------


async def test_set_rgbw(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_hub: FakeHub,
    coordinator: Any,
) -> None:
    """RGBW writes power then the DP 101 live colour, at the current brightness."""
    await _light(hass, "turn_on", **{ATTR_RGBW_COLOR: (255, 0, 0, 0)})
    assert fake_hub.writes == [(20, True), (101, "AAAA/wAAAAA=")]
    assert coordinator.live == LiveColor(rgbw=(255, 0, 0, 0), brightness=255)
    assert coordinator.active is None
    state = hass.states.get(LIGHT)
    assert state.state == STATE_ON
    assert state.attributes[ATTR_COLOR_MODE] == "rgbw"
    assert state.attributes[ATTR_RGBW_COLOR] == (255, 0, 0, 0)
    assert state.attributes[ATTR_HS_COLOR] == (0.0, 100.0)
    assert state.attributes[ATTR_BRIGHTNESS] == 255
    assert state.attributes[ATTR_EFFECT] == "Solid"
    assert state.attributes["pattern"] is None
    # DP 21 to 24 are untouched: the hub does not report a live colour.
    assert fake_hub.dps[21] == "white"
    assert fake_hub.dps[24] == "010203e803e8"

    # Colour and brightness together: blue plus half white, at full brightness.
    fake_hub.writes.clear()
    await _light(
        hass, "turn_on", **{ATTR_RGBW_COLOR: (0, 0, 255, 128), ATTR_BRIGHTNESS: 255}
    )
    assert fake_hub.writes == [(20, True), (101, "AAAAAAD/gAA=")]

    # At half brightness every channel is scaled; the attribute keeps full scale.
    fake_hub.writes.clear()
    await _light(
        hass, "turn_on", **{ATTR_RGBW_COLOR: (0, 0, 255, 128), ATTR_BRIGHTNESS: 128}
    )
    assert fake_hub.writes == [(20, True), (101, encode_live_color((0, 0, 128, 64)))]
    state = hass.states.get(LIGHT)
    assert state.attributes[ATTR_RGBW_COLOR] == (0, 0, 255, 128)
    assert state.attributes[ATTR_BRIGHTNESS] == 128


async def test_rgbw_keeps_current_brightness(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_hub: FakeHub,
    coordinator: Any,
) -> None:
    """An RGBW colour without brightness keeps the brightness showing before."""
    await _light(hass, "turn_on", **{ATTR_BRIGHTNESS: 128})
    fake_hub.writes.clear()
    await _light(hass, "turn_on", **{ATTR_RGBW_COLOR: (255, 0, 0, 0)})
    assert fake_hub.writes == [(20, True), (101, encode_live_color((128, 0, 0, 0)))]
    assert coordinator.live == LiveColor(rgbw=(255, 0, 0, 0), brightness=128)

    # A new RGBW colour keeps the live brightness.
    fake_hub.writes.clear()
    await _light(hass, "turn_on", **{ATTR_RGBW_COLOR: (0, 0, 0, 255)})
    assert fake_hub.writes == [(20, True), (101, encode_live_color((0, 0, 0, 128)))]


async def test_rgbw_brightness_rescales(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_hub: FakeHub,
    coordinator: Any,
) -> None:
    """Brightness alone re-sends the live colour scaled; lit channels stay lit."""
    await _light(hass, "turn_on", **{ATTR_RGBW_COLOR: (200, 100, 1, 0)})
    fake_hub.writes.clear()
    await _light(hass, "turn_on", **{ATTR_BRIGHTNESS: 64})
    assert fake_hub.writes == [(20, True), (101, encode_live_color((50, 25, 1, 0)))]
    state = hass.states.get(LIGHT)
    assert state.attributes[ATTR_COLOR_MODE] == "rgbw"
    assert state.attributes[ATTR_RGBW_COLOR] == (200, 100, 1, 0)
    assert state.attributes[ATTR_BRIGHTNESS] == 64
    assert coordinator.live == LiveColor(rgbw=(200, 100, 1, 0), brightness=64)


async def test_rgbw_off_then_on_resends(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_hub: FakeHub,
    coordinator: Any,
) -> None:
    """Off keeps the live colour remembered; on re-sends power then the colour."""
    await _light(
        hass, "turn_on", **{ATTR_RGBW_COLOR: (10, 20, 30, 40), ATTR_BRIGHTNESS: 100}
    )
    sent = fake_hub.writes[-1]
    fake_hub.writes.clear()
    await _light(hass, "turn_off")
    assert fake_hub.writes == [(20, False)]
    assert hass.states.get(LIGHT).state == STATE_OFF
    assert coordinator.live is not None

    fake_hub.writes.clear()
    await _light(hass, "turn_on")
    assert fake_hub.writes == [(20, True), sent]
    assert sent == (101, encode_live_color((4, 8, 12, 16)))
    state = hass.states.get(LIGHT)
    assert state.state == STATE_ON
    assert state.attributes[ATTR_COLOR_MODE] == "rgbw"
    assert state.attributes[ATTR_RGBW_COLOR] == (10, 20, 30, 40)
    assert state.attributes[ATTR_BRIGHTNESS] == 100

    # Brightness while off turns on at the new level.
    await _light(hass, "turn_off")
    fake_hub.writes.clear()
    await _light(hass, "turn_on", **{ATTR_BRIGHTNESS: 255})
    assert fake_hub.writes == [(20, True), (101, encode_live_color((10, 20, 30, 40)))]


async def test_hs_colour_clears_live(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_hub: FakeHub,
    coordinator: Any,
) -> None:
    """An HS colour forgets the live colour; brightness comes from DP 22 as after a pattern."""
    await _light(
        hass, "turn_on", **{ATTR_RGBW_COLOR: (0, 255, 0, 0), ATTR_BRIGHTNESS: 128}
    )
    fake_hub.writes.clear()
    await _light(hass, "turn_on", **{ATTR_HS_COLOR: (240, 100)})
    assert fake_hub.writes == [
        (20, True),
        (21, "colour"),
        (24, encode_hsv(240, 100, 1000)),
    ]
    assert coordinator.live is None
    state = hass.states.get(LIGHT)
    assert state.attributes[ATTR_COLOR_MODE] == "hs"
    assert state.attributes[ATTR_RGBW_COLOR] is None


async def test_white_clears_live(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_hub: FakeHub,
    coordinator: Any,
) -> None:
    """White forgets the live colour."""
    await _light(hass, "turn_on", **{ATTR_RGBW_COLOR: (0, 0, 0, 255)})
    fake_hub.writes.clear()
    await _light(hass, "turn_on", **{ATTR_WHITE: 200})
    assert fake_hub.writes == [(20, True), (21, "white"), (22, brightness_to_tuya(200))]
    assert coordinator.live is None
    assert hass.states.get(LIGHT).attributes[ATTR_COLOR_MODE] == "white"


async def test_pattern_clears_live_and_live_clears_pattern(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_hub: FakeHub,
    coordinator: Any,
) -> None:
    """A pattern and a live colour are never both remembered."""
    await _light(hass, "turn_on", **{ATTR_RGBW_COLOR: (1, 2, 3, 4)})
    pattern = Pattern(colors=((9, 8, 7, 6),), animation=5)
    await coordinator.async_play(pattern)
    assert coordinator.live is None
    assert coordinator.active is not None
    state = hass.states.get(LIGHT)
    assert state.attributes[ATTR_COLOR_MODE] == "white"
    assert state.attributes[ATTR_EFFECT] == "Flow"

    fake_hub.writes.clear()
    await _light(hass, "turn_on", **{ATTR_RGBW_COLOR: (1, 2, 3, 4)})
    assert coordinator.active is None
    assert coordinator.live == LiveColor(rgbw=(1, 2, 3, 4), brightness=255)
    state = hass.states.get(LIGHT)
    assert state.attributes[ATTR_COLOR_MODE] == "rgbw"
    assert state.attributes[ATTR_EFFECT] == "Solid"
    assert state.attributes["pattern"] is None

    # Turn on after off resumes the live colour, not the old pattern.
    await _light(hass, "turn_off")
    fake_hub.writes.clear()
    await _light(hass, "turn_on")
    assert fake_hub.writes == [(20, True), (101, encode_live_color((1, 2, 3, 4)))]


async def test_effect_from_live_colour(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_hub: FakeHub,
    coordinator: Any,
) -> None:
    """An effect animates the live RGBW colour, white included, at the live brightness."""
    await _light(
        hass, "turn_on", **{ATTR_RGBW_COLOR: (10, 20, 30, 40), ATTR_BRIGHTNESS: 100}
    )
    fake_hub.writes.clear()
    await _light(hass, "turn_on", **{ATTR_EFFECT: "Chase"})
    expected = Pattern(
        colors=((10, 20, 30, 40),), animation=3, speed=128, brightness=100
    )
    assert fake_hub.writes == [(20, True), (101, expected.encode())]
    assert coordinator.live is None
    state = hass.states.get(LIGHT)
    assert state.attributes[ATTR_EFFECT] == "Chase"
    assert state.attributes["pattern_colors"] == [[10, 20, 30, 40]]
    assert state.attributes[ATTR_BRIGHTNESS] == 100


async def test_effect_with_rgbw_colour(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_hub: FakeHub
) -> None:
    """Effect plus an RGBW colour animates that colour."""
    await _light(
        hass, "turn_on", **{ATTR_EFFECT: "Fade", ATTR_RGBW_COLOR: (0, 0, 255, 50)}
    )
    expected = Pattern(
        colors=((0, 0, 255, 50),), animation=2, speed=128, brightness=255
    )
    assert fake_hub.writes == [(20, True), (101, expected.encode())]


async def test_solid_effect_with_live_colour(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_hub: FakeHub,
    coordinator: Any,
) -> None:
    """Solid keeps showing the live colour; Solid plus RGBW sets one."""
    await _light(hass, "turn_on", **{ATTR_RGBW_COLOR: (255, 0, 0, 0)})
    fake_hub.writes.clear()
    await _light(hass, "turn_on", **{ATTR_EFFECT: "Solid", ATTR_BRIGHTNESS: 51})
    assert fake_hub.writes == [(20, True), (101, encode_live_color((51, 0, 0, 0)))]
    assert coordinator.live == LiveColor(rgbw=(255, 0, 0, 0), brightness=51)

    fake_hub.writes.clear()
    await _light(
        hass, "turn_on", **{ATTR_EFFECT: "Solid", ATTR_RGBW_COLOR: (0, 0, 0, 255)}
    )
    assert fake_hub.writes == [(20, True), (101, encode_live_color((0, 0, 0, 51)))]


async def test_rgb_colour_is_sent_as_rgbw(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_hub: FakeHub
) -> None:
    """Home Assistant converts rgb_color to RGBW, so white uses the white channel."""
    await _light(hass, "turn_on", **{ATTR_RGB_COLOR: (255, 255, 255)})
    assert fake_hub.writes == [(20, True), (101, "AAAAAAAA/wA=")]
    state = hass.states.get(LIGHT)
    assert state.attributes[ATTR_COLOR_MODE] == "rgbw"
    assert state.attributes[ATTR_RGBW_COLOR] == (0, 0, 0, 255)


async def test_external_change_clears_live(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_hub: FakeHub,
    coordinator: Any,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A later poll showing a different mode or colour clears the live colour."""
    await _light(hass, "turn_on", **{ATTR_RGBW_COLOR: (255, 0, 0, 0)})
    # Polls with unchanged mode and colour keep the live colour.
    await _poll(hass, freezer)
    await _poll(hass, freezer)
    assert coordinator.live is not None
    assert hass.states.get(LIGHT).attributes[ATTR_COLOR_MODE] == "rgbw"

    # Someone sets a colour from the phone app.
    fake_hub.dps[21] = "colour"
    fake_hub.dps[24] = "007803e803e8"
    await _poll(hass, freezer)
    assert coordinator.live is None
    state = hass.states.get(LIGHT)
    assert state.attributes[ATTR_COLOR_MODE] == "hs"
    assert state.attributes[ATTR_RGBW_COLOR] is None


async def test_rgbw_write_failure_keeps_state(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_hub: FakeHub,
    coordinator: Any,
) -> None:
    """A failed RGBW write raises and leaves the live colour alone."""
    await _light(hass, "turn_on", **{ATTR_RGBW_COLOR: (255, 0, 0, 0)})
    fake_hub.write_error = CannotConnect("Network Error: Device Unreachable (code 905)")
    with pytest.raises(HomeAssistantError) as err:
        await _light(hass, "turn_on", **{ATTR_RGBW_COLOR: (0, 255, 0, 0)})
    assert err.value.translation_key == "cannot_connect"
    assert coordinator.live == LiveColor(rgbw=(255, 0, 0, 0), brightness=255)
