"""Button platform for the Gemstone Hub1: library update and controller restart."""

from __future__ import annotations

from homeassistant.components.button import ButtonDeviceClass, ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import GemstoneConfigEntry, GemstoneHub1Coordinator
from .entity import GemstoneHub1Entity
from .pack_update import async_update_library

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: GemstoneConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the hub's buttons."""
    coordinator = entry.runtime_data
    async_add_entities(
        [
            GemstoneHub1UpdateLibraryButton(coordinator),
            GemstoneHub1RestartButton(coordinator),
        ]
    )


class GemstoneHub1UpdateLibraryButton(GemstoneHub1Entity, ButtonEntity):
    """Download the vendor's pattern packs into the library of every hub.

    It only talks to the vendor's website, so it works while the hub is offline.
    """

    _attr_translation_key = "update_library"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: GemstoneHub1Coordinator) -> None:
        """Initialise the button."""
        super().__init__(coordinator, "update_library")

    @property
    def available(self) -> bool:
        """Always available: the hub is not involved."""
        return True

    async def async_press(self) -> None:
        """Run the download for the whole install."""
        await async_update_library(self.hass)


class GemstoneHub1RestartButton(GemstoneHub1Entity, ButtonEntity):
    """Restart the hub (DP 101 message type 0x08)."""

    _attr_translation_key = "restart_controller"
    _attr_device_class = ButtonDeviceClass.RESTART
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: GemstoneHub1Coordinator) -> None:
        """Initialise the button."""
        super().__init__(coordinator, "restart_controller")

    async def async_press(self) -> None:
        """Send the restart command."""
        await self.coordinator.async_restart_controller()
