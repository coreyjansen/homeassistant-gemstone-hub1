"""Tests for the Restart controller button (DP 101 type 0x08, hardware untested)."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest

pytest.importorskip("pytest_homeassistant_custom_component")

from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.button import ButtonDeviceClass
from homeassistant.const import ATTR_ENTITY_ID, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.gemstone_hub1.const import RESTART_REFRESH_DELAY
from custom_components.gemstone_hub1.hub import CannotConnect
from custom_components.gemstone_hub1.protocol import Pattern

from .conftest import FakeHub

LIGHT = "light.backyard"
RESTART = "button.backyard_restart_controller"


async def _press(hass: HomeAssistant) -> None:
    await hass.services.async_call(
        "button", "press", {ATTR_ENTITY_ID: RESTART}, blocking=True
    )
    await hass.async_block_till_done()


async def test_restart_button_entity(
    hass: HomeAssistant, init_integration: MockConfigEntry
) -> None:
    """One restart button per hub, a config entity with the restart class."""
    state = hass.states.get(RESTART)
    assert state is not None
    assert state.attributes["device_class"] == ButtonDeviceClass.RESTART
    assert state.attributes["friendly_name"] == "Backyard Restart controller"
    entry = er.async_get(hass).async_get(RESTART)
    assert entry is not None
    assert entry.entity_category is EntityCategory.CONFIG


async def test_restart_writes_only_dp101(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_hub: FakeHub,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Pressing writes 08 00 00 00 to DP 101, keeps playback, polls later."""
    coordinator: Any = init_integration.runtime_data
    pattern = Pattern(colors=((1, 2, 3, 4),), animation=5, direction=1)
    await coordinator.async_play(pattern, "Test / Pattern")
    await hass.async_block_till_done()
    active = coordinator.active
    before = hass.states.get(LIGHT).attributes
    fake_hub.writes.clear()

    # Let the debouncer from the play command cool down first.
    freezer.tick(timedelta(seconds=15))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    status_calls = fake_hub.status_calls

    await _press(hass)
    assert fake_hub.writes == [(101, "CAAAAA==")]
    assert coordinator.active is active
    assert coordinator.live is None
    assert hass.states.get(LIGHT).attributes == before
    # No immediate poll while the hub reboots.
    assert fake_hub.status_calls == status_calls

    freezer.tick(timedelta(seconds=RESTART_REFRESH_DELAY))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert fake_hub.status_calls == status_calls + 1
    assert coordinator.active is active


async def test_restart_keeps_live_colour(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_hub: FakeHub
) -> None:
    """A remembered live colour is left alone too."""
    coordinator: Any = init_integration.runtime_data
    await coordinator.async_set_rgbw((1, 2, 3, 4))
    await hass.async_block_till_done()
    live = coordinator.live
    fake_hub.writes.clear()
    await _press(hass)
    assert fake_hub.writes == [(101, "CAAAAA==")]
    assert coordinator.live is live
    assert coordinator.active is None


async def test_restart_write_failure(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_hub: FakeHub
) -> None:
    """A failed write raises the usual translated error and schedules nothing."""
    coordinator: Any = init_integration.runtime_data
    fake_hub.write_error = CannotConnect("Network Error: Device Unreachable (code 905)")
    with pytest.raises(HomeAssistantError) as err:
        await _press(hass)
    assert err.value.translation_key == "cannot_connect"
    assert coordinator._unsub_restart_refresh is None


async def test_unload_cancels_pending_poll(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_hub: FakeHub
) -> None:
    """Unloading the entry cancels the delayed poll after a restart."""
    coordinator: Any = init_integration.runtime_data
    await _press(hass)
    assert coordinator._unsub_restart_refresh is not None
    assert await hass.config_entries.async_unload(init_integration.entry_id)
    await hass.async_block_till_done()
    assert coordinator._unsub_restart_refresh is None
