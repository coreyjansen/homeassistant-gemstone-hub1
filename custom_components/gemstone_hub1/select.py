"""Select platform for the Gemstone Hub1: the pattern library and direction.

The library holds well over a thousand patterns, too many for one dropdown,
so one select picks the folder and the other offers that folder's patterns.
A third select changes the running pattern's direction.
"""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from .const import DOMAIN, direction_options
from .coordinator import GemstoneConfigEntry, GemstoneHub1Coordinator
from .entity import GemstoneHub1Entity

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: GemstoneConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the library and direction selects."""
    coordinator = entry.runtime_data
    async_add_entities(
        [
            GemstoneHub1LibraryFolderSelect(coordinator),
            GemstoneHub1LibraryPatternSelect(coordinator),
            GemstoneHub1DirectionSelect(coordinator),
        ]
    )


class GemstoneHub1LibraryFolderSelect(GemstoneHub1Entity, SelectEntity, RestoreEntity):
    """Pick the library folder to browse. Never touches the lights."""

    _attr_translation_key = "library_folder"

    def __init__(self, coordinator: GemstoneHub1Coordinator) -> None:
        """Initialise the folder select."""
        super().__init__(coordinator, "library_folder")

    async def async_added_to_hass(self) -> None:
        """Restore the folder chosen before a restart."""
        await super().async_added_to_hass()
        if (last := await self.async_get_last_state()) is None:
            return
        if last.state in self.coordinator.library.folders:
            self.coordinator.selected_folder = last.state

    @property
    def options(self) -> list[str]:
        """Return every library folder."""
        return self.coordinator.library.folders

    @property
    def current_option(self) -> str | None:
        """Return the folder being browsed."""
        return self.coordinator.selected_folder

    async def async_select_option(self, option: str) -> None:
        """Browse another folder."""
        self.coordinator.set_selected_folder(option)


class GemstoneHub1LibraryPatternSelect(GemstoneHub1Entity, SelectEntity):
    """Play a pattern from the folder being browsed."""

    _attr_translation_key = "library_pattern"

    def __init__(self, coordinator: GemstoneHub1Coordinator) -> None:
        """Initialise the pattern select."""
        super().__init__(coordinator, "library_pattern")

    @property
    def options(self) -> list[str]:
        """Return the pattern names in the selected folder."""
        folder = self.coordinator.selected_folder
        if folder is None:
            return []
        return self.coordinator.library.names(folder)

    @property
    def current_option(self) -> str | None:
        """Return the playing library pattern if it is in the selected folder."""
        active = self.coordinator.active
        if active is None or active.source is None:
            return None
        folder, name = active.source
        if folder != self.coordinator.selected_folder:
            return None
        return name

    async def async_select_option(self, option: str) -> None:
        """Play the chosen pattern."""
        folder = self.coordinator.selected_folder
        item = (
            self.coordinator.library.get(folder, option) if folder is not None else None
        )
        if item is None:
            # HA already checks the option is in options, so this only happens
            # if the library changed underneath the entity.
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="pattern_not_found",
                translation_placeholders={"error": f"{folder} / {option}"},
            )
        await self.coordinator.async_play_library(item)


class GemstoneHub1DirectionSelect(GemstoneHub1Entity, SelectEntity):
    """Direction of the running pattern (the spacing, for IsoFade).

    The options depend on the pattern's animation. Choosing one re-sends the
    pattern with the new direction byte; like the effect speed, it never turns
    the lights on.
    """

    _attr_translation_key = "direction"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: GemstoneHub1Coordinator) -> None:
        """Initialise the direction select."""
        super().__init__(coordinator, "direction")

    @property
    def available(self) -> bool:
        """Available while a pattern with a direction choice is remembered."""
        return super().available and len(self.options) > 1

    @property
    def options(self) -> list[str]:
        """Return the directions the running pattern's animation accepts."""
        if (active := self.coordinator.active) is None:
            return []
        return direction_options(active.pattern.animation)

    @property
    def current_option(self) -> str | None:
        """Return the running pattern's direction, or None if it is not valid."""
        if (active := self.coordinator.active) is None:
            return None
        options = direction_options(active.pattern.animation)
        direction = active.pattern.direction
        return options[direction] if direction < len(options) else None

    async def async_select_option(self, option: str) -> None:
        """Re-send the running pattern with the chosen direction."""
        options = self.options
        if option not in options:
            # HA checks the option against options already, so this only
            # happens if the pattern changed underneath the entity.
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="invalid_direction",
                translation_placeholders={"direction": option},
            )
        await self.coordinator.async_set_direction(options.index(option))
