"""Download the vendor's public pattern packs into the library.

The Gemstone Lights site publishes a JSON index of pattern packs (packs.py
parses it) and each pack as a small text file. This module fetches them over
HTTPS, saves the combined patterns as <config>/gemstone_hub1/downloaded_packs.json
and swaps the rebuilt library into every loaded hub without a reload.

Privacy: only gemstonelights.com is contacted (every URL, redirect hops
included, must pass packs.is_allowed_url before it is requested). Requests carry
a generic User-Agent and nothing about the user, the hubs or this install.
"""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass
from typing import Any, Final

import aiohttp
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.util import dt as dt_util
from yarl import URL

from .const import DOMAIN
from .packs import (
    INDEX_URL,
    MAX_PACK_BYTES,
    PackInfo,
    is_allowed_url,
    parse_index,
    parse_pack,
)
from .storage import (
    DownloadedInfo,
    domain_data,
    library_dir,
    load_library,
    save_downloaded,
)

_LOGGER = logging.getLogger(__name__)

# Generic User-Agent, so the request does not reveal the Home Assistant version.
USER_AGENT: Final = "Mozilla/5.0"
REQUEST_HEADERS: Final = {aiohttp.hdrs.USER_AGENT: USER_AGENT}
# Total time for one request (connect, redirects of that hop, body), in seconds.
REQUEST_TIMEOUT: Final = 20
# Packs downloaded at the same time.
MAX_CONCURRENT: Final = 4
# Redirect hops followed per URL (pack links go through a /track/ redirect).
MAX_REDIRECTS: Final = 5
# The index of about 85 packs is a few tens of KB; reuse the pack size cap.
MAX_INDEX_BYTES: Final = MAX_PACK_BYTES
_CHUNK: Final = 64 * 1024
_REDIRECTS: Final = frozenset({301, 302, 303, 307, 308})


class PackFetchError(Exception):
    """One download failed (network, HTTP status, size, or URL not allowed)."""


@dataclass(frozen=True, slots=True)
class PackDownloadResult:
    """What a download fetched and saved."""

    fetched_at: str
    packs: int
    patterns: int
    # Folder names of packs that failed to download or parse.
    failed: tuple[str, ...]


async def _async_fetch(session: aiohttp.ClientSession, url: str, limit: int) -> bytes:
    """GET url and return the body, following redirects by hand.

    Every hop is checked with is_allowed_url before it is requested, so a
    redirect to another site is never followed. The body may not exceed limit.
    """
    for _ in range(MAX_REDIRECTS + 1):
        if not is_allowed_url(url):
            raise PackFetchError("URL is not on gemstonelights.com over https")
        try:
            async with session.get(
                url,
                headers=REQUEST_HEADERS,
                allow_redirects=False,
                timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT),
            ) as response:
                if not is_allowed_url(str(response.url)):
                    raise PackFetchError("response URL is not on gemstonelights.com")
                if response.status in _REDIRECTS:
                    location = response.headers.get(aiohttp.hdrs.LOCATION)
                    if not location:
                        raise PackFetchError(f"HTTP {response.status} without Location")
                    url = str(response.url.join(URL(location)))
                    continue
                if response.status != 200:
                    raise PackFetchError(f"HTTP status {response.status}")
                return await _read_limited(response, limit)
        except TimeoutError:
            raise PackFetchError("timed out") from None
        except aiohttp.ClientError as err:
            raise PackFetchError(type(err).__name__) from None
    raise PackFetchError("too many redirects")


async def _read_limited(response: aiohttp.ClientResponse, limit: int) -> bytes:
    """Read the body, stopping as soon as it grows past limit bytes."""
    body = bytearray()
    async for chunk in response.content.iter_chunked(_CHUNK):
        body.extend(chunk)
        if len(body) > limit:
            raise PackFetchError(f"larger than {limit} bytes")
    return bytes(body)


async def _async_fetch_index(session: aiohttp.ClientSession) -> list[PackInfo]:
    """Fetch and parse the index. Raises HomeAssistantError on any failure."""
    try:
        raw = await _async_fetch(session, INDEX_URL, MAX_INDEX_BYTES)
    except PackFetchError as err:
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="pack_index_unreachable",
            translation_placeholders={"error": str(err)},
        ) from err
    try:
        packs = parse_index(json.loads(raw))
    except ValueError as err:
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="pack_index_invalid",
            translation_placeholders={"error": str(err)},
        ) from err
    if not packs:
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="pack_index_invalid",
            translation_placeholders={"error": "it lists no supported packs"},
        )
    return packs


async def async_download_packs(hass: HomeAssistant) -> PackDownloadResult:
    """Download every pack and save them as downloaded_packs.json.

    One failing pack is logged and reported in ``failed``. Raises
    HomeAssistantError, leaving the saved file alone, when the index cannot be
    fetched or parsed, or when no pack could be used.
    """
    session = async_get_clientsession(hass)
    packs = await _async_fetch_index(session)
    semaphore = asyncio.Semaphore(MAX_CONCURRENT)

    async def fetch_pack(info: PackInfo) -> list[dict[str, str]] | None:
        async with semaphore:
            try:
                raw = await _async_fetch(session, info.url, MAX_PACK_BYTES)
                return parse_pack(raw, info.folder)
            except (PackFetchError, ValueError) as err:
                _LOGGER.warning("Skipping the pattern pack %s: %s", info.filename, err)
                return None

    results = await asyncio.gather(*(fetch_pack(info) for info in packs))
    entries: list[dict[str, str]] = []
    failed: list[str] = []
    for info, rows in zip(packs, results, strict=True):
        if rows is None:
            failed.append(info.folder)
        else:
            entries.extend(rows)
    parsed = len(packs) - len(failed)
    if not parsed:
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="no_packs_downloaded",
            translation_placeholders={"count": str(len(packs))},
        )

    fetched_at = dt_util.utcnow().isoformat(timespec="seconds")
    try:
        await hass.async_add_executor_job(
            lambda: save_downloaded(
                library_dir(hass), entries, fetched_at=fetched_at, packs=parsed
            )
        )
    except (OSError, HomeAssistantError) as err:
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="pack_save_failed",
            translation_placeholders={"error": str(err)},
        ) from err
    _LOGGER.info(
        "Downloaded %s pattern packs (%s patterns); %s failed",
        parsed,
        len(entries),
        len(failed),
    )
    return PackDownloadResult(
        fetched_at=fetched_at,
        packs=parsed,
        patterns=len(entries),
        failed=tuple(failed),
    )


async def async_update_library(hass: HomeAssistant) -> dict[str, Any]:
    """Download the packs, rebuild the library and swap it into every hub.

    Returns {"packs", "patterns", "failed", "library_patterns"}. Raises
    HomeAssistantError when an update is already running or the download
    failed (nothing is changed then).
    """
    data = domain_data(hass)
    if data.update_lock.locked():
        raise HomeAssistantError(
            translation_domain=DOMAIN, translation_key="update_in_progress"
        )
    async with data.update_lock:
        result = await async_download_packs(hass)
        library, _ = await hass.async_add_executor_job(load_library, library_dir(hass))
        data.downloaded = DownloadedInfo(
            fetched_at=result.fetched_at,
            packs=result.packs,
            patterns=result.patterns,
            failed=result.failed,
        )
        for entry in hass.config_entries.async_loaded_entries(DOMAIN):
            entry.runtime_data.set_library(library)
    return {
        "packs": result.packs,
        "patterns": result.patterns,
        "failed": list(result.failed),
        "library_patterns": len(library),
    }
