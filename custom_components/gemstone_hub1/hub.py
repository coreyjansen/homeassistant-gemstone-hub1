"""Local Tuya client for the Gemstone Hub1.

Every operation opens its own connection, sends its batch and closes it again.
Nothing holds the socket open between operations, so the vendor phone app can
still connect to the hub. All tinytuya calls are blocking and run in the
executor, serialised by one asyncio lock.

Never log the tinytuya Device object: its repr includes the local key.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any

import tinytuya

from .const import (
    LOCAL_KEY_LENGTH,
    RETRY_COUNT,
    RETRY_DELAY,
    SOCKET_TIMEOUT,
    TUYA_PORT,
    TUYA_VERSION,
    WRITE_GAP,
)

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)

# tinytuya error codes (tinytuya.core.error_helper), compared as strings
# because tinytuya puts str(code) in the "Err" field.
ERR_JSON = "900"
ERR_CONNECT = "901"
ERR_TIMEOUT = "902"
ERR_PAYLOAD = "904"
ERR_OFFLINE = "905"
ERR_KEY_OR_VER = "914"

# Codes that point at a wrong local key.
#
# Heuristic, checked against the real hub with tinytuya 1.21.2: with protocol
# 3.4 a wrong key fails the session key negotiation (the hub's reply cannot be
# decrypted, or its HMAC does not match) and tinytuya returns ERR_KEY_OR_VER
# (914). tinytuya also returns 914 for a key that is not 16 characters. Only
# 914 is treated as a key problem: once negotiation has succeeded the key is
# proven right, so a later undecodable reply (ERR_PAYLOAD 904, ERR_JSON 900)
# is a transport glitch. 914 is still ambiguous in one case: a hub that
# accepts the TCP connection but never answers the negotiation also produces
# 914. Polling treats both error kinds the same way (entities go
# unavailable), so a misread only changes the error text in the config flow.
KEY_ERROR_CODES = frozenset({ERR_KEY_OR_VER})

# DP 20 (power) is present in every full status reply.
REQUIRED_STATUS_DP = 20


class GemstoneHub1Error(Exception):
    """Base error for hub communication."""


class CannotConnect(GemstoneHub1Error):
    """The hub could not be reached or did not answer."""


class InvalidKey(GemstoneHub1Error):
    """The hub answered but the local key looks wrong."""


class IncompleteStatus(CannotConnect):
    """The hub answered a status query with a partial update.

    Seen on the real hub: a status query on a connection that has just done
    writes can return only the echo of the last write. ``dps`` holds what
    did arrive (int keys).
    """

    def __init__(self, dps: dict[int, Any]) -> None:
        """Keep the partial DPs."""
        super().__init__(f"The hub returned a partial status (DPs {sorted(dps)})")
        self.dps = dps


def error_from_response(response: dict[str, Any]) -> GemstoneHub1Error:
    """Translate a tinytuya error dict into one of our exceptions."""
    code = str(response.get("Err"))
    message = f"{response.get('Error', 'Unknown error')} (code {code})"
    if code in KEY_ERROR_CODES:
        return InvalidKey(message)
    return CannotConnect(message)


def _is_error(response: Any) -> bool:
    return isinstance(response, dict) and "Err" in response


class GemstoneHub1Client:
    """Talk to one Hub1 over the local Tuya protocol."""

    def __init__(
        self,
        hass: HomeAssistant,
        host: str,
        device_id: str,
        local_key: str,
    ) -> None:
        """Store connection details. No connection is opened here."""
        self._hass = hass
        self._host = host
        self._device_id = device_id
        self._local_key = local_key
        self._lock = asyncio.Lock()
        self._last_write = 0.0
        # Instance attributes so tests can shorten them.
        self.write_gap = WRITE_GAP
        self.retry_delay = RETRY_DELAY

    @property
    def host(self) -> str:
        """Return the hub address."""
        return self._host

    def __repr__(self) -> str:
        """Describe the client without the local key."""
        return f"GemstoneHub1Client(host={self._host!r})"

    async def async_status(self) -> dict[int, Any]:
        """Read every reported DP over a fresh connection. Keys are ints.

        Raises IncompleteStatus if the reply lacks DP 20 on both attempts.
        """
        async with self._lock:
            return await self._hass.async_add_executor_job(self._status)

    async def async_write(self, dps: Sequence[tuple[int, Any]]) -> None:
        """Write DPs in order, one at a time, over a single connection."""
        if not dps:
            return
        async with self._lock:
            await self._hass.async_add_executor_job(self._write, list(dps))

    # Blocking helpers below: executor only.

    def _device(self) -> tinytuya.Device:
        if len(self._local_key) != LOCAL_KEY_LENGTH:
            raise InvalidKey(f"The local key must be {LOCAL_KEY_LENGTH} characters")
        device = tinytuya.Device(
            self._device_id,
            address=self._host,
            local_key=self._local_key,
            version=TUYA_VERSION,
            port=TUYA_PORT,
            connection_timeout=SOCKET_TIMEOUT,
            # One connection attempt and no re-sends inside tinytuya. This
            # client does its own single retry with a fresh connection.
            connection_retry_limit=1,
            connection_retry_delay=0,
            send_retry_limit=0,
            # Keep the socket open across the DPs of one batch; it is closed
            # in a finally block when the batch ends.
            persist=True,
        )
        device.set_socketTimeout(SOCKET_TIMEOUT)
        return device

    def _status(self) -> dict[int, Any]:
        error: GemstoneHub1Error = CannotConnect("No attempt made")
        for attempt in range(RETRY_COUNT + 1):
            if attempt:
                time.sleep(self.retry_delay)
            try:
                return self._status_once()
            except GemstoneHub1Error as err:
                error = err
                _LOGGER.debug(
                    "Status from %s failed (attempt %s): %s",
                    self._host,
                    attempt + 1,
                    err,
                )
        raise error

    def _status_once(self) -> dict[int, Any]:
        device = self._device()
        try:
            response = device.status()
        except Exception as err:  # tinytuya can raise almost anything
            raise CannotConnect(f"{type(err).__name__}: {err}") from err
        finally:
            device.close()
        if _is_error(response):
            raise error_from_response(response)
        if not isinstance(response, dict) or not isinstance(response.get("dps"), dict):
            raise CannotConnect("The hub returned no status")
        result: dict[int, Any] = {}
        for key, value in response["dps"].items():
            try:
                result[int(key)] = value
            except (TypeError, ValueError):
                continue
        # A full status always carries DP 20 (power). Anything without it is a
        # stray partial update; the caller retries once on a fresh connection.
        if REQUIRED_STATUS_DP not in result:
            raise IncompleteStatus(result)
        return result

    def _write(self, dps: list[tuple[int, Any]]) -> None:
        """Send every DP, resuming at the failed one on the retry.

        A DP that timed out may still have been applied by the hub; sending
        the same value again is harmless.
        """
        done = 0
        error: GemstoneHub1Error = CannotConnect("No attempt made")
        for attempt in range(RETRY_COUNT + 1):
            if attempt:
                time.sleep(self.retry_delay)
            device: tinytuya.Device | None = None
            try:
                device = self._device()
                while done < len(dps):
                    dp, value = dps[done]
                    self._wait_for_gap()
                    try:
                        response = device.set_value(dp, value)
                    except Exception as err:  # tinytuya can raise almost anything
                        raise CannotConnect(f"{type(err).__name__}: {err}") from err
                    finally:
                        self._last_write = time.monotonic()
                    if _is_error(response):
                        raise error_from_response(response)
                    done += 1
            except GemstoneHub1Error as err:
                error = err
                _LOGGER.debug(
                    "Write to %s failed after %s of %s DPs (attempt %s): %s",
                    self._host,
                    done,
                    len(dps),
                    attempt + 1,
                    err,
                )
            else:
                return
            finally:
                if device is not None:
                    device.close()
        raise error

    def _wait_for_gap(self) -> None:
        wait = self._last_write + self.write_gap - time.monotonic()
        if wait > 0:
            time.sleep(wait)
