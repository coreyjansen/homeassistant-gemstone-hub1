"""Config flow for the Gemstone Hub1.

Two ways in: sign in with the Gemstone account (the local key is fetched from
the cloud), or type the device id and local key by hand. The account password
is only used for the sign-in request; it is never stored, and neither the
session nor a local key is logged or shown.

Every step that asks for the hub's address also accepts a blank one: the flow
then searches for the hub (discovery.py) behind a progress step, and comes
back to the same step with the address it found, which is validated like a
typed one.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from ipaddress import IPv4Network
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_HOST, CONF_NAME
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .cloud import (
    HUB1_PRODUCT_ID,
    CloudAuthError,
    CloudConnectionError,
    CloudDevice,
    CloudError,
    GemstoneCloud,
)
from .const import (
    CONF_DEVICE_ID,
    CONF_LOCAL_KEY,
    CONF_SCAN_NETWORK,
    DEFAULT_NAME,
    DOMAIN,
)
from .discovery import async_default_networks, async_find_hub, parse_networks
from .hub import CannotConnect, GemstoneHub1Client, InvalidKey

_LOGGER = logging.getLogger(__name__)

CONF_EMAIL = "email"
CONF_PASSWORD = "password"
CONF_COUNTRY_CODE = "country_code"
CONF_DEVICE = "device"

# Shown in "Network to search" when Home Assistant's own network is unknown.
FALLBACK_NETWORK_HINT = "192.168.1.0/24"
DEFAULT_COUNTRY_CODE = "1"

_PASSWORD = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
_EMAIL = TextSelector(TextSelectorConfig(type=TextSelectorType.EMAIL))

STEP_MANUAL_SCHEMA = vol.Schema(
    {
        vol.Optional(CONF_HOST): str,
        vol.Optional(CONF_SCAN_NETWORK): str,
        vol.Required(CONF_DEVICE_ID): str,
        vol.Required(CONF_LOCAL_KEY): _PASSWORD,
        vol.Optional(CONF_NAME): str,
    }
)

STEP_ACCOUNT_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_EMAIL): _EMAIL,
        vol.Required(CONF_PASSWORD): _PASSWORD,
        vol.Required(CONF_COUNTRY_CODE, default=DEFAULT_COUNTRY_CODE): str,
    }
)

# Placeholders shown in the cloud error texts.
_NO_CLOUD_DETAILS = {"cloud_code": "", "cloud_message": ""}


@dataclass
class _HubSearch:
    """A search for a hub whose address was left blank, and where to return."""

    step_id: str
    # The step's input, without the account password.
    user_input: dict[str, Any] = field(repr=False)
    device_id: str
    local_key: str = field(repr=False)
    networks: list[IPv4Network]
    task: asyncio.Task[str | None] | None = None
    finished: bool = False
    host: str | None = None


def _typed_host(user_input: dict[str, Any]) -> str:
    """Return the host the user typed, or an empty string."""
    return str(user_input.get(CONF_HOST) or "").strip()


async def _async_validate(
    hass: HomeAssistant, host: str, device_id: str, local_key: str
) -> str | None:
    """Read the hub's status once. Return an error key, or None if it worked."""
    client = GemstoneHub1Client(hass, host, device_id, local_key)
    try:
        await client.async_status()
    except InvalidKey:
        return "invalid_auth"
    except CannotConnect:
        return "cannot_connect"
    except Exception:
        _LOGGER.exception("Unexpected error talking to the hub at %s", host)
        return "unknown"
    return None


async def _async_fetch_devices(
    hass: HomeAssistant, user_input: dict[str, Any]
) -> tuple[list[CloudDevice] | None, str | None, dict[str, str]]:
    """Sign in and list the account's devices.

    Return (devices, None, placeholders) on success, or (None, error key,
    placeholders) on failure. The password is not kept.
    """
    cloud = GemstoneCloud(async_get_clientsession(hass))
    country_code = (
        str(user_input.get(CONF_COUNTRY_CODE) or "").strip().lstrip("+")
        or DEFAULT_COUNTRY_CODE
    )
    try:
        await cloud.login(
            user_input[CONF_EMAIL].strip(), user_input[CONF_PASSWORD], country_code
        )
        devices = await cloud.devices()
    except CloudAuthError as err:
        return None, "invalid_account", _cloud_details(err)
    except CloudConnectionError as err:
        return None, "cloud_unreachable", _cloud_details(err)
    except CloudError as err:
        return None, "cloud_error", _cloud_details(err)
    except Exception:
        _LOGGER.exception("Unexpected error signing in to the Gemstone account")
        return None, "unknown", dict(_NO_CLOUD_DETAILS)
    return devices, None, dict(_NO_CLOUD_DETAILS)


def _cloud_details(err: CloudError) -> dict[str, str]:
    """Placeholders carrying the cloud's own error code and message."""
    return {"cloud_code": err.code, "cloud_message": err.message}


def _device_label(device: CloudDevice) -> str:
    """Label for the device picker: name plus home."""
    if device.home:
        return f"{device.name} ({device.home})"
    return device.name


class GemstoneHub1ConfigFlow(ConfigFlow, domain=DOMAIN):
    """Set up a Hub1 by account sign-in or by address, device id and local key."""

    VERSION = 1
    MINOR_VERSION = 1

    def __init__(self) -> None:
        """Start without any cloud devices or search."""
        self._devices: dict[str, CloudDevice] = {}
        self._search: _HubSearch | None = None
        self._network_hint: str | None = None

    async def _async_network_hint(self) -> str:
        """Suggested text for the "Network to search" field.

        Home Assistant's own network when it is known, since the hub is most
        often on it; otherwise a common home network. It shows the expected
        format and can be edited or cleared.
        """
        if self._network_hint is None:
            try:
                networks = await async_default_networks(self.hass)
            except Exception:
                networks = []
            self._network_hint = str(networks[0]) if networks else FALLBACK_NETWORK_HINT
        return self._network_hint

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose between account sign-in and manual entry."""
        return self.async_show_menu(step_id="user", menu_options=["account", "manual"])

    async def async_step_manual(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the hub's details and test them."""
        errors: dict[str, str] = {}
        placeholders: dict[str, str] = {}
        if user_input is not None:
            device_id = user_input[CONF_DEVICE_ID].strip()
            local_key = user_input[CONF_LOCAL_KEY].strip()
            # An abandoned setup dialog can leave a flow for this hub open.
            # Do not let it block a new attempt.
            await self.async_set_unique_id(device_id, raise_on_progress=False)
            self._abort_if_unique_id_configured()
            host = await self._async_host(
                "manual", user_input, device_id, local_key, errors, placeholders
            )
            if isinstance(host, str):
                error = await _async_validate(self.hass, host, device_id, local_key)
                if error is None:
                    name = (user_input.get(CONF_NAME) or "").strip() or DEFAULT_NAME
                    return self._async_create_hub_entry(
                        name, host, device_id, local_key
                    )
                errors["base"] = error
            elif host is not None:
                return host

        return self.async_show_form(
            step_id="manual",
            data_schema=self.add_suggested_values_to_schema(
                STEP_MANUAL_SCHEMA,
                {
                    CONF_SCAN_NETWORK: await self._async_network_hint(),
                    **{
                        k: v
                        for k, v in (user_input or {}).items()
                        if k != CONF_LOCAL_KEY
                    },
                },
            ),
            errors=errors,
            description_placeholders=placeholders,
        )

    async def async_step_account(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Sign in to the Gemstone account and fetch its devices."""
        errors: dict[str, str] = {}
        placeholders = dict(_NO_CLOUD_DETAILS)
        if user_input is not None:
            devices, error, placeholders = await _async_fetch_devices(
                self.hass, user_input
            )
            if devices is not None and not devices:
                error = "no_devices"
            if error is None and devices:
                self._devices = {device.device_id: device for device in devices}
                return await self.async_step_device()
            errors["base"] = error or "unknown"

        return self.async_show_form(
            step_id="account",
            data_schema=self.add_suggested_values_to_schema(
                STEP_ACCOUNT_SCHEMA,
                {k: v for k, v in (user_input or {}).items() if k != CONF_PASSWORD},
            ),
            errors=errors,
            description_placeholders=placeholders,
        )

    async def async_step_device(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Pick a device from the account and give its LAN address."""
        configured = self._async_current_ids()
        available = [
            device
            for device in self._devices.values()
            if device.device_id not in configured
        ]
        if not available:
            return self.async_abort(reason="already_configured")
        # Hub1 products first, then by name; the first one is preselected.
        available.sort(
            key=lambda d: (d.product_id != HUB1_PRODUCT_ID, d.name.casefold())
        )

        errors: dict[str, str] = {}
        placeholders: dict[str, str] = {}
        if user_input is not None:
            device = self._devices.get(user_input[CONF_DEVICE])
            if device is None or device.device_id in configured:
                errors["base"] = "unknown"
            else:
                await self.async_set_unique_id(
                    device.device_id, raise_on_progress=False
                )
                self._abort_if_unique_id_configured()
                host = await self._async_host(
                    "device",
                    user_input,
                    device.device_id,
                    device.local_key,
                    errors,
                    placeholders,
                )
                if isinstance(host, str):
                    error = await _async_validate(
                        self.hass, host, device.device_id, device.local_key
                    )
                    if error is None:
                        name = (
                            (user_input.get(CONF_NAME) or "").strip()
                            or device.name
                            or DEFAULT_NAME
                        )
                        return self._async_create_hub_entry(
                            name, host, device.device_id, device.local_key
                        )
                    errors["base"] = error
                elif host is not None:
                    return host

        schema = vol.Schema(
            {
                vol.Required(
                    CONF_DEVICE, default=available[0].device_id
                ): SelectSelector(
                    SelectSelectorConfig(
                        options=[
                            SelectOptionDict(
                                value=device.device_id, label=_device_label(device)
                            )
                            for device in available
                        ],
                        mode=SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Optional(CONF_HOST): str,
                vol.Optional(CONF_SCAN_NETWORK): str,
                vol.Optional(CONF_NAME): str,
            }
        )
        return self.async_show_form(
            step_id="device",
            data_schema=self.add_suggested_values_to_schema(
                schema,
                {
                    CONF_SCAN_NETWORK: await self._async_network_hint(),
                    **(user_input or {}),
                },
            ),
            errors=errors,
            description_placeholders=placeholders,
        )

    def _async_create_hub_entry(
        self, title: str, host: str, device_id: str, local_key: str
    ) -> ConfigFlowResult:
        """Create the entry. Both setup paths store exactly these keys."""
        return self.async_create_entry(
            title=title,
            data={
                CONF_HOST: host,
                CONF_DEVICE_ID: device_id,
                CONF_LOCAL_KEY: local_key,
            },
        )

    async def _async_host(
        self,
        step_id: str,
        user_input: dict[str, Any],
        device_id: str,
        local_key: str,
        errors: dict[str, str],
        placeholders: dict[str, str],
    ) -> str | ConfigFlowResult | None:
        """Return the host to validate, or start searching for it.

        A typed host is returned as is (the network field is then ignored).
        For a blank host this returns the progress result of a new search,
        or None with errors filled in when the network text is invalid or a
        search for this step has just found nothing.
        """
        if host := _typed_host(user_input):
            return host
        if self._finished_search(step_id) is not None:
            errors["base"] = "hub_not_found"
            return None
        try:
            networks = parse_networks(str(user_input.get(CONF_SCAN_NETWORK) or ""))
        except ValueError as err:
            errors[CONF_SCAN_NETWORK] = "invalid_network"
            placeholders["network_error"] = str(err)
            return None
        self._search = _HubSearch(
            step_id=step_id,
            user_input={k: v for k, v in user_input.items() if k != CONF_PASSWORD},
            device_id=device_id,
            local_key=local_key,
            networks=networks,
        )
        return await self.async_step_search()

    def _finished_search(self, step_id: str) -> _HubSearch | None:
        """Return the search that has just finished for this step, if any."""
        search = self._search
        if search is not None and search.finished and search.step_id == step_id:
            return search
        return None

    async def async_step_search(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Search the network for the hub while showing progress."""
        search = self._search
        assert search is not None
        if search.task is None:
            search.task = self.hass.async_create_task(
                async_find_hub(
                    self.hass, search.device_id, search.local_key, search.networks
                )
            )
        if not search.task.done():
            return self.async_show_progress(
                step_id="search", progress_action="search", progress_task=search.task
            )
        try:
            search.host = search.task.result()
        except Exception:
            _LOGGER.exception("Unexpected error searching for the hub")
            search.host = None
        search.task = None
        search.finished = True
        return self.async_show_progress_done(next_step_id="search_done")

    async def async_step_search_done(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Go back to the step that started the search, with the address found."""
        search = self._search
        assert search is not None
        step_input = dict(search.user_input)
        if search.host:
            step_input[CONF_HOST] = search.host
        try:
            return await getattr(self, f"async_step_{search.step_id}")(step_input)
        finally:
            self._search = None

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose how to update the address or the local key."""
        return self.async_show_menu(
            step_id="reconfigure",
            menu_options=["reconfigure_account", "reconfigure_manual"],
        )

    async def async_step_reconfigure_manual(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the address or the local key (it can rotate after a firmware update)."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        placeholders: dict[str, str] = {}
        if user_input is not None:
            local_key = user_input[CONF_LOCAL_KEY].strip()
            host = await self._async_host(
                "reconfigure_manual",
                user_input,
                entry.data[CONF_DEVICE_ID],
                local_key,
                errors,
                placeholders,
            )
            if isinstance(host, str):
                error = await _async_validate(
                    self.hass, host, entry.data[CONF_DEVICE_ID], local_key
                )
                if error is None:
                    return self.async_update_reload_and_abort(
                        entry,
                        data_updates={CONF_HOST: host, CONF_LOCAL_KEY: local_key},
                    )
                errors["base"] = error
            elif host is not None:
                return host

        schema = vol.Schema(
            {
                # Suggested rather than a default, so it can be cleared.
                vol.Optional(CONF_HOST): str,
                vol.Optional(CONF_SCAN_NETWORK): str,
                vol.Required(CONF_LOCAL_KEY): _PASSWORD,
            }
        )
        suggested = (
            {CONF_HOST: entry.data[CONF_HOST]}
            if user_input is None
            else {k: v for k, v in user_input.items() if k != CONF_LOCAL_KEY}
        )
        return self.async_show_form(
            step_id="reconfigure_manual",
            data_schema=self.add_suggested_values_to_schema(
                schema,
                {CONF_SCAN_NETWORK: await self._async_network_hint(), **suggested},
            ),
            errors=errors,
            description_placeholders=placeholders,
        )

    async def async_step_reconfigure_account(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Fetch the current local key from the account and update the entry."""
        entry = self._get_reconfigure_entry()
        device_id = entry.data[CONF_DEVICE_ID]
        errors: dict[str, str] = {}
        placeholders = dict(_NO_CLOUD_DETAILS)
        if user_input is not None:
            local_key, error, placeholders = await self._async_account_key(
                user_input, device_id
            )
            if local_key is not None:
                host = await self._async_host(
                    "reconfigure_account",
                    user_input,
                    device_id,
                    local_key,
                    errors,
                    placeholders,
                )
                if isinstance(host, str):
                    error = await _async_validate(self.hass, host, device_id, local_key)
                    if error is None:
                        return self.async_update_reload_and_abort(
                            entry,
                            data_updates={CONF_HOST: host, CONF_LOCAL_KEY: local_key},
                        )
                elif host is not None:
                    return host
            if not errors:
                errors["base"] = error or "unknown"

        schema = vol.Schema(
            {
                vol.Required(CONF_EMAIL): _EMAIL,
                vol.Required(CONF_PASSWORD): _PASSWORD,
                vol.Required(CONF_COUNTRY_CODE, default=DEFAULT_COUNTRY_CODE): str,
                # Suggested rather than a default, so it can be cleared.
                vol.Optional(CONF_HOST): str,
                vol.Optional(CONF_SCAN_NETWORK): str,
            }
        )
        suggested = (
            {CONF_HOST: entry.data[CONF_HOST]}
            if user_input is None
            else {k: v for k, v in user_input.items() if k != CONF_PASSWORD}
        )
        return self.async_show_form(
            step_id="reconfigure_account",
            data_schema=self.add_suggested_values_to_schema(
                schema,
                {CONF_SCAN_NETWORK: await self._async_network_hint(), **suggested},
            ),
            errors=errors,
            description_placeholders=placeholders,
        )

    async def _async_account_key(
        self, user_input: dict[str, Any], device_id: str
    ) -> tuple[str | None, str | None, dict[str, str]]:
        """Return (local key, error key, placeholders) for the reconfigured hub.

        The key comes from the account, or, when this step is resumed after a
        search, from that search, so the cloud is not signed in to twice.
        """
        if (search := self._finished_search("reconfigure_account")) is not None:
            return search.local_key, None, dict(_NO_CLOUD_DETAILS)
        devices, error, placeholders = await _async_fetch_devices(self.hass, user_input)
        if devices is None:
            return None, error, placeholders
        device = next(
            (device for device in devices if device.device_id == device_id), None
        )
        if device is None:
            return None, "device_not_in_account", placeholders
        return device.local_key, None, placeholders
