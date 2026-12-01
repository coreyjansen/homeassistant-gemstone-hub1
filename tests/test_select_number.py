"""Tests for the library selects and the effect speed number."""

from __future__ import annotations

from typing import Any

import pytest

pytest.importorskip("pytest_homeassistant_custom_component")

from homeassistant.const import ATTR_ENTITY_ID, STATE_UNKNOWN
from homeassistant.core import HomeAssistant, State
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    mock_restore_cache,
    mock_restore_cache_with_extra_data,
)

from custom_components.gemstone_hub1.protocol import Pattern

from .conftest import FakeHub

LIGHT = "light.backyard"
FOLDER = "select.backyard_library_folder"
PATTERN = "select.backyard_library_pattern"
SPEED = "number.backyard_effect_speed"


async def _select(hass: HomeAssistant, entity_id: str, option: str) -> None:
    await hass.services.async_call(
        "select",
        "select_option",
        {ATTR_ENTITY_ID: entity_id, "option": option},
        blocking=True,
    )
    await hass.async_block_till_done()


async def _speed(hass: HomeAssistant, value: float) -> None:
    await hass.services.async_call(
        "number", "set_value", {ATTR_ENTITY_ID: SPEED, "value": value}, blocking=True
    )
    await hass.async_block_till_done()


async def test_folder_select(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_hub: FakeHub
) -> None:
    """The folder select lists every folder, defaults to the first and never writes."""
    library = init_integration.runtime_data.library
    state = hass.states.get(FOLDER)
    assert state.attributes["options"] == library.folders
    assert state.state == library.folders[0]
    assert hass.states.get(PATTERN).attributes["options"] == library.names(
        library.folders[0]
    )

    target = library.folders[-1]
    await _select(hass, FOLDER, target)
    assert hass.states.get(FOLDER).state == target
    assert hass.states.get(PATTERN).attributes["options"] == library.names(target)
    assert hass.states.get(PATTERN).state == STATE_UNKNOWN
    assert fake_hub.writes == []


async def test_pattern_select_plays(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_hub: FakeHub
) -> None:
    """Choosing a pattern plays it; it shows only while its folder is selected."""
    library = init_integration.runtime_data.library
    folder = library.folders[1]
    name = library.names(folder)[0]
    item = library.get(folder, name)
    await _select(hass, FOLDER, folder)
    await _select(hass, PATTERN, name)
    assert fake_hub.writes == [(20, True), (101, item.pattern.encode())]
    assert hass.states.get(PATTERN).state == name
    assert hass.states.get(LIGHT).attributes["pattern"] == item.label

    await _select(hass, FOLDER, library.folders[0])
    assert hass.states.get(PATTERN).state == STATE_UNKNOWN
    await _select(hass, FOLDER, folder)
    assert hass.states.get(PATTERN).state == name


async def test_folder_restored(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    fake_hub: FakeHub,
    config_entry: MockConfigEntry,
) -> None:
    """The chosen folder survives a restart; an unknown one falls back to the first."""
    from custom_components.gemstone_hub1.library import PatternLibrary  # noqa: PLC0415

    folders = (await hass.async_add_executor_job(PatternLibrary.load)).folders
    mock_restore_cache(hass, [State(FOLDER, folders[3])])
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(FOLDER).state == folders[3]
    assert hass.states.get(PATTERN).attributes["options"] == (
        config_entry.runtime_data.library.names(folders[3])
    )


async def test_speed_restored(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    fake_hub: FakeHub,
    config_entry: MockConfigEntry,
) -> None:
    """The speed setting survives a restart."""
    mock_restore_cache_with_extra_data(
        hass,
        [
            (
                State(SPEED, "77"),
                {
                    "native_value": 77,
                    "native_unit_of_measurement": None,
                    "native_min_value": 0,
                    "native_max_value": 255,
                    "native_step": 1,
                },
            )
        ],
    )
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(SPEED).state == "77.0"
    assert config_entry.runtime_data.speed == 77


async def test_speed_without_pattern(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_hub: FakeHub
) -> None:
    """With nothing playing the speed is only stored, and used by the next effect."""
    assert hass.states.get(SPEED).state == "128.0"
    await _speed(hass, 50)
    assert fake_hub.writes == []
    assert hass.states.get(SPEED).state == "50.0"

    await hass.services.async_call(
        "light",
        "turn_on",
        {ATTR_ENTITY_ID: LIGHT, "effect": "Marquee"},
        blocking=True,
    )
    await hass.async_block_till_done()
    expected = Pattern(colors=((0, 0, 0, 255),), animation=4, speed=50)
    assert fake_hub.writes == [(20, True), (101, expected.encode())]


async def test_speed_reapplies_running_pattern(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_hub: FakeHub
) -> None:
    """While on, a new speed re-sends the blob only (no power write)."""
    coordinator: Any = init_integration.runtime_data
    await coordinator.async_play(Pattern(colors=((1, 2, 3, 4),), animation=8, speed=10))
    fake_hub.writes.clear()
    await _speed(hass, 222)
    expected = Pattern(colors=((1, 2, 3, 4),), animation=8, speed=222)
    assert fake_hub.writes == [(101, expected.encode())]
    assert hass.states.get(LIGHT).attributes["speed"] == 222


async def test_speed_never_turns_on(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_hub: FakeHub
) -> None:
    """While off, the speed is remembered and sent with the next turn on."""
    coordinator: Any = init_integration.runtime_data
    await coordinator.async_play(Pattern(colors=((1, 2, 3, 4),), animation=8, speed=10))
    await coordinator.async_turn_off()
    await hass.async_block_till_done()
    fake_hub.writes.clear()
    await _speed(hass, 99)
    assert fake_hub.writes == []
    assert hass.states.get(LIGHT).state == "off"

    await hass.services.async_call(
        "light", "turn_on", {ATTR_ENTITY_ID: LIGHT}, blocking=True
    )
    await hass.async_block_till_done()
    expected = Pattern(colors=((1, 2, 3, 4),), animation=8, speed=99)
    assert fake_hub.writes == [(20, True), (101, expected.encode())]
