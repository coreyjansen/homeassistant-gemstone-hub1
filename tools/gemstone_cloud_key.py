#!/usr/bin/env python3
"""Fetch a Gemstone Hub1's Tuya local key by signing in to the Gemstone account.

No rooted phone needed at run time. This talks to the same Tuya OEM cloud API
the "GM Controller" app uses, signed with the app's own credentials, which live
in gemstone-oem.local.json (git-ignored, see docs/findings.md for how they were
extracted).

Usage:
  python tools/gemstone_cloud_key.py --selftest          # check signing only, no account needed
  python tools/gemstone_cloud_key.py you@example.com     # prompts for the password
  python tools/gemstone_cloud_key.py you@example.com --show-keys
  python tools/gemstone_cloud_key.py you@example.com --save   # update gemstone-hub1.local.json

The password is read with getpass, sent only to the Tuya API (RSA encrypted,
over HTTPS) and never stored or printed. Standard library only.
"""

from __future__ import annotations

import argparse
import getpass
import hashlib
import hmac
import json
import sys
import time
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
OEM_FILE = ROOT / "gemstone-oem.local.json"
HUB_FILE = ROOT / "gemstone-hub1.local.json"

# Parameters that take part in the request signature.
SIGNED = {
    "a", "v", "lat", "lon", "lang", "deviceId", "appVersion", "ttid", "isH5",
    "h5Token", "os", "clientId", "postData", "time", "requestId", "n4h5",
    "sid", "sp", "et", "chKey",
}  # fmt: skip


class ApiError(RuntimeError):
    """The cloud answered with success=false."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code


class GemstoneCloud:
    """Minimal client for the Tuya OEM mobile API as used by GM Controller."""

    def __init__(self, oem: dict[str, str]) -> None:
        self.host = oem["api_host"]
        self.app_key = oem["app_key"]
        self.ch_key = oem["ch_key"]
        # HMAC key: package_certSha256_bmpKey_appSecret
        self.sign_key = "_".join(
            [oem["package"], oem["cert_sha256"], oem["bmp_key"], oem["app_secret"]]
        ).encode()
        self.device_id = uuid.uuid4().hex + uuid.uuid4().hex[:12]
        self.sid: str | None = None

    @staticmethod
    def _post_data_hash(data: str) -> str:
        digest = hashlib.md5(data.encode()).hexdigest()
        return digest[8:16] + digest[0:8] + digest[24:32] + digest[16:24]

    def call(
        self,
        action: str,
        version: str,
        post: dict[str, Any] | None = None,
        **extra: str,
    ) -> Any:
        params: dict[str, str] = {
            "a": action,
            "v": version,
            "clientId": self.app_key,
            "chKey": self.ch_key,
            "deviceId": self.device_id,
            "os": "Android",
            "lang": "en",
            "appVersion": "1.8.10",
            "ttid": "android",
            "requestId": str(uuid.uuid4()),
            "time": str(int(time.time())),
        }
        if post is not None:
            params["postData"] = json.dumps(post, separators=(",", ":"))
        if self.sid:
            params["sid"] = self.sid
        params.update(extra)
        parts = []
        for key in sorted(params):
            if key not in SIGNED or params[key] == "":
                continue
            value = params[key]
            if key == "postData":
                value = self._post_data_hash(value)
            parts.append(f"{key}={value}")
        params["sign"] = hmac.new(
            self.sign_key, "||".join(parts).encode(), hashlib.sha256
        ).hexdigest()
        request = urllib.request.Request(
            f"https://{self.host}/api.json?{urllib.parse.urlencode(params)}",
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=20) as response:
            body = json.loads(response.read())
        if not body.get("success"):
            raise ApiError(
                str(body.get("errorCode", "UNKNOWN")), str(body.get("errorMsg", ""))
            )
        return body.get("result")

    def login(self, email: str, password: str, country_code: str) -> dict[str, Any]:
        token = self.call(
            "tuya.m.user.email.token.create",
            "1.0",
            {"countryCode": country_code, "email": email},
        )
        # The app sends RSA(md5(password)) with the per-login public key.
        digest = hashlib.md5(password.encode()).hexdigest()
        modulus = int(token["publicKey"])
        exponent = int(token["exponent"])
        encrypted = pow(int.from_bytes(digest.encode(), "big"), exponent, modulus)
        result = self.call(
            "tuya.m.user.email.password.login",
            "1.0",
            {
                "countryCode": country_code,
                "email": email,
                "passwd": f"{encrypted:x}",
                "token": token["token"],
                "ifencrypt": 1,
                "options": '{"group": 1}',
            },
        )
        self.sid = result["sid"]
        # The account may live in another region; follow the API host it names.
        domain = result.get("domain") or {}
        mobile_url = domain.get("mobileApiUrl")
        if mobile_url:
            self.host = urllib.parse.urlparse(mobile_url).netloc or self.host
        return result

    def devices(self) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = []
        for home in self.call("tuya.m.location.list", "2.1") or []:
            gid = str(home.get("groupId") or home.get("gid") or home.get("id"))
            for device in self.call("tuya.m.my.group.device.list", "1.0", gid=gid) or []:
                device["_home"] = home.get("name")
                found.append(device)
        return found


def mask(value: str | None) -> str:
    if not value:
        return "<none>"
    return value[:2] + "*" * (len(value) - 4) + value[-2:] if len(value) > 4 else "****"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("email", nargs="?", help="Gemstone account email")
    parser.add_argument("--country-code", default="1", help="phone country code of the account (default 1)")
    parser.add_argument("--selftest", action="store_true", help="only check that request signing is accepted")
    parser.add_argument("--show-keys", action="store_true", help="print local keys in full")
    parser.add_argument("--save", action="store_true", help=f"write the key into {HUB_FILE.name} when the device id matches")
    args = parser.parse_args()

    if not OEM_FILE.exists():
        print(f"Missing {OEM_FILE.name} (app credentials). See docs/findings.md.")
        return 2
    cloud = GemstoneCloud(json.loads(OEM_FILE.read_text(encoding="utf-8")))

    if args.selftest:
        result = cloud.call(
            "tuya.m.user.email.token.create",
            "1.0",
            {"countryCode": "1", "email": "probe@example.com"},
        )
        print("Signing accepted by", cloud.host, "- token fields:", sorted(result))
        return 0

    if not args.email:
        parser.error("email is required unless --selftest is given")
    password = getpass.getpass("Gemstone account password (not echoed): ")
    try:
        cloud.login(args.email, password, args.country_code)
    except ApiError as err:
        print("Login failed:", err)
        return 1
    finally:
        del password
    print("Signed in. API host:", cloud.host)

    try:
        devices = cloud.devices()
    except ApiError as err:
        print("Device list failed:", err)
        return 1
    if not devices:
        print("No devices on this account.")
        return 0

    known = json.loads(HUB_FILE.read_text(encoding="utf-8")) if HUB_FILE.exists() else {}
    for device in devices:
        dev_id = device.get("devId")
        key = device.get("localKey")
        print(f"- {device.get('name')!r} (home {device.get('_home')!r})")
        print(f"    device id : {dev_id if args.show_keys else mask(dev_id)}")
        print(f"    local key : {key if args.show_keys else mask(key)}")
        print(f"    product id: {device.get('productId')}   protocol: {device.get('pv')}   ip (WAN): {device.get('ip')}")
        if known.get("id") == dev_id:
            same = known.get("key") == key
            print(f"    matches {HUB_FILE.name}: device id yes, local key {'yes' if same else 'NO (key has changed)'}")
            if args.save and not same and key:
                known["key"] = key
                HUB_FILE.write_text(json.dumps(known, indent=1), encoding="utf-8")
                print(f"    saved new key to {HUB_FILE.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
