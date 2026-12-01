"""Gemstone account (Tuya OEM cloud) client, used only to fetch the local key.

This talks to the same Tuya OEM mobile API the "GM Controller" app uses, signed
with the app's own credentials (oem.py). It is a port of the live-verified
reference tools/gemstone_cloud_key.py; the wire format is kept identical.

Secrets handled here: the account password (only RSA encrypted inside one
request), the session id and the devices' local keys. None of them are logged,
and request URLs (which carry the email, the encrypted password and the session
id) are never put into exception messages or logs.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import time
import urllib.parse
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Final

import aiohttp
from yarl import URL

from . import oem

_LOGGER = logging.getLogger(__name__)

# Tuya product id of the Gemstone Hub1.
HUB1_PRODUCT_ID: Final = "l4rlmt9ko5v1xq8o"

# Total timeout for one request, in seconds.
REQUEST_TIMEOUT: Final = 20

# Parameters that take part in the request signature.
SIGNED_PARAMS: Final = frozenset(
    {
        "a",
        "v",
        "lat",
        "lon",
        "lang",
        "deviceId",
        "appVersion",
        "ttid",
        "isH5",
        "h5Token",
        "os",
        "clientId",
        "postData",
        "time",
        "requestId",
        "n4h5",
        "sid",
        "sp",
        "et",
        "chKey",
    }
)

# After login the cloud names the API host of the account's region. Only
# follow it to an https host under one of these Tuya domains.
ALLOWED_API_DOMAINS: Final = (
    "iotbing.com",
    "tuyaus.com",
    "tuyaeu.com",
    "tuyacn.com",
    "tuyain.com",
)


@dataclass(frozen=True)
class OemCredentials:
    """API credentials of a Tuya OEM app. The secrets are left out of repr."""

    package: str
    app_key: str = field(repr=False)
    app_secret: str = field(repr=False)
    bmp_key: str = field(repr=False)
    cert_sha256: str = field(repr=False)
    ch_key: str = field(repr=False)
    api_host: str
    app_version: str

    @property
    def sign_key(self) -> bytes:
        """HMAC key for request signatures: package_certSha256_bmpKey_appSecret."""
        return "_".join(
            [self.package, self.cert_sha256, self.bmp_key, self.app_secret]
        ).encode()


GEMSTONE: Final = OemCredentials(
    package=oem.PACKAGE,
    app_key=oem.APP_KEY,
    app_secret=oem.APP_SECRET,
    bmp_key=oem.BMP_KEY,
    cert_sha256=oem.CERT_SHA256,
    ch_key=oem.CH_KEY,
    api_host=oem.DEFAULT_API_HOST,
    app_version=oem.APP_VERSION,
)


class CloudError(Exception):
    """The cloud answered with an error, or with something unexpected."""

    def __init__(self, code: str, message: str) -> None:
        """Keep the cloud's error code and message."""
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


class CloudAuthError(CloudError):
    """The cloud rejected the login (wrong email, password or country code)."""


class CloudConnectionError(CloudError):
    """The cloud could not be reached or did not answer with valid JSON."""


@dataclass(frozen=True)
class CloudDevice:
    """One device on the account. The local key is left out of repr."""

    device_id: str
    name: str
    local_key: str = field(repr=False)
    product_id: str
    home: str


def post_data_hash(data: str) -> str:
    """Return the shuffled MD5 of postData that is signed in its place."""
    digest = hashlib.md5(data.encode()).hexdigest()
    return digest[8:16] + digest[0:8] + digest[24:32] + digest[16:24]


def sign_params(params: Mapping[str, str], sign_key: bytes) -> str:
    """Return the request signature (HMAC-SHA256 hex) for the given parameters.

    Only the signed parameter names take part, sorted, skipping empty values,
    with postData replaced by its shuffled MD5, joined with "||".
    """
    parts = []
    for key in sorted(params):
        if key not in SIGNED_PARAMS or params[key] == "":
            continue
        value = params[key]
        if key == "postData":
            value = post_data_hash(value)
        parts.append(f"{key}={value}")
    return hmac.new(sign_key, "||".join(parts).encode(), hashlib.sha256).hexdigest()


def encrypt_password(password: str, modulus: int | str, exponent: int | str) -> str:
    """Return RSA(md5(password)) as the app sends it (textbook RSA, lower-case hex)."""
    digest = hashlib.md5(password.encode()).hexdigest()
    encrypted = pow(int.from_bytes(digest.encode(), "big"), int(exponent), int(modulus))
    return f"{encrypted:x}"


def _allowed_api_host(url: Any) -> str | None:
    """Return the host of an https URL under an allowed Tuya domain, else None."""
    if not isinstance(url, str) or not url:
        return None
    try:
        parsed = urllib.parse.urlparse(url)
    except ValueError:
        return None
    host = parsed.hostname
    if parsed.scheme != "https" or not host or parsed.netloc.lower() != host:
        # Rejects other schemes, ports and user info.
        return None
    if any(
        host == domain or host.endswith(f".{domain}") for domain in ALLOWED_API_DOMAINS
    ):
        return host
    return None


class GemstoneCloud:
    """Minimal async client for the Tuya OEM mobile API as used by GM Controller."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        credentials: OemCredentials = GEMSTONE,
    ) -> None:
        """Store the session and credentials. Nothing is sent here."""
        self._session = session
        self._credentials = credentials
        self._sign_key = credentials.sign_key
        self._host = credentials.api_host
        # A random per-client "phone" id, as the app sends.
        self._device_id = uuid.uuid4().hex + uuid.uuid4().hex[:12]
        self._sid: str | None = None

    @property
    def host(self) -> str:
        """Return the API host currently in use."""
        return self._host

    def __repr__(self) -> str:
        """Describe the client without the session id."""
        return f"GemstoneCloud(host={self._host!r})"

    def _build_query(
        self,
        action: str,
        version: str,
        post: Mapping[str, Any] | None,
        extra: Mapping[str, str],
    ) -> str:
        """Build the signed, url-encoded query string, in the reference's order."""
        params: dict[str, str] = {
            "a": action,
            "v": version,
            "clientId": self._credentials.app_key,
            "chKey": self._credentials.ch_key,
            "deviceId": self._device_id,
            "os": "Android",
            "lang": "en",
            "appVersion": self._credentials.app_version,
            "ttid": "android",
            "requestId": str(uuid.uuid4()),
            "time": str(int(time.time())),
        }
        if post is not None:
            params["postData"] = json.dumps(post, separators=(",", ":"))
        if self._sid:
            params["sid"] = self._sid
        params.update(extra)
        params["sign"] = sign_params(params, self._sign_key)
        return urllib.parse.urlencode(params)

    async def _call(
        self,
        action: str,
        version: str,
        post: Mapping[str, Any] | None = None,
        **extra: str,
    ) -> Any:
        """Send one signed request and return its result.

        Raises CloudConnectionError for transport problems and CloudError when
        the cloud answers success=false.
        """
        query = self._build_query(action, version, post, extra)
        # encoded=True keeps the query byte-identical to what was signed.
        url = URL(f"https://{self._host}/api.json?{query}", encoded=True)
        _LOGGER.debug("Gemstone cloud request %s to %s", action, self._host)
        try:
            async with self._session.post(
                url, timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT)
            ) as response:
                if response.status >= 400:
                    raise CloudConnectionError(
                        "http_error", f"HTTP status {response.status}"
                    )
                raw = await response.read()
        except CloudConnectionError:
            raise
        except TimeoutError:
            raise CloudConnectionError("timeout", "The request timed out") from None
        except aiohttp.ClientError as err:
            # The aiohttp message can contain the request URL (with the session
            # id), so only the error type is kept and the chain is dropped.
            raise CloudConnectionError("connection", type(err).__name__) from None
        try:
            body = json.loads(raw)
        except ValueError:
            raise CloudConnectionError(
                "invalid_json", "The cloud did not answer with JSON"
            ) from None
        if not isinstance(body, dict):
            raise CloudConnectionError(
                "invalid_json", "The cloud answered with an unexpected document"
            )
        if not body.get("success"):
            raise CloudError(
                str(body.get("errorCode", "UNKNOWN")), str(body.get("errorMsg", ""))
            )
        return body.get("result")

    async def _login_call(self, action: str, post: Mapping[str, Any]) -> dict[str, Any]:
        """Run one of the two login calls; a cloud error means the login was rejected."""
        try:
            result = await self._call(action, "1.0", post)
        except CloudConnectionError:
            raise
        except CloudError as err:
            raise CloudAuthError(err.code, err.message) from None
        if not isinstance(result, dict):
            raise CloudError("invalid_response", f"No result from {action}")
        return result

    async def login(self, email: str, password: str, country_code: str = "1") -> None:
        """Sign in. Afterwards requests carry the session id."""
        self._sid = None
        token = await self._login_call(
            "tuya.m.user.email.token.create",
            {"countryCode": country_code, "email": email},
        )
        try:
            passwd = encrypt_password(password, token["publicKey"], token["exponent"])
            login_token = token["token"]
        except (KeyError, TypeError, ValueError):
            raise CloudError(
                "invalid_response", "The login token reply is incomplete"
            ) from None
        result = await self._login_call(
            "tuya.m.user.email.password.login",
            {
                "countryCode": country_code,
                "email": email,
                "passwd": passwd,
                "token": login_token,
                "ifencrypt": 1,
                "options": '{"group": 1}',
            },
        )
        sid = result.get("sid")
        if not sid or not isinstance(sid, str):
            raise CloudError("invalid_response", "The login reply has no session")
        self._sid = sid
        # The account may live in another region; follow the API host it names.
        domain = result.get("domain")
        mobile_url = domain.get("mobileApiUrl") if isinstance(domain, dict) else None
        if mobile_url:
            host = _allowed_api_host(mobile_url)
            if host is not None:
                self._host = host
            else:
                _LOGGER.warning(
                    "Ignoring the API host the Gemstone cloud named after login: "
                    "not an https Tuya host"
                )

    async def devices(self) -> list[CloudDevice]:
        """Return every device in every home of the account, each once."""
        if not self._sid:
            raise CloudError("not_logged_in", "Sign in first")
        homes = await self._call("tuya.m.location.list", "2.1") or []
        if not isinstance(homes, list):
            raise CloudError("invalid_response", "The home list is not a list")
        found: dict[str, CloudDevice] = {}
        for home in homes:
            if not isinstance(home, dict):
                continue
            gid = str(home.get("groupId") or home.get("gid") or home.get("id"))
            records = (
                await self._call("tuya.m.my.group.device.list", "1.0", gid=gid) or []
            )
            if not isinstance(records, list):
                raise CloudError("invalid_response", "The device list is not a list")
            home_name = str(home.get("name") or "")
            for record in records:
                device = _parse_device(record, home_name)
                if device is not None and device.device_id not in found:
                    found[device.device_id] = device
        return list(found.values())


def _parse_device(record: Any, home: str) -> CloudDevice | None:
    """Build a CloudDevice from a device record, or None if it has no id or key."""
    if not isinstance(record, dict):
        return None
    device_id = record.get("devId")
    local_key = record.get("localKey")
    if not device_id or not local_key:
        # Sub-devices and some cloud-only devices carry no local key.
        return None
    return CloudDevice(
        device_id=str(device_id),
        name=str(record.get("name") or device_id),
        local_key=str(local_key),
        product_id=str(record.get("productId") or ""),
        home=home,
    )
