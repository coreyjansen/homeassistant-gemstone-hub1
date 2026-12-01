"""The Gemstone Lights Hub1 integration (first-generation hub, local Tuya)."""

from __future__ import annotations

from homeassistant.const import CONF_HOST, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType

from .const import CONF_DEVICE_ID, CONF_LOCAL_KEY, DOMAIN
from .coordinator import GemstoneConfigEntry, GemstoneHub1Coordinator
from .hub import GemstoneHub1Client
from .services import async_setup_services
from .storage import domain_data, library_dir, load_library

PLATFORMS: list[Platform] = [
    Platform.BUTTON,
    Platform.LIGHT,
    Platform.NUMBER,
    Platform.SELECT,
]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

__all__ = ["GemstoneConfigEntry"]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the integration's actions once, for every hub."""
    async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: GemstoneConfigEntry) -> bool:
    """Set up one hub from a config entry."""
    # Bundled patterns, then downloaded packs, then the user's own file.
    library, downloaded = await hass.async_add_executor_job(
        load_library, library_dir(hass)
    )
    data = domain_data(hass)
    if downloaded is not None and (
        data.downloaded is None or data.downloaded.fetched_at != downloaded.fetched_at
    ):
        data.downloaded = downloaded
    client = GemstoneHub1Client(
        hass,
        entry.data[CONF_HOST],
        entry.data[CONF_DEVICE_ID],
        entry.data[CONF_LOCAL_KEY],
    )
    coordinator = GemstoneHub1Coordinator(hass, entry, client, library)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: GemstoneConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
