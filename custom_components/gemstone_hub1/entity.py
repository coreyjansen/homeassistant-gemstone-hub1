"""Base entity for the Gemstone Hub1."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import CONF_DEVICE_ID, DOMAIN, MANUFACTURER, MODEL
from .coordinator import GemstoneHub1Coordinator


class GemstoneHub1Entity(CoordinatorEntity[GemstoneHub1Coordinator]):
    """Common device info and unique id handling."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: GemstoneHub1Coordinator, key: str) -> None:
        """Initialise the entity. ``key`` makes the unique id."""
        super().__init__(coordinator)
        entry = coordinator.config_entry
        device_id: str = entry.data[CONF_DEVICE_ID]
        self._attr_unique_id = f"{device_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, device_id)},
            manufacturer=MANUFACTURER,
            model=MODEL,
            name=entry.title,
        )
