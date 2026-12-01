"""Number platform for the Gemstone Hub1: effect speed."""

from __future__ import annotations

from homeassistant.components.number import NumberMode, RestoreNumber
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import GemstoneConfigEntry, GemstoneHub1Coordinator
from .entity import GemstoneHub1Entity

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: GemstoneConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the effect speed slider."""
    async_add_entities([GemstoneHub1EffectSpeed(entry.runtime_data)])


class GemstoneHub1EffectSpeed(GemstoneHub1Entity, RestoreNumber):
    """Speed for effects Home Assistant builds, 0 to 255.

    Moving it re-sends a running pattern at the new speed and stores the value
    for later effects. It never turns the lights on.
    """

    _attr_translation_key = "effect_speed"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_native_min_value = 0
    _attr_native_max_value = 255
    _attr_native_step = 1
    _attr_mode = NumberMode.SLIDER

    def __init__(self, coordinator: GemstoneHub1Coordinator) -> None:
        """Initialise the slider."""
        super().__init__(coordinator, "effect_speed")

    async def async_added_to_hass(self) -> None:
        """Restore the speed chosen before a restart."""
        await super().async_added_to_hass()
        last = await self.async_get_last_number_data()
        if last is not None and last.native_value is not None:
            value = int(last.native_value)
            if 0 <= value <= 255:
                self.coordinator.speed = value

    @property
    def native_value(self) -> float:
        """Return the stored speed."""
        return float(self.coordinator.speed)

    async def async_set_native_value(self, value: float) -> None:
        """Store the speed and re-apply it to a running pattern."""
        await self.coordinator.async_set_speed(int(value))
