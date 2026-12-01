"""Actions for the Gemstone Hub1.

Registered once in async_setup. The pattern actions target the light of any
hub; their handlers are methods on the light entity (see light.py).
update_library has no target: it refreshes the pattern library of every hub
(see pack_update.py).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import voluptuous as vol
from homeassistant.components.light import DOMAIN as LIGHT_DOMAIN
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.helpers import config_validation as cv, service

from .const import (
    ATTR_ANIMATION,
    ATTR_BACKGROUND,
    ATTR_BRIGHTNESS,
    ATTR_COLORS,
    ATTR_DIRECTION,
    ATTR_DP101,
    ATTR_FOLDER,
    ATTR_PATTERN,
    ATTR_SPEED,
    DOMAIN,
    SERVICE_PLAY_LIBRARY_PATTERN,
    SERVICE_PLAY_PATTERN,
    SERVICE_SEND_RAW_PATTERN,
    SERVICE_UPDATE_LIBRARY,
)
from .pack_update import async_update_library
from .protocol import MAX_PATTERN_COLORS

_BYTE = vol.All(vol.Coerce(int), vol.Range(min=0, max=255))


def color_value(value: Any) -> list[int]:
    """Validate one colour: [r, g, b] or [r, g, b, w], each 0-255."""
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise vol.Invalid(
            f"a colour must be a list [r, g, b] or [r, g, b, w], got {value!r}"
        )
    if len(value) not in (3, 4):
        raise vol.Invalid(f"a colour needs 3 or 4 channels, got {len(value)}")
    return [_BYTE(channel) for channel in value]


PLAY_LIBRARY_PATTERN_SCHEMA: dict[vol.Marker, Any] = {
    vol.Required(ATTR_PATTERN): cv.string,
    vol.Optional(ATTR_FOLDER): cv.string,
}

PLAY_PATTERN_SCHEMA: dict[vol.Marker, Any] = {
    vol.Required(ATTR_COLORS): vol.All(
        cv.ensure_list,
        vol.Length(min=1, max=MAX_PATTERN_COLORS),
        [color_value],
    ),
    vol.Optional(ATTR_ANIMATION): _BYTE,
    vol.Optional(ATTR_DIRECTION): _BYTE,
    vol.Optional(ATTR_SPEED): _BYTE,
    vol.Optional(ATTR_BRIGHTNESS): _BYTE,
    vol.Optional(ATTR_BACKGROUND): color_value,
}

SEND_RAW_PATTERN_SCHEMA: dict[vol.Marker, Any] = {
    vol.Required(ATTR_DP101): cv.string,
}


async def _async_update_library(call: ServiceCall) -> ServiceResponse:
    """Download the vendor's packs into every hub's library."""
    return await async_update_library(call.hass)


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register the light entity actions and the library update action."""
    hass.services.async_register(
        DOMAIN,
        SERVICE_UPDATE_LIBRARY,
        _async_update_library,
        schema=vol.Schema({}),
        supports_response=SupportsResponse.OPTIONAL,
    )
    for name, schema, method in (
        (
            SERVICE_PLAY_LIBRARY_PATTERN,
            PLAY_LIBRARY_PATTERN_SCHEMA,
            "async_play_library_pattern",
        ),
        (SERVICE_PLAY_PATTERN, PLAY_PATTERN_SCHEMA, "async_play_pattern"),
        (SERVICE_SEND_RAW_PATTERN, SEND_RAW_PATTERN_SCHEMA, "async_send_raw_pattern"),
    ):
        service.async_register_platform_entity_service(
            hass,
            DOMAIN,
            name,
            entity_domain=LIGHT_DOMAIN,
            schema=schema,
            func=method,
        )
