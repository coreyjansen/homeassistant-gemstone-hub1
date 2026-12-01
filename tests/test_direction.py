"""Tests for direction control: the tables, the Direction select and the light."""

from __future__ import annotations

from typing import Any

import pytest

pytest.importorskip("pytest_homeassistant_custom_component")

from homeassistant.const import (
    ATTR_ENTITY_ID,
    STATE_OFF,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.gemstone_hub1.const import (
    ANIMATION_DIRECTION_COUNT,
    ANIMATION_NAMES,
    DIRECTION_NAMES,
    ISOFADE_SPACING_NAMES,
    direction_name,
    direction_options,
    direction_valid,
)
from custom_components.gemstone_hub1.protocol import Pattern

from .conftest import FakeHub

LIGHT = "light.backyard"
DIRECTION = "select.backyard_direction"
COLORS = ((255, 0, 0, 0), (0, 0, 255, 0))
FIVE = ["Right", "Left", "Left & Right", "In", "Out & In"]


@pytest.fixture
async def coordinator(init_integration: MockConfigEntry) -> Any:
    """The hub's coordinator."""
    return init_integration.runtime_data


async def _play(hass: HomeAssistant, coordinator: Any, **fields: int) -> Pattern:
    pattern = Pattern(colors=COLORS, **fields)
    await coordinator.async_play(pattern, "Test / Pattern")
    await hass.async_block_till_done()
    return pattern


async def _select(hass: HomeAssistant, option: str) -> None:
    await hass.services.async_call(
        "select",
        "select_option",
        {ATTR_ENTITY_ID: DIRECTION, "option": option},
        blocking=True,
    )
    await hass.async_block_till_done()


async def _light(hass: HomeAssistant, service: str, **data: Any) -> None:
    await hass.services.async_call(
        "light", service, {ATTR_ENTITY_ID: LIGHT, **data}, blocking=True
    )
    await hass.async_block_till_done()


# --- tables ------------------------------------------------------------------


def test_direction_tables() -> None:
    """The vendor tables: counts per animation id and the option names."""
    assert list(DIRECTION_NAMES) == FIVE
    assert len(ISOFADE_SPACING_NAMES) == 15
    assert ISOFADE_SPACING_NAMES[0] == "1 on, 1 off"
    assert ISOFADE_SPACING_NAMES[4] == "1 on, 5 off"
    assert ISOFADE_SPACING_NAMES[5] == "2 on, 1 off"
    assert ISOFADE_SPACING_NAMES[14] == "3 on, 5 off"
    assert set(ANIMATION_DIRECTION_COUNT) == set(ANIMATION_NAMES)
    expected = {
        **dict.fromkeys((0, 1, 2, 7, 8, 18), 1),
        **dict.fromkeys((3, 4, 5, 6, 9, 10, 11, 12), 5),
        **dict.fromkeys((13, 14, 15, 16, 17, 19), 2),
        20: 15,
    }
    assert expected == ANIMATION_DIRECTION_COUNT


@pytest.mark.parametrize(
    ("animation", "options"),
    [
        (0, ["Right"]),
        (18, ["Right"]),
        (3, FIVE),
        (12, FIVE),
        (13, ["Right", "Left"]),
        (19, ["Right", "Left"]),
        (20, list(ISOFADE_SPACING_NAMES)),
        (99, FIVE),
    ],
)
def test_direction_options(animation: int, options: list[str]) -> None:
    """Options per animation class; unknown ids get the five standard ones."""
    assert direction_options(animation) == options


def test_direction_name_and_valid() -> None:
    """Names for valid values, None outside the list or without a choice."""
    assert direction_name(3, 4) == "Out & In"
    assert direction_name(13, 1) == "Left"
    assert direction_name(13, 2) is None
    assert direction_name(20, 7) == "2 on, 3 off"
    assert direction_name(0, 0) is None
    assert direction_valid(13, 1)
    assert not direction_valid(13, 2)
    assert direction_valid(0, 0)
    assert not direction_valid(0, 1)


# --- select ------------------------------------------------------------------


async def test_direction_unavailable_without_pattern(
    hass: HomeAssistant, init_integration: MockConfigEntry
) -> None:
    """With nothing playing the select is unavailable; it is a config entity."""
    assert hass.states.get(DIRECTION).state == STATE_UNAVAILABLE
    entry = er.async_get(hass).async_get(DIRECTION)
    assert entry is not None
    assert entry.entity_category is er.EntityCategory.CONFIG


@pytest.mark.parametrize(
    ("animation", "options", "state"),
    [
        (3, FIVE, "Right"),
        (14, ["Right", "Left"], "Right"),
        (20, list(ISOFADE_SPACING_NAMES), "1 on, 1 off"),
        (50, FIVE, "Right"),
    ],
)
async def test_direction_options_follow_animation(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    coordinator: Any,
    animation: int,
    options: list[str],
    state: str,
) -> None:
    """The options are the running animation's valid list."""
    await _play(hass, coordinator, animation=animation)
    entity = hass.states.get(DIRECTION)
    assert entity.state == state
    assert entity.attributes["options"] == options


@pytest.mark.parametrize("animation", [0, 1, 2, 7, 8, 18])
async def test_direction_unavailable_for_single_option(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    coordinator: Any,
    animation: int,
) -> None:
    """Animations without a direction leave the select unavailable."""
    await _play(hass, coordinator, animation=animation)
    assert hass.states.get(DIRECTION).state == STATE_UNAVAILABLE
    assert hass.states.get(LIGHT).attributes["direction_name"] is None


async def test_select_resends_pattern_with_direction(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_hub: FakeHub,
    coordinator: Any,
) -> None:
    """While on, choosing a direction re-sends only the blob (no power write)."""
    await _play(hass, coordinator, animation=3, speed=70)
    fake_hub.writes.clear()
    await _select(hass, "Out & In")
    expected = Pattern(colors=COLORS, animation=3, direction=4, speed=70)
    assert fake_hub.writes == [(101, expected.encode())]
    assert hass.states.get(DIRECTION).state == "Out & In"
    attributes = hass.states.get(LIGHT).attributes
    assert attributes["direction"] == 4
    assert attributes["direction_name"] == "Out & In"
    assert attributes["pattern"] == "Test / Pattern"


async def test_select_isofade_spacing(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_hub: FakeHub,
    coordinator: Any,
) -> None:
    """For IsoFade the option is a spacing; its index is the byte sent."""
    await _play(hass, coordinator, animation=20)
    fake_hub.writes.clear()
    await _select(hass, "2 on, 3 off")
    expected = Pattern(colors=COLORS, animation=20, direction=7)
    assert fake_hub.writes == [(101, expected.encode())]
    assert hass.states.get(LIGHT).attributes["direction_name"] == "2 on, 3 off"


async def test_select_never_turns_on(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_hub: FakeHub,
    coordinator: Any,
) -> None:
    """While off, the remembered pattern changes and is sent on the next turn on."""
    await _play(hass, coordinator, animation=13)
    await _light(hass, "turn_off")
    fake_hub.writes.clear()
    await _select(hass, "Left")
    assert fake_hub.writes == []
    assert hass.states.get(LIGHT).state == STATE_OFF
    assert hass.states.get(DIRECTION).state == "Left"
    assert coordinator.active.pattern.direction == 1

    await _light(hass, "turn_on")
    expected = Pattern(colors=COLORS, animation=13, direction=1)
    assert fake_hub.writes == [(20, True), (101, expected.encode())]


async def test_out_of_range_stored_direction(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_hub: FakeHub,
    coordinator: Any,
) -> None:
    """A stored value outside the valid list shows as no option, not an error."""
    await _play(hass, coordinator, animation=13, direction=3)
    state = hass.states.get(DIRECTION)
    assert state.state == STATE_UNKNOWN
    assert state.attributes["options"] == ["Right", "Left"]
    attributes = hass.states.get(LIGHT).attributes
    assert attributes["direction"] == 3
    assert attributes["direction_name"] is None

    fake_hub.writes.clear()
    await _select(hass, "Right")
    expected = Pattern(colors=COLORS, animation=13, direction=0)
    assert fake_hub.writes == [(101, expected.encode())]


@pytest.mark.parametrize(
    ("start", "direction", "effect", "animation", "expected"),
    [
        # Chase (5 directions) to Stretch (Right, Left): 4 is invalid, reset.
        (3, 4, "Stretch", 13, 0),
        # Chase to Ghost: both take 5, kept.
        (3, 4, "Ghost", 9, 4),
        # Stretch to Chase: Left is valid in both, kept.
        (13, 1, "Chase", 3, 1),
        # Chase to Fade (no direction): only 0 is valid, reset.
        (3, 2, "Fade", 2, 0),
        # IsoFade spacing 12 to Wave: out of range, reset.
        (20, 12, "Wave", 11, 0),
        # Wave 3 to IsoFade: 3 is a valid spacing, kept.
        (11, 3, "IsoFade", 20, 3),
    ],
)
async def test_effect_change_resets_invalid_direction(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_hub: FakeHub,
    coordinator: Any,
    start: int,
    direction: int,
    effect: str,
    animation: int,
    expected: int,
) -> None:
    """A new animation that rejects the direction gets 0 in the same send."""
    await _play(hass, coordinator, animation=start, direction=direction, speed=40)
    fake_hub.writes.clear()
    await _light(hass, "turn_on", effect=effect)
    pattern = Pattern(colors=COLORS, animation=animation, direction=expected, speed=40)
    assert fake_hub.writes == [(20, True), (101, pattern.encode())]
    assert hass.states.get(LIGHT).attributes["direction"] == expected


async def test_light_direction_attributes(
    hass: HomeAssistant, init_integration: MockConfigEntry, coordinator: Any
) -> None:
    """direction_name is always present: null without a pattern."""
    attributes = hass.states.get(LIGHT).attributes
    assert attributes["direction"] is None
    assert attributes["direction_name"] is None
    await _play(hass, coordinator, animation=5, direction=2)
    attributes = hass.states.get(LIGHT).attributes
    assert attributes["direction"] == 2
    assert attributes["direction_name"] == "Left & Right"
