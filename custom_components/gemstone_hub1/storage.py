"""Pattern library files in <config>/gemstone_hub1/ and the shared domain data.

The library is built in three layers, each merged over the previous one with
PatternLibrary.merged:

1. the bundled patterns.json next to this module,
2. downloaded_packs.json, written by the "Update pattern library" button or
   action (see pack_update.py),
3. the user's own patterns.json.

A broken downloaded or user file is logged and ignored.
"""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.util.file import write_utf8_file_atomic
from homeassistant.util.hass_dict import HassKey

from .const import (
    DOMAIN,
    DOWNLOADED_LIBRARY_FILE,
    DOWNLOADED_LIBRARY_VERSION,
    USER_LIBRARY_DIR,
    USER_LIBRARY_FILE,
)
from .library import PatternLibrary

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class DownloadedInfo:
    """Header of downloaded_packs.json, plus the folders that failed last time."""

    fetched_at: str
    packs: int
    patterns: int
    # Only known for a download made since Home Assistant started.
    failed: tuple[str, ...] | None = None


@dataclass(slots=True)
class Hub1DomainData:
    """State shared by every hub of the integration."""

    # Held while a pack download runs, so two never run at once.
    update_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    downloaded: DownloadedInfo | None = None


DATA_DOMAIN: HassKey[Hub1DomainData] = HassKey(DOMAIN)


def domain_data(hass: HomeAssistant) -> Hub1DomainData:
    """Return the shared domain data, creating it on first use."""
    if (data := hass.data.get(DATA_DOMAIN)) is None:
        data = hass.data[DATA_DOMAIN] = Hub1DomainData()
    return data


def library_dir(hass: HomeAssistant) -> Path:
    """Return <config>/gemstone_hub1."""
    return Path(hass.config.path(USER_LIBRARY_DIR))


def load_library(directory: Path) -> tuple[PatternLibrary, DownloadedInfo | None]:
    """Load bundled, then downloaded, then user patterns (blocking).

    Returns the merged library and the downloaded file's header, if that file
    was loaded.
    """
    library = PatternLibrary.load()
    downloaded_file = directory / DOWNLOADED_LIBRARY_FILE
    info: DownloadedInfo | None = None
    if downloaded_file.is_file():
        try:
            downloaded, info = _load_downloaded(downloaded_file)
        except (OSError, ValueError, TypeError, KeyError) as err:
            _LOGGER.warning("Ignoring the pattern file %s: %s", downloaded_file, err)
        else:
            _LOGGER.debug(
                "Loaded %s downloaded patterns from %s",
                len(downloaded),
                downloaded_file,
            )
            library = library.merged(downloaded)

    user_file = directory / USER_LIBRARY_FILE
    if not user_file.is_file():
        return library, info
    try:
        user = PatternLibrary.load(user_file)
    except (OSError, ValueError, TypeError, KeyError) as err:
        _LOGGER.warning("Ignoring the pattern file %s: %s", user_file, err)
        return library, info
    _LOGGER.debug(
        "Loaded %s patterns from %s (%s rows skipped)",
        len(user),
        user_file,
        user.skipped,
    )
    return library.merged(user), info


def _load_downloaded(file: Path) -> tuple[PatternLibrary, DownloadedInfo]:
    """Read downloaded_packs.json. Raises ValueError when it is malformed."""
    data = json.loads(file.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(  # noqa: TRY004
            f"expected a JSON object, got {type(data).__name__}"
        )
    if data.get("version") != DOWNLOADED_LIBRARY_VERSION:
        raise ValueError(f"unsupported version {data.get('version')!r}")
    entries = data.get("entries")
    if not isinstance(entries, list):
        raise ValueError("entries is not a list")  # noqa: TRY004
    library = PatternLibrary.from_entries(entries)
    info = DownloadedInfo(
        fetched_at=str(data.get("fetched_at")),
        packs=_count(data.get("packs")),
        patterns=_count(data.get("patterns")),
    )
    return library, info


def _count(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def save_downloaded(
    directory: Path,
    entries: list[dict[str, str]],
    *,
    fetched_at: str,
    packs: int,
) -> Path:
    """Write downloaded_packs.json atomically (blocking). Returns its path."""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / DOWNLOADED_LIBRARY_FILE
    document = {
        "version": DOWNLOADED_LIBRARY_VERSION,
        "fetched_at": fetched_at,
        "packs": packs,
        "patterns": len(entries),
        "entries": entries,
    }
    write_utf8_file_atomic(str(path), json.dumps(document, indent=1))
    return path
