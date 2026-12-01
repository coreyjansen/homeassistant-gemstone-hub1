"""Constants for the Gemstone Lights Hub1 integration."""

from __future__ import annotations

from datetime import timedelta
from typing import Final

DOMAIN: Final = "gemstone_hub1"

MANUFACTURER: Final = "Gemstone Lights"
MODEL: Final = "Hub1"
DEFAULT_NAME: Final = "Gemstone Hub1"

# Config entry keys. CONF_HOST and CONF_NAME come from homeassistant.const.
CONF_DEVICE_ID: Final = "device_id"
CONF_LOCAL_KEY: Final = "local_key"

# Tuya local protocol settings for this hub.
TUYA_VERSION: Final = 3.4
TUYA_PORT: Final = 6668
LOCAL_KEY_LENGTH: Final = 16

# Socket timeout for one connection, in seconds.
SOCKET_TIMEOUT: Final = 5.0
# How many times a failed operation is retried with a fresh connection.
RETRY_COUNT: Final = 1
# Pause before a retry, in seconds.
RETRY_DELAY: Final = 0.5
# Minimum gap between two consecutive DP writes, in seconds. The hub drops
# writes that arrive back to back.
WRITE_GAP: Final = 0.3

SCAN_INTERVAL: Final = timedelta(seconds=30)

# Finding the hub when the host is left blank in the config flow.
CONF_SCAN_NETWORK: Final = "scan_network"
# Tuya discovery broadcasts: plain (3.1), encrypted (3.3 and 3.4), 3.5.
DISCOVERY_UDP_PORTS: Final = (6666, 6667, 7000)
# Seconds to listen for a broadcast. The hub sends one every few seconds.
DISCOVERY_LISTEN_TIMEOUT: Final = 6.0
# Seconds to wait for a TCP connect to TUYA_PORT while scanning one address.
SCAN_CONNECT_TIMEOUT: Final = 1.0
# Addresses probed at the same time while scanning.
SCAN_CONCURRENCY: Final = 64
# Largest network that may be scanned (a /22), and the most addresses one
# search may cover across all the networks the user typed.
SCAN_MAX_NETWORK_SIZE: Final = 1024
SCAN_MAX_ADDRESSES: Final = 1024

# Speed used for effects built by Home Assistant until the user moves the
# Effect speed slider.
DEFAULT_SPEED: Final = 128

# Optional user pattern pack: <config>/gemstone_hub1/patterns.json. It is
# merged over the bundled library on every setup (reload the entry to re-read).
USER_LIBRARY_DIR: Final = DOMAIN
USER_LIBRARY_FILE: Final = "patterns.json"
# Packs fetched from the vendor's download site by the "Update pattern
# library" button or action: <config>/gemstone_hub1/downloaded_packs.json.
# Load order: bundled patterns.json, then this file, then the user file.
DOWNLOADED_LIBRARY_FILE: Final = "downloaded_packs.json"
DOWNLOADED_LIBRARY_VERSION: Final = 1

# Seconds to wait before polling after a restart command, while the hub reboots.
RESTART_REFRESH_DELAY: Final = 10

EFFECT_SOLID: Final = "Solid"

# Display names for the hub's animation ids, used as light effect names.
# Names and order come from the vendor app's own table (GM Controller 1.8.10).
# Ids 0 to 20 are exposed as effects. A pattern using a higher id still plays
# and is reported as "Animation <id>".
ANIMATION_NAMES: Final[dict[int, str]] = {
    0: "Motionless",
    1: "Pulse",
    2: "Fade",
    3: "Chase",
    4: "Marquee",
    5: "Flow",
    6: "Around",
    7: "Starry",
    8: "Stack",
    9: "Ghost",
    10: "Pacman",
    11: "Wave",
    12: "Multi Pulse",
    13: "Stretch",
    14: "Gradient",
    15: "Spotlight",
    16: "Flicker",
    17: "Glitch",
    18: "Fireworks",
    19: "Sway",
    20: "IsoFade",
}


def animation_name(animation_id: int) -> str:
    """Return the display name for an animation id."""
    return ANIMATION_NAMES.get(animation_id, f"Animation {animation_id}")


def animation_id(name: str) -> int | None:
    """Return the animation id for a display name, or None if unknown."""
    for key, value in ANIMATION_NAMES.items():
        if value == name:
            return key
    return None


# The pattern's direction byte, from the vendor app's own tables. Most
# animations use the first N of DIRECTION_NAMES; IsoFade uses the byte as a
# spacing instead (ISOFADE_SPACING_NAMES).
DIRECTION_NAMES: Final[tuple[str, ...]] = (
    "Right",
    "Left",
    "Left & Right",
    "In",
    "Out & In",
)
ANIMATION_ISOFADE: Final = 20
# "1 on, 1 off" to "1 on, 5 off", then "2 on, ..." and "3 on, ...": 15 values.
ISOFADE_SPACING_NAMES: Final[tuple[str, ...]] = tuple(
    f"{lit} on, {dark} off" for lit in range(1, 4) for dark in range(1, 6)
)
# How many direction values each animation accepts. 1 means it has no
# direction. Ids not listed here get every standard direction.
ANIMATION_DIRECTION_COUNT: Final[dict[int, int]] = {
    **dict.fromkeys((0, 1, 2, 7, 8, 18), 1),
    **dict.fromkeys((3, 4, 5, 6, 9, 10, 11, 12), 5),
    **dict.fromkeys((13, 14, 15, 16, 17, 19), 2),
    ANIMATION_ISOFADE: 15,
}


def direction_options(animation: int) -> list[str]:
    """Return the valid direction (or IsoFade spacing) names for an animation id."""
    names = ISOFADE_SPACING_NAMES if animation == ANIMATION_ISOFADE else DIRECTION_NAMES
    count = ANIMATION_DIRECTION_COUNT.get(animation, len(DIRECTION_NAMES))
    return list(names[:count])


def direction_valid(animation: int, direction: int) -> bool:
    """Return whether a direction value is one the animation accepts."""
    return 0 <= direction < len(direction_options(animation))


def direction_name(animation: int, direction: int) -> str | None:
    """Return the name of a direction value for an animation.

    None when the value is outside the animation's valid list, or when the
    animation has no direction to choose.
    """
    options = direction_options(animation)
    if len(options) <= 1 or not 0 <= direction < len(options):
        return None
    return options[direction]


SERVICE_PLAY_LIBRARY_PATTERN: Final = "play_library_pattern"
SERVICE_PLAY_PATTERN: Final = "play_pattern"
SERVICE_SEND_RAW_PATTERN: Final = "send_raw_pattern"
SERVICE_UPDATE_LIBRARY: Final = "update_library"

ATTR_PATTERN: Final = "pattern"
ATTR_FOLDER: Final = "folder"
ATTR_COLORS: Final = "colors"
ATTR_ANIMATION: Final = "animation"
ATTR_DIRECTION: Final = "direction"
ATTR_SPEED: Final = "speed"
ATTR_BRIGHTNESS: Final = "brightness"
ATTR_BACKGROUND: Final = "background"
ATTR_DP101: Final = "dp101"

# Extra state attributes on the light.
ATTR_ANIMATION_ID: Final = "animation_id"
ATTR_DIRECTION_NAME: Final = "direction_name"
ATTR_PATTERN_COLORS: Final = "pattern_colors"
