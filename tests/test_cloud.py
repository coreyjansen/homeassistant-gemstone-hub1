"""Tests for custom_components/gemstone_hub1/cloud.py (aiohttp needed, no Home Assistant).

The known answers below were produced by running the live-verified reference
tools/gemstone_cloud_key.py with the DUMMY credentials and fixed inputs used
here (fixed uuid4 and time, a fake transport). They are not derived from the
port. No test reaches the network: every request goes to FakeSession.
"""

from __future__ import annotations

import importlib
import json
import sys
import urllib.parse
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

pytest.importorskip("aiohttp")

import aiohttp

# Make tests/_pure.py importable whatever pytest's rootdir or import mode.
sys.path.insert(0, str(Path(__file__).resolve().parent))

import _pure

cloud = importlib.import_module(f"{_pure.PACKAGE_NAME}.cloud")
oem = importlib.import_module(f"{_pure.PACKAGE_NAME}.oem")

DUMMY = cloud.OemCredentials(
    package="com.example.dummy",
    app_key="dummyappkey000000000",
    app_secret="dummyappsecret00000000000000000s",
    bmp_key="dummybmpkey000000000000000000000",
    cert_sha256="AA:BB:CC:DD:EE:FF:00:11",
    ch_key="0a1b2c3d",
    api_host="a1-us.iotbing.com",
    app_version="1.8.10",
)
FIXED_UUID = uuid.UUID("12345678-1234-5678-1234-567812345678")
FIXED_TIME = 1764460800.0
MODULUS = 2**1023 + 1234567
EXPONENT = 65537
EMAIL = "user@example.com"
PASSWORD = "hunter2"
SID = "dummysid"
HUB_KEY = "k" * 16

# Reference outputs (tools/gemstone_cloud_key.py, dummy credentials).
REF_SIGN_KEY = (
    b"com.example.dummy_AA:BB:CC:DD:EE:FF:00:11_dummybmpkey000000000000000000000_"
    b"dummyappsecret00000000000000000s"
)
REF_POST_DATA_HASH = {
    "": "8f00b204d41d8cd9ecf8427ee9800998",
    '{"countryCode":"1","email":"probe@example.com"}': "f1e6355f443fddb287ab4d5760dadbed",
    "hello": "bc4b2a765d41402a1017c592b9719d91",
}
REF_SELFTEST_PARAMS = {
    "a": "tuya.m.user.email.token.create",
    "v": "1.0",
    "clientId": "dummyappkey000000000",
    "chKey": "0a1b2c3d",
    "deviceId": "12345678123456781234567812345678123456781234",
    "os": "Android",
    "lang": "en",
    "appVersion": "1.8.10",
    "ttid": "android",
    "requestId": "12345678-1234-5678-1234-567812345678",
    "time": "1764460800",
    "postData": '{"countryCode":"1","email":"probe@example.com"}',
}
REF_SELFTEST_SIGN = "3d3e49066509530e32153d2b0ef96cb8161c609187650951bb788a4c57046340"
REF_PASSWD = (
    "b1b041ca05c440173a1b68d15f98b7c027e9ecb88ed96f23256cc5c8fe22adf19cbd647cc00798"
    "4e9db51c284db57cb6bac9b2842e252ab535b397b2e5b8b6890f166997b25dee32248f73cc2cd0"
    "d617982a6ce6140dfc0e293ee960ce297029e1c45263687dc76d30aec590f404e8e71c242ef361"
    "0a32f3e319ad51fb95756"
)
_COMMON = (
    "clientId=dummyappkey000000000&chKey=0a1b2c3d"
    "&deviceId=12345678123456781234567812345678123456781234&os=Android&lang=en"
    "&appVersion=1.8.10&ttid=android&requestId=12345678-1234-5678-1234-567812345678"
    "&time=1764460800"
)
REF_URLS = [
    "https://a1-us.iotbing.com/api.json?a=tuya.m.user.email.token.create&v=1.0&"
    + _COMMON
    + "&postData=%7B%22countryCode%22%3A%221%22%2C%22email%22%3A%22user%40example.com%22%7D"
    "&sign=f27f932fdea66e73e7adfea2172a9724d84c8566d7f7259269adcf741e5de63b",
    "https://a1-us.iotbing.com/api.json?a=tuya.m.user.email.password.login&v=1.0&"
    + _COMMON
    + "&postData=%7B%22countryCode%22%3A%221%22%2C%22email%22%3A%22user%40example.com%22"
    "%2C%22passwd%22%3A%22" + REF_PASSWD + "%22%2C%22token%22%3A%22tok123%22"
    "%2C%22ifencrypt%22%3A1%2C%22options%22%3A%22%7B%5C%22group%5C%22%3A+1%7D%22%7D"
    "&sign=a834fa655c4d0b527082679c82916e0c9587507486bef56440c1eaf5feb02de9",
    "https://a1.tuyaus.com/api.json?a=tuya.m.location.list&v=2.1&"
    + _COMMON
    + "&sid=dummysid&sign=abf2da6fd4d963e89b12ef1e4a01168a468acafc502e992b30b8a32511ed1bdd",
    "https://a1.tuyaus.com/api.json?a=tuya.m.my.group.device.list&v=1.0&"
    + _COMMON
    + "&sid=dummysid&gid=4242"
    "&sign=f2e5c8044e70178b3192e3ef6bc411e1c4ea7056dc2f03775a971ccbba9cfd0a",
]


def ok(result: Any) -> dict[str, Any]:
    """A successful cloud reply."""
    return {"success": True, "result": result}


def fail(code: str, message: str) -> dict[str, Any]:
    """A failed cloud reply."""
    return {"success": False, "errorCode": code, "errorMsg": message}


TOKEN_REPLY = ok(
    {
        "publicKey": str(MODULUS),
        "exponent": str(EXPONENT),
        "token": "tok123",
        "pbKey": "x",
    }
)


def login_reply(mobile_api_url: str | None = "https://a1.tuyaus.com") -> dict:
    """A successful password login reply."""
    result: dict[str, Any] = {"sid": SID}
    if mobile_api_url is not None:
        result["domain"] = {"mobileApiUrl": mobile_api_url}
    return ok(result)


class FakeResponse:
    """Async context manager standing in for an aiohttp response."""

    def __init__(
        self,
        body: Any = None,
        *,
        status: int = 200,
        raw: bytes | None = None,
        error: BaseException | None = None,
    ) -> None:
        """Hold the reply, or the error to raise on enter."""
        self.status = status
        self._raw = raw if raw is not None else json.dumps(body).encode()
        self._error = error

    async def __aenter__(self) -> FakeResponse:
        """Raise the transport error, if any, as aiohttp would."""
        if self._error is not None:
            raise self._error
        return self

    async def __aexit__(self, *exc: object) -> bool:
        """Do not swallow errors."""
        return False

    async def read(self) -> bytes:
        """Return the raw body."""
        return self._raw


class FakeSession:
    """Records every POST and answers from a script. Never opens a socket."""

    def __init__(self, *replies: Any) -> None:
        """Queue replies: dicts become JSON bodies, FakeResponse is used as is."""
        self.replies = [
            r if isinstance(r, FakeResponse) else FakeResponse(r) for r in replies
        ]
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def post(self, url: Any, **kwargs: Any) -> FakeResponse:
        """Record the request and return the next reply."""
        self.calls.append((str(url), kwargs))
        return self.replies.pop(0)

    def query(self, index: int) -> dict[str, str]:
        """Return the decoded query parameters of one recorded call."""
        parsed = urllib.parse.urlsplit(self.calls[index][0])
        return {k: v[0] for k, v in urllib.parse.parse_qs(parsed.query).items()}

    def host(self, index: int) -> str:
        """Return the host of one recorded call."""
        return urllib.parse.urlsplit(self.calls[index][0]).netloc


@pytest.fixture(autouse=True)
def fixed_ids(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make request ids, the client id and the timestamp deterministic."""
    monkeypatch.setattr(cloud, "uuid", SimpleNamespace(uuid4=lambda: FIXED_UUID))
    monkeypatch.setattr(cloud, "time", SimpleNamespace(time=lambda: FIXED_TIME))


def make_client(*replies: Any) -> tuple[Any, FakeSession]:
    """A client with the dummy credentials and a scripted session."""
    session = FakeSession(*replies)
    return cloud.GemstoneCloud(session, DUMMY), session


# Pure signing functions.


@pytest.mark.parametrize(("data", "expected"), REF_POST_DATA_HASH.items())
def test_post_data_hash(data: str, expected: str) -> None:
    """postData is replaced by the reference's shuffled MD5."""
    assert cloud.post_data_hash(data) == expected


def test_sign_key() -> None:
    """The HMAC key is package_certSha256_bmpKey_appSecret."""
    assert DUMMY.sign_key == REF_SIGN_KEY


def test_sign_params() -> None:
    """The signature matches the reference for a fixed parameter set."""
    assert cloud.sign_params(REF_SELFTEST_PARAMS, REF_SIGN_KEY) == REF_SELFTEST_SIGN


def test_sign_params_skips_unsigned_and_empty() -> None:
    """Unsigned names and empty values do not change the signature."""
    params = dict(REF_SELFTEST_PARAMS, gid="4242", sign="x", lat="", et="")
    assert cloud.sign_params(params, REF_SIGN_KEY) == REF_SELFTEST_SIGN
    changed = dict(REF_SELFTEST_PARAMS, lang="de")
    assert cloud.sign_params(changed, REF_SIGN_KEY) != REF_SELFTEST_SIGN


def test_encrypt_password() -> None:
    """RSA(md5(password)) matches the reference, for int and str key parts."""
    assert cloud.encrypt_password(PASSWORD, MODULUS, EXPONENT) == REF_PASSWD
    assert cloud.encrypt_password(PASSWORD, str(MODULUS), str(EXPONENT)) == REF_PASSWD


def test_builtin_credentials_shape() -> None:
    """The built-in credentials come from oem.py (values are not printed)."""
    gemstone = cloud.GEMSTONE
    assert gemstone.app_version == "1.8.10"
    assert all(
        (
            gemstone.package == oem.PACKAGE,
            gemstone.app_key == oem.APP_KEY,
            gemstone.app_secret == oem.APP_SECRET,
            gemstone.bmp_key == oem.BMP_KEY,
            gemstone.cert_sha256 == oem.CERT_SHA256,
            gemstone.ch_key == oem.CH_KEY,
            gemstone.api_host == oem.DEFAULT_API_HOST,
        )
    )


def test_reprs_hide_secrets() -> None:
    """Neither the credentials nor a device show their secrets in repr."""
    text = repr(DUMMY)
    for secret in (DUMMY.app_key, DUMMY.app_secret, DUMMY.bmp_key, DUMMY.ch_key):
        assert secret not in text
    assert DUMMY.cert_sha256 not in text
    device = cloud.CloudDevice("dev1", "Hub", HUB_KEY, cloud.HUB1_PRODUCT_ID, "Home")
    assert HUB_KEY not in repr(device)
    assert "local_key" not in repr(device)
    assert "dev1" in repr(device)


# Requests.


async def test_login_and_devices_match_reference_wire_format() -> None:
    """The whole login and device list sequence is byte-identical to the reference."""
    client, session = make_client(
        TOKEN_REPLY,
        login_reply(),
        ok([{"groupId": 4242, "name": "Home"}]),
        ok(
            [
                {
                    "devId": "dev1",
                    "name": "Hub",
                    "localKey": HUB_KEY,
                    "productId": cloud.HUB1_PRODUCT_ID,
                }
            ]
        ),
    )
    await client.login(EMAIL, PASSWORD, "1")
    devices = await client.devices()

    assert [url for url, _ in session.calls] == REF_URLS
    for _, kwargs in session.calls:
        assert kwargs["timeout"].total == 20
    assert client.host == "a1.tuyaus.com"
    assert devices == [
        cloud.CloudDevice("dev1", "Hub", HUB_KEY, cloud.HUB1_PRODUCT_ID, "Home")
    ]
    assert SID not in repr(client)


async def test_request_construction() -> None:
    """chKey is signed and sent, sid only after login, gid on the device list."""
    client, session = make_client(
        TOKEN_REPLY,
        login_reply(None),
        ok([{"groupId": 7, "name": "Home"}]),
        ok([]),
    )
    await client.login(EMAIL, PASSWORD, "44")
    assert await client.devices() == []

    token, login, homes, devices = (session.query(i) for i in range(4))
    for params in (token, login, homes, devices):
        assert params["chKey"] == DUMMY.ch_key
        assert params["clientId"] == DUMMY.app_key
        unsigned = {k: v for k, v in params.items() if k != "sign"}
        assert params["sign"] == cloud.sign_params(unsigned, DUMMY.sign_key)
    assert "sid" not in token
    assert "sid" not in login
    assert homes["sid"] == SID
    assert devices["sid"] == SID
    assert devices["gid"] == "7"
    assert "gid" not in homes
    assert json.loads(token["postData"]) == {"countryCode": "44", "email": EMAIL}
    login_post = json.loads(login["postData"])
    assert login_post["countryCode"] == "44"
    assert login_post["passwd"] == REF_PASSWD
    assert PASSWORD not in login["postData"]
    # No redirect named: the default host stays.
    assert {session.host(i) for i in range(4)} == {"a1-us.iotbing.com"}


@pytest.mark.parametrize(
    "mobile_api_url",
    [
        "http://a1.tuyaus.com",
        "https://evil.example.com",
        "https://tuyaus.com.evil.example",
        "https://eviltuyaus.com",
        "https://a1.tuyaus.com:8443",
        "https://user@a1.tuyaus.com",
        "a1.tuyaus.com",
        "",
    ],
)
async def test_redirect_ignored(mobile_api_url: str) -> None:
    """Only an https host under an allowed Tuya domain is followed."""
    client, session = make_client(TOKEN_REPLY, login_reply(mobile_api_url), ok([]))
    await client.login(EMAIL, PASSWORD)
    await client.devices()
    assert client.host == "a1-us.iotbing.com"
    assert session.host(2) == "a1-us.iotbing.com"


@pytest.mark.parametrize(
    ("mobile_api_url", "expected"),
    [
        ("https://a1.tuyaeu.com", "a1.tuyaeu.com"),
        ("https://a1.tuyaus.com/", "a1.tuyaus.com"),
        ("https://A1-US.IOTBING.COM", "a1-us.iotbing.com"),
        ("https://a1.tuyain.com/api.json", "a1.tuyain.com"),
    ],
)
async def test_redirect_followed(mobile_api_url: str, expected: str) -> None:
    """Allowed hosts are followed for the requests after login."""
    client, session = make_client(TOKEN_REPLY, login_reply(mobile_api_url), ok([]))
    await client.login(EMAIL, PASSWORD)
    await client.devices()
    assert client.host == expected
    assert session.host(2) == expected


# Errors.


@pytest.mark.parametrize("failing_call", [0, 1])
async def test_login_rejected(failing_call: int) -> None:
    """success=false from either login call is an auth error with the cloud's text."""
    replies: list[Any] = [TOKEN_REPLY, login_reply()]
    replies[failing_call] = fail("USER_PASSWD_WRONG", "Incorrect account or password")
    client, _ = make_client(*replies)
    with pytest.raises(cloud.CloudAuthError) as exc_info:
        await client.login(EMAIL, PASSWORD)
    assert exc_info.value.code == "USER_PASSWD_WRONG"
    assert exc_info.value.message == "Incorrect account or password"
    with pytest.raises(cloud.CloudError, match="not_logged_in"):
        await client.devices()


async def test_later_failure_is_cloud_error() -> None:
    """A failure after login is a plain CloudError, not an auth error."""
    client, _ = make_client(
        TOKEN_REPLY, login_reply(), fail("SING_VALIDATE_FALED_4", "sign invalid")
    )
    await client.login(EMAIL, PASSWORD)
    with pytest.raises(cloud.CloudError) as exc_info:
        await client.devices()
    assert not isinstance(exc_info.value, cloud.CloudAuthError)
    assert not isinstance(exc_info.value, cloud.CloudConnectionError)
    assert exc_info.value.code == "SING_VALIDATE_FALED_4"


@pytest.mark.parametrize(
    "token_result",
    [None, {"token": "t"}, {"publicKey": "abc", "exponent": "3", "token": "t"}],
)
async def test_bad_token_reply(token_result: Any) -> None:
    """An incomplete token reply is a CloudError, not an auth error."""
    client, _ = make_client(ok(token_result))
    with pytest.raises(cloud.CloudError) as exc_info:
        await client.login(EMAIL, PASSWORD)
    assert not isinstance(exc_info.value, cloud.CloudAuthError)


async def test_login_without_sid() -> None:
    """A login reply without a session is a CloudError."""
    client, _ = make_client(TOKEN_REPLY, ok({"domain": {}}))
    with pytest.raises(cloud.CloudError, match="invalid_response"):
        await client.login(EMAIL, PASSWORD)


@pytest.mark.parametrize(
    "reply",
    [
        FakeResponse(error=aiohttp.ClientConnectionError("refused")),
        FakeResponse(error=TimeoutError()),
        FakeResponse(raw=b"<html>gateway</html>"),
        FakeResponse(raw=b"[1, 2]"),
        FakeResponse({"success": True}, status=502),
    ],
)
async def test_network_failure(reply: FakeResponse) -> None:
    """Transport problems and non-JSON replies are connection errors."""
    client, _ = make_client(reply)
    with pytest.raises(cloud.CloudConnectionError):
        await client.login(EMAIL, PASSWORD)


async def test_connection_error_does_not_leak_url() -> None:
    """The aiohttp message (which may hold the URL and sid) is dropped."""
    leaky = aiohttp.ClientError(f"https://a1.tuyaus.com/api.json?sid={SID}")
    client, _ = make_client(TOKEN_REPLY, login_reply(), FakeResponse(error=leaky))
    await client.login(EMAIL, PASSWORD)
    with pytest.raises(cloud.CloudConnectionError) as exc_info:
        await client.devices()
    assert SID not in str(exc_info.value)
    assert exc_info.value.__cause__ is None
    assert exc_info.value.__suppress_context__


# Device parsing.


async def test_device_parsing() -> None:
    """Every home is listed; keyless and duplicate records are dropped."""
    client, session = make_client(
        TOKEN_REPLY,
        login_reply(),
        ok(
            [
                {"groupId": 1, "name": "Main"},
                {"gid": 2, "name": "Cabin"},
                {"id": 3},
                "junk",
            ]
        ),
        ok(
            [
                {
                    "devId": "hub-a",
                    "name": "Front",
                    "localKey": "a" * 16,
                    "productId": cloud.HUB1_PRODUCT_ID,
                },
                {"devId": "sub-1", "name": "Zigbee child"},
                "junk",
            ]
        ),
        ok(
            [
                {"devId": "plug-b", "localKey": "b" * 16, "productId": "other"},
                {"devId": "hub-a", "name": "Front again", "localKey": "a" * 16},
            ]
        ),
        ok(None),
    )
    await client.login(EMAIL, PASSWORD)
    devices = await client.devices()
    assert [session.query(i).get("gid") for i in range(3, 6)] == ["1", "2", "3"]
    assert devices == [
        cloud.CloudDevice("hub-a", "Front", "a" * 16, cloud.HUB1_PRODUCT_ID, "Main"),
        cloud.CloudDevice("plug-b", "plug-b", "b" * 16, "other", "Cabin"),
    ]


async def test_device_list_not_a_list() -> None:
    """An unexpected device list shape is a CloudError."""
    client, _ = make_client(TOKEN_REPLY, login_reply(), ok({"homes": []}))
    await client.login(EMAIL, PASSWORD)
    with pytest.raises(cloud.CloudError, match="invalid_response"):
        await client.devices()
