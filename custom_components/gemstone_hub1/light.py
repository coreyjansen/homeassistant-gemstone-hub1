"""Light platform for the Gemstone Hub1.

One light per hub. Solid HS colour and white use the standard Tuya DPs; RGBW
colour with a real white channel is a DP 101 live colour message. The hub's
animated patterns (also DP 101) are exposed as effects and through the
integration's actions.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, ClassVar

from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_EFFECT,
    ATTR_HS_COLOR,
    ATTR_RGBW_COLOR,
    ATTR_WHITE,
    ColorMode,
    LightEntity,
    LightEntityFeature,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util.color import color_hs_to_RGB

from .const import (
    ANIMATION_NAMES,
    ATTR_ANIMATION_ID,
    ATTR_DIRECTION,
    ATTR_DIRECTION_NAME,
    ATTR_PATTERN,
    ATTR_PATTERN_COLORS,
    ATTR_SPEED,
    DOMAIN,
    EFFECT_SOLID,
    animation_id,
    animation_name,
    direction_name,
)
from .coordinator import GemstoneConfigEntry, GemstoneHub1Coordinator
from .entity import GemstoneHub1Entity
from .protocol import MODE_WHITE, RGBW, Pattern, rgb_to_rgbw

PARALLEL_UPDATES = 1

WHITE_RGBW: RGBW = (0, 0, 0, 255)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: GemstoneConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the hub's light."""
    async_add_entities([GemstoneHub1Light(entry.runtime_data)])


def _invalid(key: str, error: Exception | str) -> ServiceValidationError:
    message = error.args[0] if isinstance(error, Exception) and error.args else error
    return ServiceValidationError(
        translation_domain=DOMAIN,
        translation_key=key,
        translation_placeholders={"error": str(message)},
    )


class GemstoneHub1Light(GemstoneHub1Entity, LightEntity):
    """The hub's light run."""

    _attr_name = None
    _attr_supported_color_modes: ClassVar[set[ColorMode]] = {
        ColorMode.HS,
        ColorMode.RGBW,
        ColorMode.WHITE,
    }
    _attr_supported_features = LightEntityFeature.EFFECT
    _attr_effect_list: ClassVar[list[str]] = [EFFECT_SOLID, *ANIMATION_NAMES.values()]

    def __init__(self, coordinator: GemstoneHub1Coordinator) -> None:
        """Initialise the light."""
        super().__init__(coordinator, "light")

    # State

    @property
    def is_on(self) -> bool | None:
        """Return whether the lights are on."""
        return self.coordinator.data.is_on

    @property
    def color_mode(self) -> ColorMode:
        """Return RGBW for a live colour, else white or HS depending on DP 21."""
        if self.coordinator.live is not None:
            return ColorMode.RGBW
        if self.coordinator.data.mode == MODE_WHITE:
            return ColorMode.WHITE
        return ColorMode.HS

    @property
    def hs_color(self) -> tuple[float, float] | None:
        """Return the solid colour from DP 24."""
        if (hsv := self.coordinator.data.hsv) is None:
            return None
        return (hsv[0], hsv[1])

    @property
    def rgbw_color(self) -> RGBW | None:
        """Return the live colour at full brightness."""
        if (live := self.coordinator.live) is None:
            return None
        return live.rgbw

    @property
    def brightness(self) -> int | None:
        """Return the brightness of whatever is showing."""
        return self.coordinator.current_brightness

    @property
    def effect(self) -> str | None:
        """Return the playing pattern's animation, or Solid."""
        if (active := self.coordinator.active) is not None:
            return animation_name(active.pattern.animation)
        return EFFECT_SOLID

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Describe the pattern Home Assistant last sent."""
        active = self.coordinator.active
        if active is None:
            return {
                ATTR_PATTERN: None,
                ATTR_ANIMATION_ID: None,
                ATTR_DIRECTION: None,
                ATTR_DIRECTION_NAME: None,
                ATTR_SPEED: None,
                ATTR_PATTERN_COLORS: None,
            }
        pattern = active.pattern
        return {
            ATTR_PATTERN: active.label,
            ATTR_ANIMATION_ID: pattern.animation,
            ATTR_DIRECTION: pattern.direction,
            ATTR_DIRECTION_NAME: direction_name(pattern.animation, pattern.direction),
            ATTR_SPEED: pattern.speed,
            ATTR_PATTERN_COLORS: [list(color) for color in pattern.colors],
        }

    # Commands

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn on with optional colour, RGBW colour, white, brightness or effect."""
        coordinator = self.coordinator
        hs_color: tuple[float, float] | None = kwargs.get(ATTR_HS_COLOR)
        rgbw_color: RGBW | None = kwargs.get(ATTR_RGBW_COLOR)
        white = ATTR_WHITE in kwargs
        brightness: int | None = kwargs.get(ATTR_BRIGHTNESS)
        if brightness is None and white:
            brightness = kwargs[ATTR_WHITE]
        effect: str | None = kwargs.get(ATTR_EFFECT)

        if effect is not None:
            await self._async_apply_effect(
                effect, hs_color, rgbw_color, white, brightness
            )
        elif hs_color is not None:
            await coordinator.async_set_color(hs_color, brightness)
        elif rgbw_color is not None:
            await coordinator.async_set_rgbw(rgbw_color, brightness)
        elif white:
            await coordinator.async_set_white(brightness)
        elif brightness is not None:
            await coordinator.async_set_brightness(brightness)
        else:
            await coordinator.async_turn_on()

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn off; a pattern or live colour is remembered for the next turn on."""
        await self.coordinator.async_turn_off()

    async def _async_apply_effect(
        self,
        effect: str,
        hs_color: tuple[float, float] | None,
        rgbw_color: RGBW | None,
        white: bool,
        brightness: int | None,
    ) -> None:
        coordinator = self.coordinator
        no_color = hs_color is None and rgbw_color is None and not white
        if effect == EFFECT_SOLID:
            if rgbw_color is not None:
                await coordinator.async_set_rgbw(rgbw_color, brightness)
            elif no_color and (live := coordinator.live) is not None:
                await coordinator.async_set_rgbw(live.rgbw, brightness)
            elif white or (hs_color is None and coordinator.data.mode == MODE_WHITE):
                await coordinator.async_set_white(brightness)
            else:
                await coordinator.async_set_color(hs_color, brightness)
            return

        anim = animation_id(effect)
        if anim is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="unknown_effect",
                translation_placeholders={"effect": effect},
            )

        if coordinator.active is not None and no_color:
            # The coordinator resets a direction the new animation rejects.
            changes: dict[str, int] = {"animation": anim}
            if brightness is not None:
                changes["brightness"] = brightness
            await coordinator.async_update_active(**changes)
            return

        # No pattern running (or a new colour was asked for): animate one colour.
        if white:
            color = WHITE_RGBW
        elif hs_color is not None:
            color = rgb_to_rgbw(color_hs_to_RGB(*hs_color))
        elif rgbw_color is not None:
            color = rgbw_color
        else:
            color = self._current_color()
        if brightness is None:
            brightness = self.brightness or 255
        pattern = Pattern(
            colors=(color,),
            animation=anim,
            speed=coordinator.speed,
            brightness=brightness,
        )
        await coordinator.async_play(pattern)

    def _current_color(self) -> RGBW:
        """Return the solid colour showing now, at full value, as RGBW."""
        if (live := self.coordinator.live) is not None:
            return live.rgbw
        data = self.coordinator.data
        if data.mode == MODE_WHITE:
            return WHITE_RGBW
        if data.hsv is None:
            return WHITE_RGBW
        return rgb_to_rgbw(color_hs_to_RGB(data.hsv[0], data.hsv[1]))

    # Entity actions (registered in services.py)

    async def async_play_library_pattern(
        self, pattern: str, folder: str | None = None
    ) -> None:
        """Play a library pattern by name."""
        try:
            item = self.coordinator.library.find(pattern, folder)
        except LookupError as err:
            raise _invalid("pattern_not_found", err) from err
        await self.coordinator.async_play_library(item)

    async def async_play_pattern(
        self,
        colors: Sequence[Sequence[int]],
        animation: int = 0,
        direction: int = 0,
        speed: int | None = None,
        brightness: int = 255,
        background: Sequence[int] = (0, 0, 0, 0),
    ) -> None:
        """Build and play a pattern from colours and settings."""
        try:
            built = Pattern.build(
                [tuple(color) for color in colors],
                animation=animation,
                direction=direction,
                speed=self.coordinator.speed if speed is None else speed,
                brightness=brightness,
                background=tuple(background),
            )
        except ValueError as err:
            raise _invalid("invalid_pattern", err) from err
        await self.coordinator.async_play(built)

    async def async_send_raw_pattern(self, dp101: str) -> None:
        """Play a raw DP 101 blob after checking that it decodes."""
        try:
            decoded = Pattern.decode(dp101)
        except ValueError as err:
            raise _invalid("invalid_raw_pattern", err) from err
        await self.coordinator.async_play(decoded)
