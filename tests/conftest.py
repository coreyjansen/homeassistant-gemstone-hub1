"""Shared fixtures for the Home Assistant tests.

The pure core tests (test_protocol.py, test_library.py) must run without Home
Assistant installed, so nothing here imports Home Assistant unless the test
harness is available. The Home Assistant test modules skip themselves with
pytest.importorskip when it is not.
"""

from __future__ import annotations

import sys
from collections.abc import Generator, Sequence
from typing import Any
from unittest.mock import patch

import pytest

try:
    import pytest_homeassistant_custom_component  # noqa: F401
except ImportError:  # pragma: no cover - pure-only environment
    HAS_HA = False
else:
    HAS_HA = True


DEVICE_ID = "ebtestdevice0000000000"
LOCAL_KEY = "0123456789abcdef"
HOST = "192.0.2.10"

# Status shape seen on the real hub.
FULL_STATUS: dict[int, Any] = {
    20: True,
    21: "white",
    22: 1000,
    23: 10,
    24: "010203e803e8",
    25: "",
    26: 0,
}


class FakeHub:
    """In-memory stand-in for the hub behind GemstoneHub1Client."""

    def __init__(self) -> None:
        """Start with the real hub's status shape."""
        self.dps: dict[int, Any] = dict(FULL_STATUS)
        self.writes: list[tuple[int, Any]] = []
        # (host, dp, value) for checking which hub a command reached.
        self.host_writes: list[tuple[str, int, Any]] = []
        self.status_calls = 0
        self.status_error: Exception | None = None
        self.write_error: Exception | None = None
        # If set, the next status call raises this (for partial replies).
        self.next_status_error: Exception | None = None

    def client(
        self, hass: Any, host: str, device_id: str, local_key: str
    ) -> FakeClient:
        """Build a client bound to this hub (signature of the real client)."""
        return FakeClient(self, host)


class FakeClient:
    """Fake GemstoneHub1Client. Records writes, never opens a socket."""

    def __init__(self, hub: FakeHub, host: str) -> None:
        """Bind to a FakeHub."""
        self.hub = hub
        self.host = host

    async def async_status(self) -> dict[int, Any]:
        """Return the fake DPs."""
        self.hub.status_calls += 1
        if (err := self.hub.next_status_error) is not None:
            self.hub.next_status_error = None
            raise err
        if self.hub.status_error is not None:
            raise self.hub.status_error
        return dict(self.hub.dps)

    async def async_write(self, dps: Sequence[tuple[int, Any]]) -> None:
        """Record writes and apply them (DP 101 is write-only, as on the hub)."""
        if self.hub.write_error is not None:
            raise self.hub.write_error
        for dp, value in dps:
            self.hub.writes.append((dp, value))
            self.hub.host_writes.append((self.host, dp, value))
            if dp != 101:
                self.hub.dps[dp] = value


@pytest.fixture
def fake_hub() -> Generator[FakeHub]:
    """Patch the client class everywhere it is constructed."""
    hub = FakeHub()
    with (
        patch(
            "custom_components.gemstone_hub1.GemstoneHub1Client",
            side_effect=hub.client,
        ),
        patch(
            "custom_components.gemstone_hub1.config_flow.GemstoneHub1Client",
            side_effect=hub.client,
        ),
    ):
        yield hub


if HAS_HA and sys.platform == "win32":
    # The Home Assistant test plugin calls pytest_socket.disable_socket() before
    # every test. On Windows the asyncio event loop needs a loopback socket
    # pair, so blocking socket creation breaks every test. Keep only the host
    # allow-list (also applied by the plugin): connections to anything but
    # 127.0.0.1 still raise, so no test can reach a real hub.
    import pytest_socket

    def _windows_disable_socket(allow_unix_socket: bool = False) -> None:
        pytest_socket.socket_allow_hosts(["127.0.0.1"], allow_unix_socket=True)

    pytest_socket.disable_socket = _windows_disable_socket


if HAS_HA:
    from homeassistant.const import CONF_HOST
    from homeassistant.core import HomeAssistant
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    @pytest.fixture
    def config_entry() -> MockConfigEntry:
        """A config entry for one hub."""
        return MockConfigEntry(
            domain="gemstone_hub1",
            title="Backyard",
            unique_id=DEVICE_ID,
            data={
                CONF_HOST: HOST,
                "device_id": DEVICE_ID,
                "local_key": LOCAL_KEY,
            },
        )

    @pytest.fixture
    async def init_integration(
        hass: HomeAssistant,
        enable_custom_integrations: None,
        fake_hub: FakeHub,
        config_entry: MockConfigEntry,
    ) -> MockConfigEntry:
        """Set up the integration against the fake hub."""
        config_entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()
        fake_hub.writes.clear()
        fake_hub.host_writes.clear()
        return config_entry
