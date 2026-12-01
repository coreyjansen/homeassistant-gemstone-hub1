"""Tests for the local Tuya client (hub.py) against a fake tinytuya.Device."""

from __future__ import annotations

from typing import Any, ClassVar
from unittest.mock import patch

import pytest

pytest.importorskip("pytest_homeassistant_custom_component")

from homeassistant.core import HomeAssistant

from custom_components.gemstone_hub1.hub import (
    CannotConnect,
    GemstoneHub1Client,
    IncompleteStatus,
    InvalidKey,
)

from .conftest import DEVICE_ID, HOST, LOCAL_KEY

FULL = {
    "20": True,
    "21": "white",
    "22": 1000,
    "23": 10,
    "24": "010203e803e8",
    "25": "",
    "26": 0,
}
KEY_ERROR = {"Error": "Check device key or version", "Err": "914", "Payload": None}
UNREACHABLE = {
    "Error": "Network Error: Device Unreachable",
    "Err": "905",
    "Payload": None,
}


class FakeDevice:
    """Scriptable tinytuya.Device. Each instance is one connection."""

    instances: ClassVar[list[FakeDevice]] = []
    status_replies: ClassVar[list[Any]] = []
    write_replies: ClassVar[list[Any]] = []

    def __init__(self, dev_id: str, **kwargs: Any) -> None:
        """Record construction arguments."""
        self.dev_id = dev_id
        self.kwargs = kwargs
        self.sent: list[tuple[int, Any]] = []
        self.closed = False
        self.timeout: float | None = None
        FakeDevice.instances.append(self)

    def set_socketTimeout(self, value: float) -> None:
        """Record the socket timeout."""
        self.timeout = value

    def status(self) -> Any:
        """Pop the next scripted status reply."""
        reply = FakeDevice.status_replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    def set_value(self, dp: int, value: Any) -> Any:
        """Record a write and pop its scripted reply (default: an echo)."""
        self.sent.append((dp, value))
        reply = FakeDevice.write_replies.pop(0) if FakeDevice.write_replies else None
        if isinstance(reply, Exception):
            raise reply
        if reply is None:
            return {"dps": {str(dp): value}}
        return reply

    def close(self) -> None:
        """Mark the connection closed."""
        self.closed = True


@pytest.fixture(autouse=True)
def fake_device() -> Any:
    """Patch tinytuya.Device so no socket is ever opened."""
    FakeDevice.instances = []
    FakeDevice.status_replies = []
    FakeDevice.write_replies = []
    with patch("custom_components.gemstone_hub1.hub.tinytuya.Device", FakeDevice):
        yield FakeDevice


def _client(hass: HomeAssistant, key: str = LOCAL_KEY) -> GemstoneHub1Client:
    client = GemstoneHub1Client(hass, HOST, DEVICE_ID, key)
    client.write_gap = 0
    client.retry_delay = 0
    return client


async def test_status_ok(hass: HomeAssistant) -> None:
    """A full status is returned with int keys on one fresh, closed connection."""
    FakeDevice.status_replies = [{"dps": FULL}]
    status = await _client(hass).async_status()
    assert status == {
        20: True,
        21: "white",
        22: 1000,
        23: 10,
        24: "010203e803e8",
        25: "",
        26: 0,
    }
    (device,) = FakeDevice.instances
    assert device.closed
    assert device.dev_id == DEVICE_ID
    assert device.kwargs["address"] == HOST
    assert device.kwargs["version"] == 3.4
    assert device.kwargs["persist"] is True
    assert device.timeout == 5.0


async def test_status_partial_then_full(hass: HomeAssistant) -> None:
    """A reply without DP 20 is retried on a new connection."""
    FakeDevice.status_replies = [{"dps": {"101": "AwAA"}}, {"dps": FULL}]
    status = await _client(hass).async_status()
    assert status[20] is True
    assert len(FakeDevice.instances) == 2
    assert all(device.closed for device in FakeDevice.instances)


async def test_status_partial_twice(hass: HomeAssistant) -> None:
    """Two partial replies raise IncompleteStatus carrying what arrived."""
    FakeDevice.status_replies = [{"dps": {"101": "x"}}, {"dps": {"22": 500}}]
    with pytest.raises(IncompleteStatus) as err:
        await _client(hass).async_status()
    assert err.value.dps == {22: 500}
    assert isinstance(err.value, CannotConnect)


@pytest.mark.parametrize(
    ("replies", "error"),
    [
        ([KEY_ERROR, KEY_ERROR], InvalidKey),
        ([UNREACHABLE, UNREACHABLE], CannotConnect),
        (
            [{"Error": "Network Error: Unable to Connect", "Err": "901"}] * 2,
            CannotConnect,
        ),
        ([{"Error": "Timeout Waiting for Device", "Err": "902"}] * 2, CannotConnect),
        (
            [{"Error": "Unexpected Payload from Device", "Err": "904"}] * 2,
            CannotConnect,
        ),
        ([OSError("boom"), OSError("boom")], CannotConnect),
        ([None, None], CannotConnect),
    ],
)
async def test_status_errors(
    hass: HomeAssistant, replies: list[Any], error: type[Exception]
) -> None:
    """tinytuya error dicts and exceptions become our errors after one retry."""
    FakeDevice.status_replies = list(replies)
    with pytest.raises(error):
        await _client(hass).async_status()
    assert len(FakeDevice.instances) == 2
    assert all(device.closed for device in FakeDevice.instances)


async def test_status_recovers_on_retry(hass: HomeAssistant) -> None:
    """One failure followed by success is not an error."""
    FakeDevice.status_replies = [UNREACHABLE, {"dps": FULL}]
    assert (await _client(hass).async_status())[21] == "white"


async def test_short_key_is_invalid_without_connecting(hass: HomeAssistant) -> None:
    """A key that is not 16 characters fails before any device is built."""
    with pytest.raises(InvalidKey):
        await _client(hass, key="short").async_status()
    assert FakeDevice.instances == []


async def test_key_never_in_errors(hass: HomeAssistant) -> None:
    """Error text and the client repr do not contain the key."""
    FakeDevice.status_replies = [KEY_ERROR, KEY_ERROR]
    client = _client(hass)
    with pytest.raises(InvalidKey) as err:
        await client.async_status()
    assert LOCAL_KEY not in str(err.value)
    assert LOCAL_KEY not in repr(client)


async def test_write_ordered_single_connection(hass: HomeAssistant) -> None:
    """DPs go out one at a time, in order, over one connection that is closed."""
    await _client(hass).async_write([(20, True), (101, "AwAA")])
    (device,) = FakeDevice.instances
    assert device.sent == [(20, True), (101, "AwAA")]
    assert device.closed


async def test_write_resumes_after_failure(hass: HomeAssistant) -> None:
    """A retry opens a new connection and resumes at the DP that failed."""
    FakeDevice.write_replies = [None, UNREACHABLE, None, None]
    await _client(hass).async_write([(20, True), (21, "colour"), (24, "000003e803e8")])
    first, second = FakeDevice.instances
    assert first.sent == [(20, True), (21, "colour")]
    assert second.sent == [(21, "colour"), (24, "000003e803e8")]
    assert first.closed and second.closed


async def test_write_fails_after_retry(hass: HomeAssistant) -> None:
    """Two failures raise; a key error maps to InvalidKey."""
    FakeDevice.write_replies = [KEY_ERROR, KEY_ERROR]
    with pytest.raises(InvalidKey):
        await _client(hass).async_write([(20, False)])
    assert len(FakeDevice.instances) == 2


async def test_write_ack_without_payload_is_success(hass: HomeAssistant) -> None:
    """tinytuya returns None for a bare ACK; that counts as written."""

    class _Ack(FakeDevice):
        def set_value(self, dp: int, value: Any) -> Any:
            self.sent.append((dp, value))

    with patch("custom_components.gemstone_hub1.hub.tinytuya.Device", _Ack):
        await _client(hass).async_write([(20, True)])


async def test_write_gap(hass: HomeAssistant) -> None:
    """Consecutive writes wait for the minimum gap."""
    client = GemstoneHub1Client(hass, HOST, DEVICE_ID, LOCAL_KEY)
    sleeps: list[float] = []
    with patch(
        "custom_components.gemstone_hub1.hub.time.sleep", side_effect=sleeps.append
    ):
        await client.async_write([(20, True), (101, "AwAA")])
    # The first write may or may not wait (no previous write); the second must.
    assert sleeps
    assert 0 < sleeps[-1] <= 0.3
