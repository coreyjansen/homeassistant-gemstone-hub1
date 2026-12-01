"""Diagnostics for the Gemstone Hub1. The key, device id and host are redacted."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant

from .const import CONF_DEVICE_ID, CONF_LOCAL_KEY
from .coordinator import GemstoneConfigEntry
from .storage import domain_data

# unique_id is the device id, so it is redacted too.
TO_REDACT = {CONF_LOCAL_KEY, CONF_DEVICE_ID, CONF_HOST, "unique_id"}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: GemstoneConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    coordinator = entry.runtime_data
    data = coordinator.data
    active = coordinator.active
    library = coordinator.library
    downloaded = domain_data(hass).downloaded
    return {
        "entry": async_redact_data(entry.as_dict(), TO_REDACT),
        "status": None
        if data is None
        else {
            "is_on": data.is_on,
            "mode": data.mode,
            "brightness_tuya": data.brightness_tuya,
            "hsv": data.hsv,
            "dps": {str(dp): value for dp, value in data.dps.items()},
        },
        "last_update_success": coordinator.last_update_success,
        "active_pattern": None
        if active is None
        else {
            "label": active.label,
            "source": list(active.source) if active.source else None,
            "dp101": active.pattern.encode(),
        },
        "live_color": None
        if coordinator.live is None
        else {
            "rgbw": list(coordinator.live.rgbw),
            "brightness": coordinator.live.brightness,
        },
        "speed": coordinator.speed,
        "selected_folder": coordinator.selected_folder,
        "library": {
            "patterns": len(library),
            "folders": len(library.folders),
            "skipped": library.skipped,
        },
        "downloaded_packs": None
        if downloaded is None
        else {
            "fetched_at": downloaded.fetched_at,
            "packs": downloaded.packs,
            "patterns": downloaded.patterns,
            "failed": None if downloaded.failed is None else list(downloaded.failed),
        },
    }
