"""Find the hub's LAN address from its device id and local key.

Two ways, tried in order by async_find_hub:

1. Listen for the discovery datagram Tuya devices broadcast every few seconds
   (UDP 6666 plain, 6667 encrypted with Tuya's public UDP key, 7000 for
   protocol 3.5). This only works when Home Assistant shares the hub's
   broadcast domain.
2. Scan networks for an open TCP 6668 and ask each open address for its
   status with the local key. A protocol 3.4 session only starts with the
   right key, so a status reply proves the address is this hub.

Only private IPv4 networks of at most SCAN_MAX_NETWORK_SIZE addresses are
ever scanned. The listener and the scan never raise for network errors; they
return None when they find nothing. The local key is never logged.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
import socket
from collections.abc import Iterable, Sequence
from ipaddress import IPv4Address, IPv4Interface, IPv4Network, ip_network
from typing import TYPE_CHECKING, Any

import tinytuya
from homeassistant.components import network

from .const import (
    DISCOVERY_LISTEN_TIMEOUT,
    DISCOVERY_UDP_PORTS,
    SCAN_CONCURRENCY,
    SCAN_CONNECT_TIMEOUT,
    SCAN_MAX_ADDRESSES,
    SCAN_MAX_NETWORK_SIZE,
    TUYA_PORT,
)
from .hub import GemstoneHub1Client, GemstoneHub1Error, IncompleteStatus, InvalidKey

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)

# Address the broadcast listeners bind to.
LISTEN_ADDRESS = "0.0.0.0"

# Entries in the "Network to search" text are split on commas and whitespace.
_SEPARATORS = re.compile(r"[\s,]+")


# Typed networks.


def parse_networks(text: str) -> list[IPv4Network]:
    """Parse comma or space separated networks typed by the user.

    Each entry is a CIDR network (10.77.1.0/24) or a bare address, which
    stands for the /24 around it. Duplicates are dropped. Raises ValueError,
    with a message meant for the user, for anything that is not a private
    IPv4 network of at most SCAN_MAX_NETWORK_SIZE addresses, or when all the
    networks together hold more than SCAN_MAX_ADDRESSES.
    """
    networks: list[IPv4Network] = []
    for entry in _SEPARATORS.split(text.strip()):
        if not entry:
            continue
        parsed = _parse_network(entry)
        if parsed not in networks:
            networks.append(parsed)
    total = sum(net.num_addresses for net in networks)
    if total > SCAN_MAX_ADDRESSES:
        raise ValueError(
            f"Those networks hold {total} addresses; one search covers at "
            f"most {SCAN_MAX_ADDRESSES}, for example one /22 or four /24 networks"
        )
    return networks


def _parse_network(entry: str) -> IPv4Network:
    """Parse one entry of the network text. Raises ValueError for the user."""
    try:
        if "/" in entry:
            parsed = IPv4Network(entry, strict=False)
        else:
            parsed = IPv4Network(f"{IPv4Address(entry)}/24", strict=False)
    except ValueError:
        if _is_ipv6(entry):
            raise ValueError(
                f"{entry} is IPv6; enter an IPv4 network such as 192.168.1.0/24"
            ) from None
        raise ValueError(
            f"{entry} is not an IP address or a network such as 192.168.1.0/24"
        ) from None
    if parsed.num_addresses > SCAN_MAX_NETWORK_SIZE:
        raise ValueError(
            f"{entry} is too large; enter a /22 or smaller network "
            f"(at most {SCAN_MAX_NETWORK_SIZE} addresses)"
        )
    if not parsed.is_private:
        raise ValueError(
            f"{entry} is not a private network; only local networks such as "
            "192.168.1.0/24 or 10.0.0.0/24 can be searched"
        )
    return parsed


def _is_ipv6(entry: str) -> bool:
    """Return whether an entry is an IPv6 address or network."""
    try:
        ip_network(entry, strict=False)
    except ValueError:
        return False
    # IPv4 was tried first, so anything that parses here is IPv6.
    return True


# Home Assistant's own networks.


async def async_default_networks(hass: HomeAssistant) -> list[IPv4Network]:
    """Return the networks of Home Assistant's enabled IPv4 adapters.

    Only private networks are kept. A network larger than
    SCAN_MAX_NETWORK_SIZE is narrowed to the /24 around Home Assistant's own
    address. Loopback and link-local addresses are skipped.
    """
    networks: list[IPv4Network] = []
    for adapter in await network.async_get_adapters(hass):
        if not adapter["enabled"]:
            continue
        for configured in adapter["ipv4"]:
            try:
                interface = IPv4Interface(
                    f"{configured['address']}/{configured['network_prefix']}"
                )
            except (KeyError, ValueError):
                continue
            if interface.ip.is_loopback or interface.ip.is_link_local:
                continue
            net = interface.network
            if net.num_addresses > SCAN_MAX_NETWORK_SIZE:
                net = IPv4Interface(f"{interface.ip}/24").network
            if net.is_private and net not in networks:
                networks.append(net)
    return networks


# Broadcast listener.


def decode_broadcast(data: bytes) -> dict[str, Any] | None:
    """Decode one Tuya discovery datagram, or return None if it is not one."""
    try:
        payload = json.loads(tinytuya.decrypt_udp(data))
    except Exception:  # tinytuya raises almost anything on garbage
        return None
    return payload if isinstance(payload, dict) else None


def _announced_ip(payload: dict[str, Any], source: str) -> str:
    """Return the IPv4 address a broadcast announces, else its source address."""
    announced = payload.get("ip")
    if isinstance(announced, str):
        with contextlib.suppress(ValueError):
            return str(IPv4Address(announced))
    return source


class _BroadcastListener(asyncio.DatagramProtocol):
    """Resolve a future with the address of one device's first broadcast."""

    def __init__(self, device_id: str, found: asyncio.Future[str]) -> None:
        """Listen for broadcasts from this device id."""
        self._device_id = device_id
        self._found = found

    def datagram_received(self, data: bytes, addr: tuple[Any, ...]) -> None:
        """Check one datagram."""
        if self._found.done():
            return
        payload = decode_broadcast(data)
        if payload is None or payload.get("gwId") != self._device_id:
            return
        self._found.set_result(_announced_ip(payload, str(addr[0])))

    def error_received(self, exc: Exception) -> None:
        """Ignore socket errors; the listen times out on its own."""
        _LOGGER.debug("Discovery listener error: %s", exc)


def _bind_udp_socket(port: int) -> socket.socket:
    """Bind a non-blocking UDP socket on every interface.

    The address and, where the platform has it, the port are marked reusable,
    so the bind can share the port with another listener (LocalTuya) that did
    the same.
    """
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if hasattr(socket, "SO_REUSEPORT"):
            with contextlib.suppress(OSError):
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
        sock.setblocking(False)
        sock.bind((LISTEN_ADDRESS, port))
    except BaseException:
        sock.close()
        raise
    return sock


async def _async_open_listener(
    hass: HomeAssistant, port: int, protocol: asyncio.DatagramProtocol
) -> asyncio.BaseTransport:
    """Start listening on one UDP port. Raises OSError if it cannot be bound."""
    sock = _bind_udp_socket(port)
    try:
        transport, _ = await hass.loop.create_datagram_endpoint(
            lambda: protocol, sock=sock
        )
    except BaseException:
        sock.close()
        raise
    return transport


async def async_listen_for_hub(
    hass: HomeAssistant, device_id: str, timeout: float = DISCOVERY_LISTEN_TIMEOUT
) -> str | None:
    """Listen for the hub's discovery broadcast and return its address.

    Ports that cannot be bound are skipped. Returns None at once if none can,
    or after the timeout if the hub was not heard.
    """
    found: asyncio.Future[str] = hass.loop.create_future()
    transports: list[asyncio.BaseTransport] = []
    try:
        for port in DISCOVERY_UDP_PORTS:
            try:
                transports.append(
                    await _async_open_listener(
                        hass, port, _BroadcastListener(device_id, found)
                    )
                )
            except (OSError, ValueError) as err:
                _LOGGER.debug("Cannot listen for broadcasts on UDP %s: %s", port, err)
        if not transports:
            _LOGGER.debug("No discovery port could be bound")
            return None
        try:
            async with asyncio.timeout(timeout):
                host = await found
        except TimeoutError:
            _LOGGER.debug("No broadcast from the hub within %s seconds", timeout)
            return None
        _LOGGER.debug("The hub announced itself at %s", host)
        return host
    finally:
        for transport in transports:
            transport.close()


# Network scan.


def _host_addresses(networks: Iterable[IPv4Network]) -> list[str]:
    """Every host address of the networks, in order, each once."""
    seen: set[str] = set()
    hosts: list[str] = []
    for net in networks:
        for address in net.hosts():
            host = str(address)
            if host not in seen:
                seen.add(host)
                hosts.append(host)
    return hosts


async def _async_port_open(host: str) -> bool:
    """Return whether TUYA_PORT accepts a connection. Closes it at once."""
    try:
        async with asyncio.timeout(SCAN_CONNECT_TIMEOUT):
            _reader, writer = await asyncio.open_connection(host, TUYA_PORT)
    except (OSError, TimeoutError):
        return False
    writer.close()
    with contextlib.suppress(Exception):
        await writer.wait_closed()
    return True


async def _async_is_hub(
    hass: HomeAssistant, host: str, device_id: str, local_key: str
) -> bool:
    """Return whether the hub at host answers a status query with this key."""
    client = GemstoneHub1Client(hass, host, device_id, local_key)
    try:
        await client.async_status()
    except InvalidKey:
        _LOGGER.debug("%s answers on port %s but is not this hub", host, TUYA_PORT)
        return False
    except IncompleteStatus:
        # The session was negotiated, which needs the key: this is the hub.
        return True
    except GemstoneHub1Error as err:
        _LOGGER.debug(
            "%s answers on port %s but not as the hub: %s", host, TUYA_PORT, err
        )
        return False
    return True


async def async_scan_for_hub(
    hass: HomeAssistant,
    networks: Sequence[IPv4Network],
    device_id: str,
    local_key: str,
) -> str | None:
    """Scan the networks for the hub and return its address, or None.

    At most SCAN_CONCURRENCY addresses are worked on at a time. The scan
    stops, cancelling what is still running, as soon as the hub is found.
    """
    hosts = _host_addresses(networks)
    if not hosts:
        return None
    pending = iter(hosts)
    found: list[str] = []

    async def _worker() -> None:
        # The workers share one iterator, so each address is tried once.
        for host in pending:
            if found:
                return
            if (
                await _async_port_open(host)
                and not found
                and await _async_is_hub(hass, host, device_id, local_key)
            ):
                found.append(host)
                return

    _LOGGER.debug("Scanning %s addresses for the hub", len(hosts))
    workers = [
        asyncio.create_task(_worker()) for _ in range(min(SCAN_CONCURRENCY, len(hosts)))
    ]
    try:
        for finished in asyncio.as_completed(workers):
            await finished
            if found:
                break
    finally:
        for worker in workers:
            worker.cancel()
        await asyncio.gather(*workers, return_exceptions=True)
    if found:
        _LOGGER.debug("Found the hub at %s by scanning", found[0])
        return found[0]
    return None


# Both together.


async def async_find_hub(
    hass: HomeAssistant,
    device_id: str,
    local_key: str,
    extra_networks: Sequence[IPv4Network] = (),
) -> str | None:
    """Find the hub: broadcast first, then the typed networks, then HA's own.

    A network of Home Assistant's that is one of the typed networks, or lies
    inside one, is not scanned twice.
    """
    if (host := await async_listen_for_hub(hass, device_id)) is not None:
        return host
    extra: list[IPv4Network] = []
    for net in extra_networks:
        if net not in extra:
            extra.append(net)
    if extra and (host := await async_scan_for_hub(hass, extra, device_id, local_key)):
        return host
    defaults = [
        net
        for net in await async_default_networks(hass)
        if not any(net.subnet_of(other) for other in extra)
    ]
    if defaults:
        return await async_scan_for_hub(hass, defaults, device_id, local_key)
    return None
