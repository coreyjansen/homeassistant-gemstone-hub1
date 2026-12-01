"""Tests for finding the hub on the network.

No test opens a real network socket: TCP connects, UDP binds and the hub
client are all replaced. Broadcast datagrams are built with tinytuya's own
encoders, so the decoding under test is the real one.
"""

from __future__ import annotations

import asyncio
import json
import struct
from collections.abc import Callable, Generator
from ipaddress import IPv4Network
from typing import Any, ClassVar
from unittest.mock import AsyncMock, patch

import pytest

pytest.importorskip("pytest_homeassistant_custom_component")

import tinytuya
from homeassistant.core import HomeAssistant

from custom_components.gemstone_hub1 import discovery
from custom_components.gemstone_hub1.discovery import (
    async_default_networks,
    async_find_hub,
    async_listen_for_hub,
    async_scan_for_hub,
    decode_broadcast,
    parse_networks,
)
from custom_components.gemstone_hub1.hub import (
    CannotConnect,
    IncompleteStatus,
    InvalidKey,
)

from .conftest import DEVICE_ID, FULL_STATUS, LOCAL_KEY

OTHER_ID = "ebotherdevice000000000"


def _net(text: str) -> IPv4Network:
    return IPv4Network(text)


async def _until(condition: Callable[[], bool]) -> None:
    """Let the event loop run until the condition holds."""
    for _ in range(100):
        if condition():
            return
        await asyncio.sleep(0)
    raise AssertionError("condition never became true")


# Typed networks.


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("10.77.1.0/24", ["10.77.1.0/24"]),
        ("  192.168.1.0/24  ", ["192.168.1.0/24"]),
        ("10.77.1.7", ["10.77.1.0/24"]),
        ("10.77.1.77/24", ["10.77.1.0/24"]),
        ("172.16.4.0/22", ["172.16.4.0/22"]),
        ("10.77.1.9/32", ["10.77.1.9/32"]),
        (
            "192.168.1.0/24, 10.0.0.0/25 172.16.0.0/24",
            ["192.168.1.0/24", "10.0.0.0/25", "172.16.0.0/24"],
        ),
        ("10.77.1.0/24,10.77.1.5, 10.77.1.0/24", ["10.77.1.0/24"]),
        ("", []),
        (" , ", []),
    ],
)
def test_parse_networks(text: str, expected: list[str]) -> None:
    """CIDR, bare addresses (as /24), lists and duplicates."""
    assert parse_networks(text) == [_net(item) for item in expected]


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("fd00::/64", "IPv6"),
        ("fd00::1", "IPv6"),
        ("10.77.1.0/24, fe80::1", "IPv6"),
        ("8.8.8.0/24", "not a private network"),
        ("8.8.8.8", "not a private network"),
        ("100.64.0.0/24", "not a private network"),
        ("10.0.0.0/21", "too large"),
        ("10.0.0.0/8", "too large"),
        ("garbage", "not an IP address"),
        ("10.77.1", "not an IP address"),
        ("10.77.1.0/33", "not an IP address"),
        ("10.77.1.0/24; 10.77.2.0/24", "not an IP address"),
        ("10.0.0.0/22, 10.0.4.0/24", "1024"),
    ],
)
def test_parse_networks_invalid(text: str, message: str) -> None:
    """Anything but a small private IPv4 network is refused with a clear message."""
    with pytest.raises(ValueError, match=message) as err:
        parse_networks(text)
    assert chr(0x2014) not in str(err.value)


# Broadcast decoding.


def _announcement(device_id: str = DEVICE_ID, **extra: Any) -> bytes:
    payload = {
        "ip": "192.0.2.10",
        "gwId": device_id,
        "active": 2,
        "encrypt": True,
        "productKey": "l4rlmt9ko5v1xq8o",
        "version": "3.4",
        **extra,
    }
    return json.dumps(payload).encode()


def _packet_55aa(body: bytes, *, encrypted: bool = True) -> bytes:
    """A 3.1 (plain) or 3.3/3.4 (encrypted) broadcast, as the device sends it."""
    if encrypted:
        body = tinytuya.encrypt(body, tinytuya.udpkey)
    return tinytuya.pack_message(
        tinytuya.TuyaMessage(
            0,
            tinytuya.UDP_NEW,
            None,
            struct.pack(">I", 0) + body,  # return code, then the payload
            0,
            True,
            tinytuya.PREFIX_55AA_VALUE,
            None,
        )
    )


def _packet_6699(body: bytes) -> bytes:
    """A protocol 3.5 broadcast (AES-GCM with the UDP key)."""
    return tinytuya.pack_message(
        tinytuya.TuyaMessage(
            0, tinytuya.UDP_NEW, 0, body, 0, True, tinytuya.PREFIX_6699_VALUE, None
        ),
        hmac_key=tinytuya.udpkey,
    )


@pytest.mark.parametrize(
    "packet",
    [
        _packet_55aa(_announcement()),
        _packet_55aa(_announcement(), encrypted=False),
        _packet_6699(_announcement()),
    ],
    ids=["v34_encrypted", "v31_plain", "v35_gcm"],
)
def test_decode_broadcast(packet: bytes) -> None:
    """Every broadcast format decodes to the device's announcement."""
    payload = decode_broadcast(packet)
    assert payload is not None
    assert payload["gwId"] == DEVICE_ID
    assert payload["ip"] == "192.0.2.10"


@pytest.mark.parametrize(
    "packet",
    [
        b"",
        b"hello",
        b"\x00" * 16,
        b"\x00\x00\x55\xaa" + b"\x00" * 30,
        _packet_55aa(b"not json", encrypted=False),
        _packet_55aa(b"[1, 2]"),
        _packet_55aa(_announcement())[:-12],
    ],
)
def test_decode_broadcast_garbage(packet: bytes) -> None:
    """Garbage, truncated packets and non-object JSON decode to None."""
    assert decode_broadcast(packet) is None


# Broadcast listener.


class FakeTransport:
    """Stand-in for a datagram transport."""

    def __init__(self) -> None:
        """Start open."""
        self.closed = False

    def close(self) -> None:
        """Record the close."""
        self.closed = True


class FakeListeners:
    """Replaces _async_open_listener: no socket is ever bound."""

    def __init__(self, failing: set[int] | None = None) -> None:
        """Ports in failing raise OSError as a port already in use would."""
        self.failing = failing or set()
        self.protocols: dict[int, asyncio.DatagramProtocol] = {}
        self.transports: dict[int, FakeTransport] = {}

    async def open(
        self, hass: HomeAssistant, port: int, protocol: asyncio.DatagramProtocol
    ) -> FakeTransport:
        """Open a fake listener."""
        if port in self.failing:
            raise OSError(98, "Address already in use")
        self.protocols[port] = protocol
        self.transports[port] = transport = FakeTransport()
        return transport

    def send(self, port: int, data: bytes, source: str = "192.0.2.10") -> None:
        """Deliver one datagram to the listener on a port."""
        self.protocols[port].datagram_received(data, (source, 6667))


@pytest.fixture
def listeners() -> Generator[FakeListeners]:
    """Patch the UDP listener with fakes; port 6666 is taken by someone else."""
    fake = FakeListeners(failing={6666})
    with patch.object(discovery, "_async_open_listener", side_effect=fake.open):
        yield fake


async def test_listen_finds_hub(hass: HomeAssistant, listeners: FakeListeners) -> None:
    """Garbage and other devices are ignored; the hub's announced address wins."""
    task = asyncio.create_task(async_listen_for_hub(hass, DEVICE_ID, timeout=5))
    await _until(lambda: len(listeners.protocols) == 2)
    assert set(listeners.protocols) == {6667, 7000}

    listeners.send(6667, b"garbage")
    listeners.send(6667, _packet_55aa(_announcement(OTHER_ID, ip="192.0.2.77")))
    listeners.send(7000, _packet_6699(b'{"from": "app"}'))
    await asyncio.sleep(0)
    assert not task.done()

    listeners.send(6667, _packet_55aa(_announcement(ip="192.0.2.40")), "192.0.2.41")
    listeners.send(7000, _packet_6699(_announcement(ip="192.0.2.99")))
    assert await task == "192.0.2.40"
    assert all(transport.closed for transport in listeners.transports.values())


async def test_listen_falls_back_to_source(
    hass: HomeAssistant, listeners: FakeListeners
) -> None:
    """Without a usable announced address the datagram's source is used."""
    task = asyncio.create_task(async_listen_for_hub(hass, DEVICE_ID, timeout=5))
    await _until(lambda: 7000 in listeners.protocols)
    listeners.send(7000, _packet_6699(_announcement(ip="not-an-ip")), "192.0.2.55")
    assert await task == "192.0.2.55"


async def test_listen_timeout(hass: HomeAssistant, listeners: FakeListeners) -> None:
    """Nothing heard: None after the timeout, listeners closed."""
    assert await async_listen_for_hub(hass, DEVICE_ID, timeout=0.01) is None
    assert listeners.transports
    assert all(transport.closed for transport in listeners.transports.values())


async def test_listen_no_port(hass: HomeAssistant) -> None:
    """If no port can be bound, return None at once instead of waiting."""
    fake = FakeListeners(failing={6666, 6667, 7000})
    with patch.object(discovery, "_async_open_listener", side_effect=fake.open):
        assert (
            await asyncio.wait_for(
                async_listen_for_hub(hass, DEVICE_ID, timeout=60), timeout=1
            )
            is None
        )


async def test_listen_cancelled_closes(
    hass: HomeAssistant, listeners: FakeListeners
) -> None:
    """Cancelling the listen (the flow was closed) still closes the listeners."""
    task = asyncio.create_task(async_listen_for_hub(hass, DEVICE_ID, timeout=60))
    await _until(lambda: len(listeners.transports) == 2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert all(transport.closed for transport in listeners.transports.values())


class FakeSocket:
    """Records what is done to a UDP socket. Never touches the network."""

    instances: ClassVar[list[FakeSocket]] = []
    bind_error: ClassVar[OSError | None] = None

    def __init__(self, family: int, kind: int) -> None:
        """Record the socket type."""
        self.family = family
        self.kind = kind
        self.options: list[tuple[int, int, int]] = []
        self.bound: tuple[str, int] | None = None
        self.blocking = True
        self.closed = False
        FakeSocket.instances.append(self)

    def setsockopt(self, level: int, option: int, value: int) -> None:
        """Record an option."""
        self.options.append((level, option, value))

    def setblocking(self, flag: bool) -> None:
        """Record the blocking mode."""
        self.blocking = flag

    def bind(self, address: tuple[str, int]) -> None:
        """Record the bind, or fail."""
        if FakeSocket.bind_error is not None:
            raise FakeSocket.bind_error
        self.bound = address

    def close(self) -> None:
        """Record the close."""
        self.closed = True


@pytest.fixture
def fake_socket() -> Generator[type[FakeSocket]]:
    """Replace socket.socket for the discovery module's binds."""
    FakeSocket.instances = []
    FakeSocket.bind_error = None
    with patch.object(discovery.socket, "socket", FakeSocket):
        yield FakeSocket


def test_bind_udp_socket(fake_socket: type[FakeSocket]) -> None:
    """The listener socket is reusable, non-blocking and bound on every interface."""
    sock = discovery._bind_udp_socket(6667)
    assert isinstance(sock, FakeSocket)
    assert sock.bound == ("0.0.0.0", 6667)
    assert not sock.blocking
    assert (
        discovery.socket.SOL_SOCKET,
        discovery.socket.SO_REUSEADDR,
        1,
    ) in sock.options
    if hasattr(discovery.socket, "SO_REUSEPORT"):
        assert (
            discovery.socket.SOL_SOCKET,
            discovery.socket.SO_REUSEPORT,
            1,
        ) in sock.options


def test_bind_udp_socket_in_use(fake_socket: type[FakeSocket]) -> None:
    """A failed bind closes the socket and raises OSError."""
    fake_socket.bind_error = OSError(98, "Address already in use")
    with pytest.raises(OSError, match="in use"):
        discovery._bind_udp_socket(6666)
    assert fake_socket.instances[0].closed


async def test_open_listener_failure_closes(
    hass: HomeAssistant, fake_socket: type[FakeSocket]
) -> None:
    """If the endpoint cannot be created the bound socket is closed."""
    with (
        patch.object(
            hass.loop,
            "create_datagram_endpoint",
            AsyncMock(side_effect=OSError("no")),
        ),
        pytest.raises(OSError),
    ):
        await discovery._async_open_listener(hass, 6667, asyncio.DatagramProtocol())
    assert fake_socket.instances[0].closed


async def test_listen_real_binds_fail(
    hass: HomeAssistant, fake_socket: type[FakeSocket]
) -> None:
    """Through the real open path: every bind failing gives None, sockets closed."""
    fake_socket.bind_error = OSError(98, "Address already in use")
    assert await async_listen_for_hub(hass, DEVICE_ID, timeout=60) is None
    assert len(fake_socket.instances) == 3
    assert all(sock.closed for sock in fake_socket.instances)


# Network scan.


class FakeWriter:
    """Stand-in for the StreamWriter of a probe connection."""

    def __init__(self, net: FakeNetwork) -> None:
        """Bind to the fake network."""
        self.net = net

    def close(self) -> None:
        """Count the close."""
        self.net.closed += 1

    async def wait_closed(self) -> None:
        """Nothing to wait for."""


class FakeNetwork:
    """Replaces asyncio.open_connection and the hub client. No sockets."""

    def __init__(self) -> None:
        """Every address refuses the connection until told otherwise."""
        self.open: set[str] = set()
        self.silent: set[str] = set()
        self.hub: str | None = None
        self.wrong_key: set[str] = set()
        self.partial: set[str] = set()
        self.refuse_delay = 0.0
        self.probed: list[str] = []
        self.verified: list[str] = []
        self.in_flight = 0
        self.max_in_flight = 0
        self.cancelled = 0
        self.closed = 0
        self.connected = 0

    async def open_connection(self, host: str, port: int) -> tuple[Any, FakeWriter]:
        """Connect to TCP 6668 on a fake address."""
        assert port == 6668
        self.probed.append(host)
        self.in_flight += 1
        self.max_in_flight = max(self.max_in_flight, self.in_flight)
        try:
            if host in self.silent:
                await asyncio.sleep(30)
            await asyncio.sleep(self.refuse_delay)
            if host not in self.open:
                raise ConnectionRefusedError(111, "Connection refused")
            self.connected += 1
            return object(), FakeWriter(self)
        except asyncio.CancelledError:
            self.cancelled += 1
            raise
        finally:
            self.in_flight -= 1

    def client(self, hass: Any, host: str, device_id: str, local_key: str) -> Any:
        """Build a fake hub client for one address."""
        assert device_id == DEVICE_ID
        assert local_key == LOCAL_KEY
        return FakeScanClient(self, host)


class FakeScanClient:
    """Answers like the device at one address would."""

    def __init__(self, net: FakeNetwork, host: str) -> None:
        """Bind to an address."""
        self.net = net
        self.host = host

    async def async_status(self) -> dict[int, Any]:
        """The hub answers; other Tuya devices reject the key."""
        self.net.verified.append(self.host)
        await asyncio.sleep(0)
        if self.host == self.net.hub:
            return dict(FULL_STATUS)
        if self.host in self.net.partial:
            raise IncompleteStatus({21: "white"})
        if self.host in self.net.wrong_key:
            raise InvalidKey("Check device key or version (code 914)")
        raise CannotConnect("Network Error: Device Unreachable (code 905)")


@pytest.fixture
def fake_net() -> Generator[FakeNetwork]:
    """Patch TCP connects and the hub client used by the scan."""
    net = FakeNetwork()
    with (
        patch.object(discovery.asyncio, "open_connection", net.open_connection),
        patch.object(discovery, "GemstoneHub1Client", side_effect=net.client),
        patch.object(discovery, "SCAN_CONNECT_TIMEOUT", 0.05),
    ):
        yield net


async def test_scan_finds_hub(hass: HomeAssistant, fake_net: FakeNetwork) -> None:
    """Other Tuya devices (wrong key, no answer) are skipped; the hub is found."""
    fake_net.open = {"192.0.2.5", "192.0.2.7", "192.0.2.9", "192.0.2.30"}
    fake_net.wrong_key = {"192.0.2.5"}
    fake_net.silent = {"192.0.2.3"}
    fake_net.hub = "192.0.2.30"
    result = await async_scan_for_hub(
        hass, [_net("192.0.2.0/24")], DEVICE_ID, LOCAL_KEY
    )
    assert result == "192.0.2.30"
    assert {"192.0.2.5", "192.0.2.7", "192.0.2.9"} <= set(fake_net.verified)
    assert fake_net.closed == fake_net.connected
    assert fake_net.in_flight == 0


async def test_scan_partial_status_is_hub(
    hass: HomeAssistant, fake_net: FakeNetwork
) -> None:
    """A partial status still proves the key, so it counts as the hub."""
    fake_net.open = fake_net.partial = {"192.0.2.12"}
    result = await async_scan_for_hub(
        hass, [_net("192.0.2.0/28")], DEVICE_ID, LOCAL_KEY
    )
    assert result == "192.0.2.12"


async def test_scan_concurrency_cap(hass: HomeAssistant, fake_net: FakeNetwork) -> None:
    """No more than 64 connects at once; every address of a /22 is tried once."""
    fake_net.refuse_delay = 0.001
    result = await async_scan_for_hub(hass, [_net("10.0.0.0/22")], DEVICE_ID, LOCAL_KEY)
    assert result is None
    assert fake_net.max_in_flight == 64
    assert len(fake_net.probed) == 1022
    assert len(set(fake_net.probed)) == 1022
    assert fake_net.verified == []


async def test_scan_stops_early(hass: HomeAssistant, fake_net: FakeNetwork) -> None:
    """Once the hub is found the rest of the scan is cancelled."""
    fake_net.open = {"192.0.2.1"}
    fake_net.hub = "192.0.2.1"
    fake_net.silent = {f"192.0.2.{n}" for n in range(2, 255)}
    with patch.object(discovery, "SCAN_CONNECT_TIMEOUT", 5):
        result = await async_scan_for_hub(
            hass, [_net("192.0.2.0/24")], DEVICE_ID, LOCAL_KEY
        )
    assert result == "192.0.2.1"
    assert len(fake_net.probed) == 64
    assert fake_net.cancelled == 63
    assert fake_net.in_flight == 0


async def test_scan_nothing_matches(hass: HomeAssistant, fake_net: FakeNetwork) -> None:
    """Open ports that are not the hub, silent and closed ones: None."""
    fake_net.open = {"192.0.2.2", "192.0.2.3"}
    fake_net.wrong_key = {"192.0.2.2"}
    fake_net.silent = {"192.0.2.4"}
    result = await async_scan_for_hub(
        hass, [_net("192.0.2.0/29"), _net("192.0.2.0/30")], DEVICE_ID, LOCAL_KEY
    )
    assert result is None
    # The /30 lies inside the /29, so its addresses are not probed twice.
    assert sorted(fake_net.probed) == sorted(f"192.0.2.{n}" for n in range(1, 7))
    assert sorted(fake_net.verified) == ["192.0.2.2", "192.0.2.3"]


async def test_scan_no_networks(hass: HomeAssistant, fake_net: FakeNetwork) -> None:
    """Nothing to scan: None without any connect."""
    assert await async_scan_for_hub(hass, [], DEVICE_ID, LOCAL_KEY) is None
    assert fake_net.probed == []


# Home Assistant's own networks.


def _adapter(
    name: str, addresses: list[tuple[str, int]], *, enabled: bool = True
) -> dict[str, Any]:
    return {
        "name": name,
        "index": 1,
        "enabled": enabled,
        "auto": True,
        "default": enabled,
        "ipv6": [],
        "ipv4": [
            {"address": address, "network_prefix": prefix}
            for address, prefix in addresses
        ],
    }


async def test_default_networks(hass: HomeAssistant) -> None:
    """Enabled private networks only, large ones narrowed to the /24 around HA."""
    adapters = [
        _adapter("eth0", [("10.77.20.5", 24), ("8.8.8.8", 24)]),
        _adapter("eth1", [("192.168.7.9", 24)], enabled=False),
        _adapter("docker0", [("172.17.3.1", 16)]),
        _adapter("big", [("10.40.1.2", 22), ("10.50.0.1", 8)]),
        _adapter("lo", [("127.0.0.1", 8)]),
        _adapter("ll", [("169.254.3.4", 16)]),
        _adapter("dup", [("10.77.20.6", 24)]),
        _adapter("bad", [("not-an-ip", 24), ("10.60.0.1", 99)]),
    ]
    with patch(
        "homeassistant.components.network.async_get_adapters",
        AsyncMock(return_value=adapters),
    ):
        networks = await async_default_networks(hass)
    assert networks == [
        _net("10.77.20.0/24"),
        _net("172.17.3.0/24"),
        _net("10.40.0.0/22"),
        _net("10.50.0.0/24"),
    ]


# Both together.


class FindCalls:
    """Records the order of the listen and the scans in async_find_hub."""

    def __init__(self) -> None:
        """Nothing is found until told otherwise."""
        self.calls: list[Any] = []
        self.heard: str | None = None
        self.hub_network: IPv4Network | None = None
        self.defaults = [_net("10.77.20.0/24"), _net("10.77.1.0/24")]

    async def listen(self, hass: HomeAssistant, device_id: str) -> str | None:
        """Fake broadcast listen."""
        self.calls.append("listen")
        return self.heard

    async def scan(
        self,
        hass: HomeAssistant,
        networks: list[IPv4Network],
        device_id: str,
        local_key: str,
    ) -> str | None:
        """Fake scan: finds the hub if its network is scanned."""
        self.calls.append([str(net) for net in networks])
        if self.hub_network in networks:
            return "192.0.2.10"
        return None

    async def default_networks(self, hass: HomeAssistant) -> list[IPv4Network]:
        """Fake HA networks."""
        self.calls.append("defaults")
        return list(self.defaults)


@pytest.fixture
def find_calls() -> Generator[FindCalls]:
    """Patch the parts async_find_hub is built from."""
    calls = FindCalls()
    with (
        patch.object(discovery, "async_listen_for_hub", side_effect=calls.listen),
        patch.object(discovery, "async_scan_for_hub", side_effect=calls.scan),
        patch.object(
            discovery, "async_default_networks", side_effect=calls.default_networks
        ),
    ):
        yield calls


async def test_find_by_broadcast(hass: HomeAssistant, find_calls: FindCalls) -> None:
    """A broadcast answers first and nothing is scanned."""
    find_calls.heard = "192.0.2.10"
    assert (
        await async_find_hub(hass, DEVICE_ID, LOCAL_KEY, [_net("10.77.1.0/24")])
        == "192.0.2.10"
    )
    assert find_calls.calls == ["listen"]


async def test_find_in_typed_network(
    hass: HomeAssistant, find_calls: FindCalls
) -> None:
    """The typed networks are scanned before HA's own, which are then skipped."""
    find_calls.hub_network = _net("10.77.1.0/24")
    result = await async_find_hub(
        hass,
        DEVICE_ID,
        LOCAL_KEY,
        [_net("10.77.1.0/24"), _net("10.77.1.0/24"), _net("10.77.2.0/24")],
    )
    assert result == "192.0.2.10"
    assert find_calls.calls == ["listen", ["10.77.1.0/24", "10.77.2.0/24"]]


async def test_find_in_default_network(
    hass: HomeAssistant, find_calls: FindCalls
) -> None:
    """HA's own networks come last, without those already scanned."""
    find_calls.hub_network = _net("10.77.20.0/24")
    result = await async_find_hub(hass, DEVICE_ID, LOCAL_KEY, [_net("10.77.0.0/22")])
    assert result == "192.0.2.10"
    assert find_calls.calls == [
        "listen",
        ["10.77.0.0/22"],
        "defaults",
        ["10.77.20.0/24"],
    ]


async def test_find_nothing(hass: HomeAssistant, find_calls: FindCalls) -> None:
    """No typed network: listen, then HA's networks; None if all fail."""
    assert await async_find_hub(hass, DEVICE_ID, LOCAL_KEY) is None
    assert find_calls.calls == [
        "listen",
        "defaults",
        ["10.77.20.0/24", "10.77.1.0/24"],
    ]


async def test_find_no_networks_at_all(
    hass: HomeAssistant, find_calls: FindCalls
) -> None:
    """No default networks and none typed: no scan at all."""
    find_calls.defaults = []
    assert await async_find_hub(hass, DEVICE_ID, LOCAL_KEY) is None
    assert find_calls.calls == ["listen", "defaults"]
