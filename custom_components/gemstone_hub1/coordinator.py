"""Polling coordinator and command logic for the Gemstone Hub1.

The hub reports DPs 20 to 26 when polled, but DP 101 (patterns and live RGBW
colours) is write-only. What DP 101 is showing is therefore optimistic state
that this coordinator keeps: ``active`` for a pattern, ``live`` for a live
colour. At most one of them is set. Entities only read state from here and
send every command through here.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HassJob, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import (
    DEFAULT_SPEED,
    DOMAIN,
    RESTART_REFRESH_DELAY,
    SCAN_INTERVAL,
    direction_valid,
)
from .hub import GemstoneHub1Client, GemstoneHub1Error, IncompleteStatus, InvalidKey
from .library import LibraryPattern, PatternLibrary
from .protocol import (
    DP_BRIGHTNESS,
    DP_COLOR,
    DP_MODE,
    DP_PATTERN,
    DP_POWER,
    MODE_COLOUR,
    MODE_WHITE,
    RGBW,
    TUYA_MAX_BRIGHTNESS,
    Pattern,
    brightness_to_tuya,
    decode_hsv,
    encode_hsv,
    encode_live_color,
    encode_restart,
    scale_rgbw,
    tuya_to_brightness,
)

_LOGGER = logging.getLogger(__name__)

type GemstoneConfigEntry = ConfigEntry[GemstoneHub1Coordinator]


@dataclass(frozen=True, slots=True)
class Hub1Data:
    """What the hub last reported (or what a command just set)."""

    is_on: bool | None
    mode: str | None
    brightness_tuya: int | None
    hsv: tuple[float, float, int] | None
    dps: dict[int, Any] = field(default_factory=dict)

    @classmethod
    def from_dps(cls, dps: dict[int, Any]) -> Hub1Data:
        """Parse a status dict with int keys."""
        power = dps.get(DP_POWER)
        mode = dps.get(DP_MODE)
        brightness = dps.get(DP_BRIGHTNESS)
        hsv: tuple[float, float, int] | None = None
        if (raw := dps.get(DP_COLOR)) is not None:
            try:
                hsv = decode_hsv(raw)
            except ValueError:
                _LOGGER.debug("Ignoring malformed colour DP value %r", raw)
        return cls(
            is_on=power if isinstance(power, bool) else None,
            mode=mode if isinstance(mode, str) else None,
            brightness_tuya=(
                brightness
                if isinstance(brightness, int) and not isinstance(brightness, bool)
                else None
            ),
            hsv=hsv,
            dps=dict(dps),
        )


@dataclass(frozen=True, slots=True)
class ActivePattern:
    """The pattern Home Assistant last sent to DP 101."""

    pattern: Pattern
    label: str | None = None
    # (folder, name) when it came from the library, else None.
    source: tuple[str, str] | None = None


@dataclass(frozen=True, slots=True)
class LiveColor:
    """The live RGBW colour Home Assistant last sent to DP 101 (type 0x00)."""

    # The colour at full brightness, as the user chose it.
    rgbw: RGBW
    # Home Assistant brightness 1-255; every channel is scaled by it on send.
    brightness: int = 255

    def encode(self) -> str:
        """Return the base64 DP 101 message for the scaled colour."""
        return encode_live_color(scale_rgbw(self.rgbw, self.brightness))


class GemstoneHub1Coordinator(DataUpdateCoordinator[Hub1Data]):
    """Poll the hub and own the optimistic playback state."""

    config_entry: GemstoneConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: GemstoneConfigEntry,
        client: GemstoneHub1Client,
        library: PatternLibrary,
    ) -> None:
        """Initialise the coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=SCAN_INTERVAL,
        )
        self.client = client
        self.library = library
        self.active: ActivePattern | None = None
        self.live: LiveColor | None = None
        self.speed: int = DEFAULT_SPEED
        folders = library.folders
        self.selected_folder: str | None = folders[0] if folders else None
        # (mode, raw colour) seen on the first poll after a DP 101 send.
        self._snapshot: tuple[Any, Any] | None = None
        # Bumped on every DP 101 send, so a poll that started before the send
        # does not take the snapshot.
        self._generation = 0
        # Cancels the delayed poll scheduled after a restart command.
        self._unsub_restart_refresh: CALLBACK_TYPE | None = None

    @property
    def current_brightness(self) -> int | None:
        """Return the HA brightness (1-255) of whatever is showing."""
        if (active := self.active) is not None:
            return max(1, active.pattern.brightness)
        if (live := self.live) is not None:
            return live.brightness
        data = self.data
        if data.mode == MODE_WHITE:
            if data.brightness_tuya is None:
                return None
            return tuya_to_brightness(data.brightness_tuya)
        if data.hsv is None:
            return None
        return tuya_to_brightness(data.hsv[2])

    # Polling

    async def _async_update_data(self) -> Hub1Data:
        generation = self._generation
        try:
            dps = await self.client.async_status()
        except IncompleteStatus as err:
            if self.data is None:
                raise UpdateFailed(
                    translation_domain=DOMAIN,
                    translation_key="cannot_connect",
                    translation_placeholders={"error": str(err)},
                ) from err
            # Never let a partial reply wipe power or mode: keep the last full
            # status, overlay what did arrive, and skip the external change
            # check until a full reply comes back.
            _LOGGER.debug("%s; keeping the last full status", err)
            merged = dict(self.data.dps)
            merged.update((dp, v) for dp, v in err.dps.items() if dp != DP_PATTERN)
            return Hub1Data.from_dps(merged)
        except InvalidKey as err:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="invalid_key",
                translation_placeholders={"error": str(err)},
            ) from err
        except GemstoneHub1Error as err:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="cannot_connect",
                translation_placeholders={"error": str(err)},
            ) from err
        data = Hub1Data.from_dps(dps)
        showing = self.active is not None or self.live is not None
        if showing and generation == self._generation:
            self._check_external_change(data)
        return data

    def _check_external_change(self, data: Hub1Data) -> None:
        """Forget the pattern or live colour when another controller changed the hub."""
        current = (data.mode, data.dps.get(DP_COLOR))
        if self._snapshot is None:
            self._snapshot = current
            return
        if current != self._snapshot:
            _LOGGER.debug(
                "Mode or colour changed outside Home Assistant (%s -> %s); "
                "no longer reporting a pattern or live colour as showing",
                self._snapshot,
                current,
            )
            self.active = None
            self.live = None
            self._snapshot = None

    # Library and preferences

    def set_selected_folder(self, folder: str) -> None:
        """Browse a library folder. Never touches the lights."""
        self.selected_folder = folder
        self.async_update_listeners()

    @callback
    def set_library(self, library: PatternLibrary) -> None:
        """Swap in a rebuilt library. Never touches the lights.

        The folder being browsed is kept if it still exists, else the first
        folder is selected. The running pattern and its label are left alone.
        """
        self.library = library
        folders = library.folders
        if self.selected_folder not in folders:
            self.selected_folder = folders[0] if folders else None
        self.async_update_listeners()

    # Commands

    async def async_turn_on(self) -> None:
        """Turn on, resuming a remembered pattern or live colour."""
        if self.active is not None:
            await self._async_send_pattern(self.active, power=True)
            return
        if self.live is not None:
            await self._async_send_live(self.live)
            return
        await self._async_write([(DP_POWER, True)])

    async def async_turn_off(self) -> None:
        """Turn off. A remembered pattern or live colour stays remembered."""
        await self._async_write([(DP_POWER, False)])

    async def async_set_color(
        self,
        hs_color: tuple[float, float] | None = None,
        brightness: int | None = None,
    ) -> None:
        """Show a solid colour. Brightness (HA 1-255) is the V of DP 24."""
        data = self.data
        if hs_color is not None:
            hue, saturation = hs_color
        elif data.hsv is not None:
            hue, saturation, _ = data.hsv
        else:
            hue, saturation = 0.0, 0.0
        if brightness is not None:
            value = brightness_to_tuya(brightness)
        elif data.mode == MODE_COLOUR and data.hsv is not None and data.hsv[2] > 0:
            value = data.hsv[2]
        elif data.brightness_tuya is not None:
            value = data.brightness_tuya
        else:
            value = TUYA_MAX_BRIGHTNESS
        await self._async_write(
            [
                (DP_POWER, True),
                (DP_MODE, MODE_COLOUR),
                (DP_COLOR, encode_hsv(hue, saturation, value)),
            ],
            clear_playback=True,
        )

    async def async_set_white(self, brightness: int | None = None) -> None:
        """Show white. Brightness (HA 1-255) goes to DP 22."""
        data = self.data
        if brightness is not None:
            value = brightness_to_tuya(brightness)
        elif data.brightness_tuya is not None:
            value = data.brightness_tuya
        else:
            value = TUYA_MAX_BRIGHTNESS
        await self._async_write(
            [(DP_POWER, True), (DP_MODE, MODE_WHITE), (DP_BRIGHTNESS, value)],
            clear_playback=True,
        )

    async def async_set_rgbw(
        self, rgbw: Sequence[int], brightness: int | None = None
    ) -> None:
        """Turn on and show a live RGBW colour (DP 101 message type 0x00).

        ``rgbw`` is the colour at full brightness. Brightness (HA 1-255) scales
        every channel; without one, the brightness showing now is kept.
        """
        if brightness is None:
            brightness = self.current_brightness or 255
        r, g, b, w = rgbw
        live = LiveColor(rgbw=(r, g, b, w), brightness=max(1, min(255, brightness)))
        await self._async_send_live(live)

    async def async_set_brightness(self, brightness: int) -> None:
        """Change brightness of whatever is showing and turn on."""
        if self.active is not None:
            await self.async_update_active(brightness=brightness)
        elif self.live is not None:
            await self.async_set_rgbw(self.live.rgbw, brightness)
        elif self.data.mode == MODE_WHITE:
            await self.async_set_white(brightness)
        else:
            await self.async_set_color(None, brightness)

    async def async_play(
        self,
        pattern: Pattern,
        label: str | None = None,
        source: tuple[str, str] | None = None,
    ) -> None:
        """Turn on and play a pattern."""
        await self._async_send_pattern(
            ActivePattern(pattern=pattern, label=label, source=source), power=True
        )

    async def async_play_library(self, item: LibraryPattern) -> None:
        """Turn on and play a library pattern."""
        await self.async_play(item.pattern, item.label, (item.folder, item.name))

    async def async_update_active(self, **changes: int) -> None:
        """Turn on and re-send the active pattern with some fields changed.

        ``changes`` are Pattern fields such as animation or brightness (0-255).
        A new animation that does not accept the current direction resets the
        direction to 0 in the same send.
        """
        if self.active is None:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="no_active_pattern"
            )
        pattern = self.active.pattern
        if (
            "animation" in changes
            and "direction" not in changes
            and not direction_valid(changes["animation"], pattern.direction)
        ):
            changes["direction"] = 0
        await self._async_send_pattern(
            replace(self.active, pattern=replace(pattern, **changes)),
            power=True,
        )

    async def async_set_speed(self, speed: int) -> None:
        """Store the effect speed and re-apply it to a running pattern.

        Never turns the lights on: while off, the remembered pattern is updated
        and the new speed is sent on the next turn on.
        """
        self.speed = speed
        if self.active is None:
            self.async_update_listeners()
            return
        await self._async_apply_to_active(self.active, speed=speed)

    async def async_set_direction(self, direction: int) -> None:
        """Re-apply the running pattern with a new direction byte.

        Same rules as the effect speed: never turns the lights on; while off,
        only the remembered pattern is updated.
        """
        if self.active is None:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="no_active_pattern"
            )
        await self._async_apply_to_active(self.active, direction=direction)

    async def _async_apply_to_active(
        self, active: ActivePattern, **changes: int
    ) -> None:
        """Re-send the active pattern while on, or just remember it while off."""
        updated = replace(active, pattern=replace(active.pattern, **changes))
        if self.data.is_on:
            await self._async_send_pattern(updated, power=False)
        else:
            self.active = updated
            self.async_update_listeners()

    async def async_restart_controller(self) -> None:
        """Ask the hub to restart (DP 101 message type 0x08).

        Confirmed on a real hub: it is unreachable for about 5 seconds, then
        comes back still on, but with its stored colour (DP 24) emptied.
        Playback state is left alone and the next poll is delayed until the
        hub has had time to boot.
        """
        await self._async_write([(DP_PATTERN, encode_restart())], refresh=False)
        if self._unsub_restart_refresh is not None:
            self._unsub_restart_refresh()
        self._unsub_restart_refresh = async_call_later(
            self.hass,
            RESTART_REFRESH_DELAY,
            HassJob(self._async_refresh_after_restart, cancel_on_shutdown=True),
        )

    async def _async_refresh_after_restart(self, _now: Any) -> None:
        self._unsub_restart_refresh = None
        await self.async_request_refresh()

    async def async_shutdown(self) -> None:
        """Cancel a pending post-restart poll too."""
        if self._unsub_restart_refresh is not None:
            self._unsub_restart_refresh()
            self._unsub_restart_refresh = None
        await super().async_shutdown()

    # Internals

    async def _async_send_pattern(self, active: ActivePattern, *, power: bool) -> None:
        await self._async_send_dp101(
            active.pattern.encode(), power=power, active=active
        )

    async def _async_send_live(self, live: LiveColor) -> None:
        await self._async_send_dp101(live.encode(), power=True, live=live)

    async def _async_send_dp101(
        self,
        dp101: str,
        *,
        power: bool,
        active: ActivePattern | None = None,
        live: LiveColor | None = None,
    ) -> None:
        """Send a DP 101 message and restart external change detection."""
        writes: list[tuple[int, Any]] = []
        if power:
            writes.append((DP_POWER, True))
        writes.append((DP_PATTERN, dp101))
        self._generation += 1
        self._snapshot = None
        await self._async_write(writes, active=active, live=live)

    async def _async_write(
        self,
        writes: Sequence[tuple[int, Any]],
        *,
        active: ActivePattern | None = None,
        live: LiveColor | None = None,
        clear_playback: bool = False,
        refresh: bool = True,
    ) -> None:
        """Send DPs, then apply them optimistically and schedule a refresh.

        Playback state only changes once the write succeeded: ``active`` or
        ``live`` replaces it after a DP 101 send (the two never coexist), and
        ``clear_playback`` forgets both after a solid colour or white command.
        With ``refresh`` False only the write happens (used for a restart).
        """
        try:
            await self.client.async_write(writes)
        except InvalidKey as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="invalid_key",
                translation_placeholders={"error": str(err)},
            ) from err
        except GemstoneHub1Error as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="cannot_connect",
                translation_placeholders={"error": str(err)},
            ) from err
        if not refresh:
            return
        if active is not None:
            self.active = active
            self.live = None
        elif live is not None:
            self.live = live
            self.active = None
        elif clear_playback:
            self.active = None
            self.live = None
            self._snapshot = None
        dps = dict(self.data.dps) if self.data is not None else {}
        dps.update((dp, value) for dp, value in writes if dp != DP_PATTERN)
        self.async_set_updated_data(Hub1Data.from_dps(dps))
        await self.async_request_refresh()
