"""API credentials of the Gemstone "GM Controller" app (Tuya OEM, ThingClips SDK).

These are the app's own values, the same for every user of the app, extracted
once from the APK and the running app (see docs/findings.md). The Home
Assistant integration signs its cloud requests with them, exactly as the app
does. An app update that changes the signing certificate or the BMP key would
need a re-extract.
"""

from __future__ import annotations

from typing import Final

PACKAGE: Final = "com.gemstonehub.gemstonehub"
APP_KEY: Final = "fd53ar8nx5kcnqrnce9w"
APP_SECRET: Final = "gqkp7xurpghwxwwn9g4avhkan3esqwm3"
BMP_KEY: Final = "afqwpwt3kehepuykdppkdkneqrw55uaq"
CERT_SHA256: Final = "C7:70:6A:EB:09:0B:EE:0A:46:86:11:B3:BA:49:67:17:3E:88:BA:FE:88:F3:47:B9:19:23:4D:07:E5:CD:16:A7"
CH_KEY: Final = "09268d88"
DEFAULT_API_HOST: Final = "a1-us.iotbing.com"
APP_VERSION: Final = "1.8.10"
