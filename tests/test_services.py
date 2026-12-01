"""Tests for the gemstone_hub1 entity actions."""

from __future__ import annotations

from collections import Counter
from typing import Any

import pytest

pytest.importorskip("pytest_homeassistant_custom_component")

import voluptuous as vol
from homeassistant.const import ATTR_ENTITY_ID, CONF_HOST
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.gemstone_hub1.protocol import Pattern

from .conftest import HOST, LOCAL_KEY, FakeHub

LIGHT = "light.backyard"
DOMAIN = "gemstone_hub1"


async def _call(
    hass: HomeAssistant, service: str, entity_id: str = LIGHT, **data: Any
) -> None:
    await hass.services.async_call(
        DOMAIN, service, {ATTR_ENTITY_ID: entity_id, **data}, blocking=True
    )
    await hass.async_block_till_done()


def _unique_and_shared(library: Any) -> tuple[Any, str]:
    """Return a pattern whose name is in one folder, and a name in several."""
    counts = Counter(entry.name.casefold() for entry in library)
    unique = next(
        entry
        for entry in library
        if counts[entry.name.casefold()] == 1 and len(entry.name) >= 6
    )
    shared = next(entry.name for entry in library if counts[entry.name.casefold()] > 1)
    return unique, shared


async def test_play_library_pattern(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_hub: FakeHub
) -> None:
    """Play by name (any case) sends power then the library blob."""
    library = init_integration.runtime_data.library
    item, _ = _unique_and_shared(library)
    await _call(hass, "play_library_pattern", pattern=f"  {item.name.upper()} ")
    assert fake_hub.writes == [(20, True), (101, item.pattern.encode())]
    state = hass.states.get(LIGHT)
    assert state.attributes["pattern"] == item.label
    assert state.attributes["animation_id"] == item.pattern.animation


async def test_play_library_pattern_with_folder(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_hub: FakeHub
) -> None:
    """A name in several folders needs the folder; with it, that one plays."""
    library = init_integration.runtime_data.library
    _, shared = _unique_and_shared(library)
    with pytest.raises(ServiceValidationError) as err:
        await _call(hass, "play_library_pattern", pattern=shared)
    assert err.value.translation_key == "pattern_not_found"
    assert "several folders" in err.value.translation_placeholders["error"]
    assert fake_hub.writes == []

    entry = next(e for e in library if e.name == shared)
    await _call(hass, "play_library_pattern", pattern=shared, folder=entry.folder)
    assert fake_hub.writes == [(20, True), (101, entry.pattern.encode())]


async def test_play_library_pattern_not_found_suggests(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_hub: FakeHub
) -> None:
    """A typo becomes a validation error carrying the suggestions."""
    library = init_integration.runtime_data.library
    item, _ = _unique_and_shared(library)
    typo = item.name[:-1] + ("x" if item.name[-1] != "x" else "y")
    with pytest.raises(ServiceValidationError) as err:
        await _call(hass, "play_library_pattern", pattern=typo, folder=item.folder)
    message = err.value.translation_placeholders["error"]
    assert "did you mean" in message
    assert item.label in message
    assert not message.startswith("'")
    assert fake_hub.writes == []


async def test_play_pattern(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_hub: FakeHub
) -> None:
    """RGB and RGBW colours, all options, exact blob."""
    await _call(
        hass,
        "play_pattern",
        colors=[[255, 0, 0], [0, 0, 255, 10]],
        animation=12,
        direction=1,
        speed=200,
        brightness=150,
        background=[0, 0, 0, 5],
    )
    expected = Pattern(
        colors=((255, 0, 0, 0), (0, 0, 255, 10)),
        animation=12,
        direction=1,
        speed=200,
        brightness=150,
        background=(0, 0, 0, 5),
    )
    assert fake_hub.writes == [(20, True), (101, expected.encode())]
    assert hass.states.get(LIGHT).attributes["pattern_colors"] == [
        [255, 0, 0, 0],
        [0, 0, 255, 10],
    ]


async def test_play_pattern_defaults_use_speed_setting(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_hub: FakeHub
) -> None:
    """Without a speed the Effect speed setting is used."""
    init_integration.runtime_data.speed = 33
    await _call(hass, "play_pattern", colors=[[1, 2, 3]])
    expected = Pattern(colors=((1, 2, 3, 0),), speed=33)
    assert fake_hub.writes == [(20, True), (101, expected.encode())]


@pytest.mark.parametrize(
    "data",
    [
        {"colors": []},
        {"colors": [[1, 2, 3]] * 11},
        {"colors": [[1, 2]]},
        {"colors": [[1, 2, 3, 4, 5]]},
        {"colors": [[256, 0, 0]]},
        {"colors": ["red"]},
        {"colors": [[1, 2, 3]], "speed": 300},
        {"colors": [[1, 2, 3]], "background": [1, 2]},
    ],
)
async def test_play_pattern_invalid(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_hub: FakeHub,
    data: dict[str, Any],
) -> None:
    """Bad input is rejected before anything is written."""
    with pytest.raises((vol.Invalid, ServiceValidationError)):
        await _call(hass, "play_pattern", **data)
    assert fake_hub.writes == []


async def test_play_pattern_value_error_is_validation_error(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_hub: FakeHub
) -> None:
    """A ValueError from Pattern.build becomes ServiceValidationError."""
    light = hass.data["light"].get_entity(LIGHT)
    with pytest.raises(ServiceValidationError) as err:
        await light.async_play_pattern(colors=[(1, 2, 3)] * 11)
    assert err.value.translation_key == "invalid_pattern"
    assert fake_hub.writes == []


async def test_send_raw_pattern(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_hub: FakeHub
) -> None:
    """A valid blob is sent as given after power."""
    blob = Pattern(colors=((255, 0, 0, 0),), animation=1, speed=128).encode()
    assert blob == "AwAAAAAAAAEAgP8DAf8AAAA="
    await _call(hass, "send_raw_pattern", dp101=blob)
    assert fake_hub.writes == [(20, True), (101, blob)]
    assert hass.states.get(LIGHT).attributes["effect"] == "Pulse"


@pytest.mark.parametrize("blob", ["not base64!", "AAAA", "BAAAAAAAAAEAgP8DAf8AAAA="])
async def test_send_raw_pattern_invalid(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_hub: FakeHub, blob: str
) -> None:
    """A blob that does not decode is rejected."""
    with pytest.raises(ServiceValidationError) as err:
        await _call(hass, "send_raw_pattern", dp101=blob)
    assert err.value.translation_key == "invalid_raw_pattern"
    assert fake_hub.writes == []


async def test_services_target_the_right_hub(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_hub: FakeHub
) -> None:
    """With two hubs, an action only reaches the targeted one."""
    second = MockConfigEntry(
        domain=DOMAIN,
        title="Front",
        unique_id="ebsecond00000000000000",
        data={
            CONF_HOST: "192.0.2.99",
            "device_id": "ebsecond00000000000000",
            "local_key": LOCAL_KEY,
        },
    )
    second.add_to_hass(hass)
    assert await hass.config_entries.async_setup(second.entry_id)
    await hass.async_block_till_done()
    fake_hub.host_writes.clear()

    await _call(hass, "play_pattern", entity_id="light.front", colors=[[1, 2, 3]])
    assert {host for host, _, _ in fake_hub.host_writes} == {"192.0.2.99"}

    fake_hub.host_writes.clear()
    await _call(hass, "play_pattern", colors=[[1, 2, 3]])
    assert {host for host, _, _ in fake_hub.host_writes} == {HOST}
