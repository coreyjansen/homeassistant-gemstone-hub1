"""Tests for the config flow."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Generator
from ipaddress import IPv4Network
from typing import Any
from unittest.mock import patch

import pytest

pytest.importorskip("pytest_homeassistant_custom_component")

from homeassistant import config_entries
from homeassistant.const import CONF_HOST, CONF_NAME
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.gemstone_hub1.cloud import (
    HUB1_PRODUCT_ID,
    CloudAuthError,
    CloudConnectionError,
    CloudDevice,
    CloudError,
)
from custom_components.gemstone_hub1.const import DOMAIN
from custom_components.gemstone_hub1.hub import CannotConnect, InvalidKey

from .conftest import DEVICE_ID, HOST, LOCAL_KEY, FakeHub

USER_INPUT = {
    CONF_HOST: f" {HOST} ",
    "device_id": DEVICE_ID,
    "local_key": LOCAL_KEY,
    CONF_NAME: "Backyard",
}

EMAIL = "owner@example.com"
PASSWORD = "dummy-password-123"
ACCOUNT_INPUT = {"email": f" {EMAIL} ", "password": PASSWORD, "country_code": "1"}
NEW_KEY = "fedcba9876543210"

HUB = CloudDevice(DEVICE_ID, "Backyard Hub", LOCAL_KEY, HUB1_PRODUCT_ID, "Home")
SECOND_HUB = CloudDevice(
    "ebsecondhub000000000000", "Front Hub", "1" * 16, HUB1_PRODUCT_ID, "Cabin"
)
PLUG = CloudDevice("plug0000000000000000", "A plug", "2" * 16, "otherproduct", "Home")

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")


class FakeAccount:
    """Stand-in for the Gemstone cloud behind GemstoneCloud. No network."""

    def __init__(self) -> None:
        """Start with one Hub1 on the account."""
        self.devices: list[CloudDevice] = [HUB]
        self.login_error: Exception | None = None
        self.devices_error: Exception | None = None
        self.logins: list[tuple[str, str]] = []

    def client(self, session: Any, *args: Any, **kwargs: Any) -> FakeCloud:
        """Build a client bound to this account (signature of the real client)."""
        return FakeCloud(self)


class FakeCloud:
    """Fake GemstoneCloud."""

    def __init__(self, account: FakeAccount) -> None:
        """Bind to a FakeAccount."""
        self.account = account

    async def login(self, email: str, password: str, country_code: str = "1") -> None:
        """Record the email and country code, check the password."""
        self.account.logins.append((email, country_code))
        assert password == PASSWORD
        if self.account.login_error is not None:
            raise self.account.login_error

    async def devices(self) -> list[CloudDevice]:
        """Return the account's devices."""
        if self.account.devices_error is not None:
            raise self.account.devices_error
        return list(self.account.devices)


@pytest.fixture
def account() -> Generator[FakeAccount]:
    """Patch the cloud client used by the config flow."""
    fake = FakeAccount()
    with patch(
        "custom_components.gemstone_hub1.config_flow.GemstoneCloud",
        side_effect=fake.client,
    ):
        yield fake


@pytest.fixture
def validated_keys(fake_hub: FakeHub) -> Generator[list[tuple[str, str, str]]]:
    """Record (host, device id, key) of every local validation in the flow."""
    calls: list[tuple[str, str, str]] = []

    def _client(hass: Any, host: str, device_id: str, local_key: str) -> Any:
        calls.append((host, device_id, local_key))
        return fake_hub.client(hass, host, device_id, local_key)

    with patch(
        "custom_components.gemstone_hub1.config_flow.GemstoneHub1Client",
        side_effect=_client,
    ):
        yield calls


def _assert_no_account_data(data: Any) -> None:
    text = repr(data)
    assert EMAIL not in text
    assert PASSWORD not in text
    assert "email" not in data
    assert "password" not in data


def _schema_key(result: Any, name: str) -> Any:
    for key in result["data_schema"].schema:
        if key == name:
            return key
    raise AssertionError(f"{name} not in schema")


def _suggested(result: Any, name: str) -> Any:
    return (_schema_key(result, name).description or {}).get("suggested_value")


def _device_options(result: Any) -> list[dict[str, str]]:
    key = _schema_key(result, "device")
    return list(result["data_schema"].schema[key].config["options"])


async def _start(hass: HomeAssistant) -> str:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.MENU
    assert result["step_id"] == "user"
    return result["flow_id"]


async def _start_manual(hass: HomeAssistant) -> str:
    flow_id = await _start(hass)
    result = await hass.config_entries.flow.async_configure(
        flow_id, {"next_step_id": "manual"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "manual"
    return flow_id


async def _start_account(hass: HomeAssistant) -> str:
    flow_id = await _start(hass)
    result = await hass.config_entries.flow.async_configure(
        flow_id, {"next_step_id": "account"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "account"
    assert _schema_key(result, "country_code").default() == "1"
    return flow_id


async def test_menu(hass: HomeAssistant) -> None:
    """The user step is a menu with account sign-in first."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.MENU
    assert result["menu_options"] == ["account", "manual"]


# Manual entry.


async def test_user_success(hass: HomeAssistant, fake_hub: FakeHub) -> None:
    """Valid details create an entry with stripped values and the device id as unique id."""
    flow_id = await _start_manual(hass)
    result = await hass.config_entries.flow.async_configure(flow_id, USER_INPUT)
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Backyard"
    assert result["data"] == {
        CONF_HOST: HOST,
        "device_id": DEVICE_ID,
        "local_key": LOCAL_KEY,
    }
    assert result["result"].unique_id == DEVICE_ID
    assert fake_hub.status_calls >= 1
    assert fake_hub.writes == []


async def test_user_default_name(hass: HomeAssistant, fake_hub: FakeHub) -> None:
    """Without a name the default title is used."""
    flow_id = await _start_manual(hass)
    data = {k: v for k, v in USER_INPUT.items() if k != CONF_NAME}
    result = await hass.config_entries.flow.async_configure(flow_id, data)
    await hass.async_block_till_done()
    assert result["title"] == "Gemstone Hub1"


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (CannotConnect("905"), "cannot_connect"),
        (InvalidKey("914"), "invalid_auth"),
        (RuntimeError("boom"), "unknown"),
    ],
)
async def test_user_errors_then_recover(
    hass: HomeAssistant, fake_hub: FakeHub, error: Exception, expected: str
) -> None:
    """Errors show on the form, the key is not echoed back, and a retry works."""
    flow_id = await _start_manual(hass)
    fake_hub.status_error = error
    result = await hass.config_entries.flow.async_configure(flow_id, USER_INPUT)
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": expected}
    for key in result["data_schema"].schema:
        if key == "local_key":
            assert (key.description or {}).get("suggested_value") is None

    fake_hub.status_error = None
    result = await hass.config_entries.flow.async_configure(flow_id, USER_INPUT)
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_user_duplicate(
    hass: HomeAssistant, fake_hub: FakeHub, config_entry: MockConfigEntry
) -> None:
    """A hub that is already configured aborts without contacting it."""
    config_entry.add_to_hass(hass)
    flow_id = await _start_manual(hass)
    result = await hass.config_entries.flow.async_configure(flow_id, USER_INPUT)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert fake_hub.status_calls == 0


# Account sign-in.


async def test_account_success(
    hass: HomeAssistant,
    account: FakeAccount,
    validated_keys: list[tuple[str, str, str]],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """One Hub1 on the account: it is preselected and set up with the fetched key."""
    caplog.set_level(logging.DEBUG)
    flow_id = await _start_account(hass)
    result = await hass.config_entries.flow.async_configure(flow_id, ACCOUNT_INPUT)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "device"
    assert account.logins == [(EMAIL, "1")]
    assert _device_options(result) == [
        {"value": DEVICE_ID, "label": "Backyard Hub (Home)"}
    ]
    assert _schema_key(result, "device").default() == DEVICE_ID
    assert LOCAL_KEY not in repr(result)

    result = await hass.config_entries.flow.async_configure(
        flow_id, {"device": DEVICE_ID, CONF_HOST: f" {HOST} "}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Backyard Hub"
    assert result["data"] == {
        CONF_HOST: HOST,
        "device_id": DEVICE_ID,
        "local_key": LOCAL_KEY,
    }
    assert result["result"].unique_id == DEVICE_ID
    assert validated_keys == [(HOST, DEVICE_ID, LOCAL_KEY)]
    _assert_no_account_data(result["data"])
    _assert_no_account_data(result["result"].data)
    _assert_no_account_data(dict(result["result"].options))
    assert PASSWORD not in caplog.text
    assert LOCAL_KEY not in caplog.text


async def test_account_custom_name(
    hass: HomeAssistant, account: FakeAccount, fake_hub: FakeHub
) -> None:
    """A typed name becomes the title."""
    flow_id = await _start_account(hass)
    await hass.config_entries.flow.async_configure(flow_id, ACCOUNT_INPUT)
    result = await hass.config_entries.flow.async_configure(
        flow_id, {"device": DEVICE_ID, CONF_HOST: HOST, CONF_NAME: " Patio "}
    )
    await hass.async_block_till_done()
    assert result["title"] == "Patio"


async def test_account_several_devices_one_configured(
    hass: HomeAssistant,
    account: FakeAccount,
    validated_keys: list[tuple[str, str, str]],
    config_entry: MockConfigEntry,
) -> None:
    """Configured devices are hidden, Hub1 products come first and are preselected."""
    config_entry.add_to_hass(hass)
    account.devices = [PLUG, HUB, SECOND_HUB]
    flow_id = await _start_account(hass)
    result = await hass.config_entries.flow.async_configure(flow_id, ACCOUNT_INPUT)
    assert result["step_id"] == "device"
    assert _device_options(result) == [
        {"value": SECOND_HUB.device_id, "label": "Front Hub (Cabin)"},
        {"value": PLUG.device_id, "label": "A plug (Home)"},
    ]
    assert _schema_key(result, "device").default() == SECOND_HUB.device_id

    result = await hass.config_entries.flow.async_configure(
        flow_id, {"device": SECOND_HUB.device_id, CONF_HOST: "192.0.2.30"}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {
        CONF_HOST: "192.0.2.30",
        "device_id": SECOND_HUB.device_id,
        "local_key": SECOND_HUB.local_key,
    }
    assert validated_keys == [
        ("192.0.2.30", SECOND_HUB.device_id, SECOND_HUB.local_key)
    ]


async def test_account_all_configured(
    hass: HomeAssistant, account: FakeAccount, config_entry: MockConfigEntry
) -> None:
    """If every device on the account is set up already, the flow aborts."""
    config_entry.add_to_hass(hass)
    flow_id = await _start_account(hass)
    result = await hass.config_entries.flow.async_configure(flow_id, ACCOUNT_INPUT)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_account_no_devices(hass: HomeAssistant, account: FakeAccount) -> None:
    """An account without devices shows an error."""
    account.devices = []
    flow_id = await _start_account(hass)
    result = await hass.config_entries.flow.async_configure(flow_id, ACCOUNT_INPUT)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "account"
    assert result["errors"] == {"base": "no_devices"}


@pytest.mark.parametrize(
    ("attr", "error", "expected"),
    [
        (
            "login_error",
            CloudAuthError("USER_PASSWD_WRONG", "Incorrect account or password"),
            "invalid_account",
        ),
        (
            "login_error",
            CloudConnectionError("timeout", "The request timed out"),
            "cloud_unreachable",
        ),
        (
            "devices_error",
            CloudError("SING_VALIDATE_FALED_4", "sign invalid"),
            "cloud_error",
        ),
        ("login_error", RuntimeError("boom"), "unknown"),
    ],
)
async def test_account_errors_then_recover(
    hass: HomeAssistant,
    account: FakeAccount,
    fake_hub: FakeHub,
    attr: str,
    error: Exception,
    expected: str,
) -> None:
    """Cloud errors show on the form with the cloud's text; the password is not echoed."""
    setattr(account, attr, error)
    flow_id = await _start_account(hass)
    result = await hass.config_entries.flow.async_configure(flow_id, ACCOUNT_INPUT)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "account"
    assert result["errors"] == {"base": expected}
    if isinstance(error, CloudError):
        assert result["description_placeholders"] == {
            "cloud_code": error.code,
            "cloud_message": error.message,
        }
    assert (_schema_key(result, "password").description or {}).get(
        "suggested_value"
    ) is None
    assert PASSWORD not in repr(result)

    setattr(account, attr, None)
    result = await hass.config_entries.flow.async_configure(flow_id, ACCOUNT_INPUT)
    assert result["step_id"] == "device"


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (CannotConnect("905"), "cannot_connect"),
        (InvalidKey("914"), "invalid_auth"),
    ],
)
async def test_account_local_validation_fails(
    hass: HomeAssistant,
    account: FakeAccount,
    fake_hub: FakeHub,
    error: Exception,
    expected: str,
) -> None:
    """A good login but a wrong LAN address shows the error on the device form."""
    flow_id = await _start_account(hass)
    await hass.config_entries.flow.async_configure(flow_id, ACCOUNT_INPUT)
    fake_hub.status_error = error
    result = await hass.config_entries.flow.async_configure(
        flow_id, {"device": DEVICE_ID, CONF_HOST: "192.0.2.99"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "device"
    assert result["errors"] == {"base": expected}
    assert LOCAL_KEY not in repr(result)

    fake_hub.status_error = None
    result = await hass.config_entries.flow.async_configure(
        flow_id, {"device": DEVICE_ID, CONF_HOST: HOST}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_HOST] == HOST


# Reconfigure.


async def _start_reconfigure(
    hass: HomeAssistant, entry: MockConfigEntry, step: str
) -> dict[str, Any]:
    result = await entry.start_reconfigure_flow(hass)
    assert result["type"] is FlowResultType.MENU
    assert result["step_id"] == "reconfigure"
    assert set(result["menu_options"]) == {"reconfigure_account", "reconfigure_manual"}
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": step}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == step
    return result


async def test_reconfigure(
    hass: HomeAssistant, fake_hub: FakeHub, init_integration: MockConfigEntry
) -> None:
    """Manual reconfigure updates host and key after validating them."""
    entry = init_integration
    result = await _start_reconfigure(hass, entry, "reconfigure_manual")

    fake_hub.status_error = InvalidKey("914")
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: "192.0.2.20", "local_key": "x" * 16}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_auth"}

    fake_hub.status_error = None
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: "192.0.2.20", "local_key": NEW_KEY}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.data == {
        CONF_HOST: "192.0.2.20",
        "device_id": DEVICE_ID,
        "local_key": NEW_KEY,
    }


async def test_reconfigure_account(
    hass: HomeAssistant,
    account: FakeAccount,
    fake_hub: FakeHub,
    init_integration: MockConfigEntry,
) -> None:
    """Account reconfigure fetches the rotated key and keeps the device id."""
    entry = init_integration
    account.devices = [
        PLUG,
        CloudDevice(DEVICE_ID, "Backyard Hub", NEW_KEY, HUB1_PRODUCT_ID, "Home"),
    ]
    result = await _start_reconfigure(hass, entry, "reconfigure_account")
    # Suggested rather than a default, so the field can be cleared to search.
    assert _suggested(result, CONF_HOST) == HOST
    assert _schema_key(result, "country_code").default() == "1"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**ACCOUNT_INPUT, CONF_HOST: "192.0.2.21"}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.data == {
        CONF_HOST: "192.0.2.21",
        "device_id": DEVICE_ID,
        "local_key": NEW_KEY,
    }
    _assert_no_account_data(dict(entry.data))
    _assert_no_account_data(dict(entry.options))


async def test_reconfigure_account_errors(
    hass: HomeAssistant,
    account: FakeAccount,
    fake_hub: FakeHub,
    init_integration: MockConfigEntry,
) -> None:
    """Wrong password, a device on another account and a bad LAN address all show errors."""
    entry = init_integration
    result = await _start_reconfigure(hass, entry, "reconfigure_account")
    flow_id = result["flow_id"]
    user_input = {**ACCOUNT_INPUT, CONF_HOST: HOST}

    account.login_error = CloudAuthError("USER_PASSWD_WRONG", "Incorrect")
    result = await hass.config_entries.flow.async_configure(flow_id, user_input)
    assert result["errors"] == {"base": "invalid_account"}
    assert (_schema_key(result, "password").description or {}).get(
        "suggested_value"
    ) is None

    account.login_error = None
    account.devices = [PLUG]
    result = await hass.config_entries.flow.async_configure(flow_id, user_input)
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "device_not_in_account"}

    account.devices = [HUB]
    fake_hub.status_error = CannotConnect("905")
    result = await hass.config_entries.flow.async_configure(flow_id, user_input)
    assert result["errors"] == {"base": "cannot_connect"}

    fake_hub.status_error = None
    result = await hass.config_entries.flow.async_configure(flow_id, user_input)
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.data == {
        CONF_HOST: HOST,
        "device_id": DEVICE_ID,
        "local_key": LOCAL_KEY,
    }


# Blank host: search for the hub.


class FakeFinder:
    """Stand-in for discovery.async_find_hub. No network."""

    def __init__(self) -> None:
        """Find the hub at HOST until told otherwise."""
        self.host: str | None = HOST
        self.error: Exception | None = None
        self.calls: list[tuple[str, str, list[IPv4Network]]] = []

    async def find(
        self,
        hass: HomeAssistant,
        device_id: str,
        local_key: str,
        extra_networks: Any = (),
    ) -> str | None:
        """Record the search; yield once so the flow shows its progress."""
        self.calls.append((device_id, local_key, list(extra_networks)))
        await asyncio.sleep(0)
        if self.error is not None:
            raise self.error
        return self.host


@pytest.fixture
def finder() -> Generator[FakeFinder]:
    """Patch the hub search used by the config flow."""
    fake = FakeFinder()
    with patch(
        "custom_components.gemstone_hub1.config_flow.async_find_hub",
        side_effect=fake.find,
    ):
        yield fake


async def _finish_search(
    hass: HomeAssistant, flow_id: str, result: dict[str, Any]
) -> dict[str, Any]:
    """Check the progress step, let the search finish and continue the flow."""
    assert result["type"] is FlowResultType.SHOW_PROGRESS
    assert result["step_id"] == "search"
    assert result["progress_action"] == "search"
    await hass.async_block_till_done()
    return await hass.config_entries.flow.async_configure(flow_id)


MANUAL_SEARCH_INPUT = {
    "device_id": DEVICE_ID,
    "local_key": LOCAL_KEY,
    CONF_NAME: "Backyard",
}


async def test_manual_search_broadcast(
    hass: HomeAssistant,
    finder: FakeFinder,
    validated_keys: list[tuple[str, str, str]],
) -> None:
    """A blank host is searched for and the address found is validated and stored."""
    flow_id = await _start_manual(hass)
    result = await hass.config_entries.flow.async_configure(
        flow_id, MANUAL_SEARCH_INPUT
    )
    result = await _finish_search(hass, flow_id, result)
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Backyard"
    assert result["data"] == {
        CONF_HOST: HOST,
        "device_id": DEVICE_ID,
        "local_key": LOCAL_KEY,
    }
    assert result["result"].unique_id == DEVICE_ID
    assert finder.calls == [(DEVICE_ID, LOCAL_KEY, [])]
    assert validated_keys == [(HOST, DEVICE_ID, LOCAL_KEY)]


async def test_manual_search_scan_network(
    hass: HomeAssistant,
    finder: FakeFinder,
    validated_keys: list[tuple[str, str, str]],
) -> None:
    """The typed networks are passed to the search; a whitespace host is blank."""
    finder.host = "192.0.2.44"
    flow_id = await _start_manual(hass)
    result = await hass.config_entries.flow.async_configure(
        flow_id,
        {
            **MANUAL_SEARCH_INPUT,
            CONF_HOST: "  ",
            "scan_network": "192.0.2.0/24, 10.77.1.7",
        },
    )
    result = await _finish_search(hass, flow_id, result)
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_HOST] == "192.0.2.44"
    assert "scan_network" not in result["data"]
    assert finder.calls == [
        (
            DEVICE_ID,
            LOCAL_KEY,
            [IPv4Network("192.0.2.0/24"), IPv4Network("10.77.1.0/24")],
        )
    ]
    assert validated_keys == [("192.0.2.44", DEVICE_ID, LOCAL_KEY)]


@pytest.mark.parametrize("error", [None, RuntimeError("boom")])
async def test_manual_search_not_found(
    hass: HomeAssistant,
    finder: FakeFinder,
    fake_hub: FakeHub,
    error: Exception | None,
) -> None:
    """Nothing found (or the search failed): hub_not_found, then a typed host works."""
    finder.host = None
    finder.error = error
    flow_id = await _start_manual(hass)
    result = await hass.config_entries.flow.async_configure(
        flow_id, MANUAL_SEARCH_INPUT
    )
    result = await _finish_search(hass, flow_id, result)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "manual"
    assert result["errors"] == {"base": "hub_not_found"}
    assert _suggested(result, "device_id") == DEVICE_ID
    assert _suggested(result, "local_key") is None
    assert fake_hub.status_calls == 0

    result = await hass.config_entries.flow.async_configure(flow_id, USER_INPUT)
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_HOST] == HOST
    assert len(finder.calls) == 1


async def test_manual_search_again(
    hass: HomeAssistant, finder: FakeFinder, fake_hub: FakeHub
) -> None:
    """After hub_not_found, submitting a blank host again starts a new search."""
    finder.host = None
    flow_id = await _start_manual(hass)
    result = await hass.config_entries.flow.async_configure(
        flow_id, MANUAL_SEARCH_INPUT
    )
    result = await _finish_search(hass, flow_id, result)
    assert result["errors"] == {"base": "hub_not_found"}

    finder.host = HOST
    result = await hass.config_entries.flow.async_configure(
        flow_id, MANUAL_SEARCH_INPUT
    )
    result = await _finish_search(hass, flow_id, result)
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert len(finder.calls) == 2


async def test_manual_search_found_but_rejected(
    hass: HomeAssistant, finder: FakeFinder, fake_hub: FakeHub
) -> None:
    """The address found is validated like a typed one and shown on an error."""
    finder.host = "192.0.2.44"
    fake_hub.status_error = InvalidKey("914")
    flow_id = await _start_manual(hass)
    result = await hass.config_entries.flow.async_configure(
        flow_id, MANUAL_SEARCH_INPUT
    )
    result = await _finish_search(hass, flow_id, result)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "manual"
    assert result["errors"] == {"base": "invalid_auth"}
    assert _suggested(result, CONF_HOST) == "192.0.2.44"
    assert LOCAL_KEY not in repr(result)


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("8.8.8.0/24", "not a private network"),
        ("10.0.0.0/16", "too large"),
        ("fd00::/64", "IPv6"),
        ("somewhere", "not an IP address"),
    ],
)
async def test_manual_invalid_network(
    hass: HomeAssistant,
    finder: FakeFinder,
    fake_hub: FakeHub,
    text: str,
    message: str,
) -> None:
    """An unusable network text is reported on its field and nothing is searched."""
    flow_id = await _start_manual(hass)
    result = await hass.config_entries.flow.async_configure(
        flow_id, {**MANUAL_SEARCH_INPUT, "scan_network": text}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "manual"
    assert result["errors"] == {"scan_network": "invalid_network"}
    assert message in result["description_placeholders"]["network_error"]
    assert _suggested(result, "scan_network") == text
    assert finder.calls == []
    assert fake_hub.status_calls == 0


async def test_manual_typed_host_ignores_network(
    hass: HomeAssistant, finder: FakeFinder, fake_hub: FakeHub
) -> None:
    """With a typed host the network field is ignored, even when invalid."""
    flow_id = await _start_manual(hass)
    result = await hass.config_entries.flow.async_configure(
        flow_id, {**USER_INPUT, "scan_network": "8.8.8.0/24"}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_HOST] == HOST
    assert finder.calls == []


async def test_manual_search_duplicate(
    hass: HomeAssistant,
    finder: FakeFinder,
    fake_hub: FakeHub,
    config_entry: MockConfigEntry,
) -> None:
    """A hub that is already configured aborts before any search."""
    config_entry.add_to_hass(hass)
    flow_id = await _start_manual(hass)
    result = await hass.config_entries.flow.async_configure(
        flow_id, MANUAL_SEARCH_INPUT
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert finder.calls == []


async def test_account_search(
    hass: HomeAssistant,
    account: FakeAccount,
    finder: FakeFinder,
    validated_keys: list[tuple[str, str, str]],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Account path with a blank host: the cloud key is used to find the hub."""
    caplog.set_level(logging.DEBUG)
    flow_id = await _start_account(hass)
    result = await hass.config_entries.flow.async_configure(flow_id, ACCOUNT_INPUT)
    assert result["step_id"] == "device"
    result = await hass.config_entries.flow.async_configure(
        flow_id, {"device": DEVICE_ID, "scan_network": "192.0.2.0/24"}
    )
    result = await _finish_search(hass, flow_id, result)
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Backyard Hub"
    assert result["data"] == {
        CONF_HOST: HOST,
        "device_id": DEVICE_ID,
        "local_key": LOCAL_KEY,
    }
    assert finder.calls == [(DEVICE_ID, LOCAL_KEY, [IPv4Network("192.0.2.0/24")])]
    assert validated_keys == [(HOST, DEVICE_ID, LOCAL_KEY)]
    assert account.logins == [(EMAIL, "1")]
    _assert_no_account_data(result["data"])
    assert PASSWORD not in caplog.text
    assert LOCAL_KEY not in caplog.text


async def test_account_search_not_found(
    hass: HomeAssistant, account: FakeAccount, finder: FakeFinder, fake_hub: FakeHub
) -> None:
    """Account path: nothing found shows hub_not_found on the device form."""
    finder.host = None
    flow_id = await _start_account(hass)
    await hass.config_entries.flow.async_configure(flow_id, ACCOUNT_INPUT)
    result = await hass.config_entries.flow.async_configure(
        flow_id, {"device": DEVICE_ID}
    )
    result = await _finish_search(hass, flow_id, result)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "device"
    assert result["errors"] == {"base": "hub_not_found"}
    assert LOCAL_KEY not in repr(result)

    result = await hass.config_entries.flow.async_configure(
        flow_id, {"device": DEVICE_ID, "scan_network": "1.2.3.0/24"}
    )
    assert result["errors"] == {"scan_network": "invalid_network"}

    result = await hass.config_entries.flow.async_configure(
        flow_id, {"device": DEVICE_ID, CONF_HOST: HOST}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert len(finder.calls) == 1


async def test_reconfigure_manual_search(
    hass: HomeAssistant,
    finder: FakeFinder,
    fake_hub: FakeHub,
    init_integration: MockConfigEntry,
) -> None:
    """Manual reconfigure with the host cleared searches with the entry's device id."""
    entry = init_integration
    result = await _start_reconfigure(hass, entry, "reconfigure_manual")
    assert _suggested(result, CONF_HOST) == HOST
    finder.host = "192.0.2.20"
    flow_id = result["flow_id"]
    result = await hass.config_entries.flow.async_configure(
        flow_id, {"local_key": NEW_KEY}
    )
    result = await _finish_search(hass, flow_id, result)
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.data == {
        CONF_HOST: "192.0.2.20",
        "device_id": DEVICE_ID,
        "local_key": NEW_KEY,
    }
    assert finder.calls == [(DEVICE_ID, NEW_KEY, [])]


async def test_reconfigure_manual_search_not_found(
    hass: HomeAssistant,
    finder: FakeFinder,
    fake_hub: FakeHub,
    init_integration: MockConfigEntry,
) -> None:
    """Manual reconfigure: nothing found keeps the entry and shows the error."""
    entry = init_integration
    result = await _start_reconfigure(hass, entry, "reconfigure_manual")
    finder.host = None
    flow_id = result["flow_id"]
    result = await hass.config_entries.flow.async_configure(
        flow_id, {"local_key": NEW_KEY, "scan_network": "192.0.2.0/24"}
    )
    result = await _finish_search(hass, flow_id, result)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reconfigure_manual"
    assert result["errors"] == {"base": "hub_not_found"}
    assert _suggested(result, "scan_network") == "192.0.2.0/24"
    assert NEW_KEY not in repr(result)
    assert entry.data[CONF_HOST] == HOST


async def test_reconfigure_account_search(
    hass: HomeAssistant,
    account: FakeAccount,
    finder: FakeFinder,
    fake_hub: FakeHub,
    init_integration: MockConfigEntry,
) -> None:
    """Account reconfigure with the host cleared: one sign-in, then a search."""
    entry = init_integration
    account.devices = [
        PLUG,
        CloudDevice(DEVICE_ID, "Backyard Hub", NEW_KEY, HUB1_PRODUCT_ID, "Home"),
    ]
    finder.host = "192.0.2.21"
    result = await _start_reconfigure(hass, entry, "reconfigure_account")
    flow_id = result["flow_id"]
    result = await hass.config_entries.flow.async_configure(flow_id, ACCOUNT_INPUT)
    result = await _finish_search(hass, flow_id, result)
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.data == {
        CONF_HOST: "192.0.2.21",
        "device_id": DEVICE_ID,
        "local_key": NEW_KEY,
    }
    assert finder.calls == [(DEVICE_ID, NEW_KEY, [])]
    assert account.logins == [(EMAIL, "1")]
    _assert_no_account_data(dict(entry.data))


async def test_reconfigure_account_search_not_found(
    hass: HomeAssistant,
    account: FakeAccount,
    finder: FakeFinder,
    fake_hub: FakeHub,
    init_integration: MockConfigEntry,
) -> None:
    """Account reconfigure: nothing found shows the error without signing in again."""
    entry = init_integration
    finder.host = None
    result = await _start_reconfigure(hass, entry, "reconfigure_account")
    flow_id = result["flow_id"]
    result = await hass.config_entries.flow.async_configure(flow_id, ACCOUNT_INPUT)
    result = await _finish_search(hass, flow_id, result)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reconfigure_account"
    assert result["errors"] == {"base": "hub_not_found"}
    assert result["description_placeholders"]["cloud_code"] == ""
    assert _suggested(result, "password") is None
    assert PASSWORD not in repr(result)
    assert account.logins == [(EMAIL, "1")]

    result = await hass.config_entries.flow.async_configure(
        flow_id, {**ACCOUNT_INPUT, CONF_HOST: "192.0.2.22"}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.data[CONF_HOST] == "192.0.2.22"
    assert len(account.logins) == 2


async def _manual_form(hass: HomeAssistant) -> Any:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    return await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "manual"}
    )


@pytest.mark.parametrize(
    ("networks", "expected"),
    [
        ([IPv4Network("10.1.2.0/24"), IPv4Network("172.16.0.0/24")], "10.1.2.0/24"),
        ([], "192.168.1.0/24"),
        (RuntimeError("no adapters"), "192.168.1.0/24"),
    ],
)
async def test_network_field_shows_an_example(
    hass: HomeAssistant, networks: Any, expected: str
) -> None:
    """The network field is prefilled with HA's own network, or a common one."""
    with patch(
        "custom_components.gemstone_hub1.config_flow.async_default_networks",
        side_effect=networks if isinstance(networks, Exception) else None,
        return_value=None if isinstance(networks, Exception) else networks,
    ):
        result = await _manual_form(hass)
    assert result["type"] is FlowResultType.FORM
    assert _suggested(result, "scan_network") == expected


async def test_network_field_keeps_what_the_user_typed(
    hass: HomeAssistant, fake_hub: FakeHub
) -> None:
    """After an error the user's own network text is shown, not the example."""
    result = await _manual_form(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            "scan_network": "not a network",
            "device_id": DEVICE_ID,
            "local_key": LOCAL_KEY,
        },
    )
    assert result["errors"] == {"scan_network": "invalid_network"}
    assert _suggested(result, "scan_network") == "not a network"


async def test_abandoned_flow_does_not_block_a_new_one(
    hass: HomeAssistant, fake_hub: FakeHub
) -> None:
    """A flow left open for the same hub must not abort the next attempt."""
    fake_hub.status_error = CannotConnect("down")
    first = await _manual_form(hass)
    result = await hass.config_entries.flow.async_configure(
        first["flow_id"], USER_INPUT
    )
    assert result["errors"] == {"base": "cannot_connect"}  # left open, id set

    fake_hub.status_error = None
    second = await _manual_form(hass)
    result = await hass.config_entries.flow.async_configure(
        second["flow_id"], USER_INPUT
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert hass.config_entries.flow.async_progress_by_handler(DOMAIN) == []
