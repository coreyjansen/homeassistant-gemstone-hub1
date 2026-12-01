"""Tests for setup, unload, polling, library loading and diagnostics."""

from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest

pytest.importorskip("pytest_homeassistant_custom_component")

from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_ON, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.gemstone_hub1.const import SCAN_INTERVAL
from custom_components.gemstone_hub1.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.gemstone_hub1.hub import (
    CannotConnect,
    IncompleteStatus,
)
from custom_components.gemstone_hub1.protocol import Pattern

from .conftest import DEVICE_ID, HOST, LOCAL_KEY, FakeHub

LIGHT = "light.backyard"


async def test_setup_and_unload(
    hass: HomeAssistant, init_integration: MockConfigEntry
) -> None:
    """The entry loads, creates its entities and unloads cleanly."""
    entry = init_integration
    assert entry.state is ConfigEntryState.LOADED
    assert hass.states.get(LIGHT).state == STATE_ON
    assert hass.states.get("select.backyard_library_folder") is not None
    assert hass.states.get("select.backyard_library_pattern") is not None
    assert hass.states.get("number.backyard_effect_speed") is not None
    assert hass.states.get("select.backyard_direction") is not None
    assert hass.states.get("button.backyard_update_pattern_library") is not None
    assert hass.states.get("button.backyard_restart_controller") is not None
    for service in (
        "play_library_pattern",
        "play_pattern",
        "send_raw_pattern",
        "update_library",
    ):
        assert hass.services.has_service("gemstone_hub1", service)

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.NOT_LOADED


async def test_setup_retry_when_offline(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    fake_hub: FakeHub,
    config_entry: MockConfigEntry,
) -> None:
    """An unreachable hub at startup puts the entry in setup retry."""
    fake_hub.status_error = CannotConnect(
        "Network Error: Device Unreachable (code 905)"
    )
    config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert config_entry.state is ConfigEntryState.SETUP_RETRY


async def test_unavailable_on_poll_failure(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_hub: FakeHub,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A failed poll makes entities unavailable; the next good poll restores them."""
    fake_hub.status_error = CannotConnect("Timeout Waiting for Device (code 902)")
    freezer.tick(SCAN_INTERVAL)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get(LIGHT).state == STATE_UNAVAILABLE
    assert hass.states.get("select.backyard_library_folder").state == STATE_UNAVAILABLE

    fake_hub.status_error = None
    freezer.tick(SCAN_INTERVAL)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get(LIGHT).state == STATE_ON


async def test_partial_status_keeps_last_full(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_hub: FakeHub,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A partial status (no DP 20) never wipes power or mode."""
    fake_hub.next_status_error = IncompleteStatus({101: "AwAA", 22: 500})
    freezer.tick(SCAN_INTERVAL)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    state = hass.states.get(LIGHT)
    assert state.state == STATE_ON
    assert state.attributes["color_mode"] == "white"
    coordinator = init_integration.runtime_data
    assert coordinator.data.is_on is True
    assert coordinator.data.brightness_tuya == 500
    assert 101 not in coordinator.data.dps


async def test_partial_status_on_first_poll_fails_setup(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    fake_hub: FakeHub,
    config_entry: MockConfigEntry,
) -> None:
    """With nothing to merge onto, a partial status is a failed poll."""
    fake_hub.status_error = IncompleteStatus({101: "AwAA"})
    config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert config_entry.state is ConfigEntryState.SETUP_RETRY


def _write_user_pack(config_dir: Path, rows: object) -> None:
    folder = config_dir / "gemstone_hub1"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "patterns.json").write_text(json.dumps(rows), encoding="utf-8")


async def test_user_pattern_pack_is_merged(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    fake_hub: FakeHub,
    config_entry: MockConfigEntry,
    tmp_path: Path,
) -> None:
    """<config>/gemstone_hub1/patterns.json adds folders to the library."""
    hass.config.config_dir = str(tmp_path)
    blob = Pattern(colors=((1, 2, 3, 0),), animation=5).encode()
    _write_user_pack(tmp_path, [{"folder": "My Pack", "name": "Mine", "dp101": blob}])
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    library = config_entry.runtime_data.library
    assert "My Pack" in library.folders
    assert library.get("My Pack", "Mine").pattern.animation == 5
    assert len(library) > 1000


async def test_broken_user_pattern_pack_is_ignored(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    fake_hub: FakeHub,
    config_entry: MockConfigEntry,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A user file that is not valid JSON logs a warning and setup continues."""
    hass.config.config_dir = str(tmp_path)
    folder = tmp_path / "gemstone_hub1"
    folder.mkdir()
    (folder / "patterns.json").write_text("{not json", encoding="utf-8")
    config_entry.add_to_hass(hass)
    with caplog.at_level(logging.WARNING):
        assert await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()
    assert config_entry.state is ConfigEntryState.LOADED
    assert "Ignoring the pattern file" in caplog.text
    assert len(config_entry.runtime_data.library) > 1000


async def test_diagnostics_redacts_secrets(
    hass: HomeAssistant, init_integration: MockConfigEntry
) -> None:
    """Key, device id and host never appear in diagnostics."""
    coordinator = init_integration.runtime_data
    folder = coordinator.library.folders[0]
    item = coordinator.library.get(folder, coordinator.library.names(folder)[0])
    await coordinator.async_play_library(item)
    await hass.async_block_till_done()

    diag = await async_get_config_entry_diagnostics(hass, init_integration)
    text = json.dumps(diag, default=str)
    assert LOCAL_KEY not in text
    assert DEVICE_ID not in text
    assert HOST not in text
    assert diag["entry"]["data"]["local_key"] == "**REDACTED**"
    assert diag["entry"]["unique_id"] == "**REDACTED**"
    assert diag["status"]["is_on"] is True
    assert diag["active_pattern"]["label"] == item.label
    assert diag["library"]["patterns"] == len(coordinator.library)
