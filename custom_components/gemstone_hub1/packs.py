"""Parse Gemstone Lights pattern packs (the app's Download screen).

Pure Python, no networking: callers fetch the index and the pack files and pass
the decoded JSON or text in.

Index (HTTPS GET INDEX_URL) is a JSON list of categories:
    {"category_name": str, "files": [file, ...]}
where each file carries title, filename, filesize, url and link either directly
on the file object (the vendor app's older flat shape) or under a "file_" key
(the current site), with the display text in "text".

Pack file name: two decimal digits (folder icon id, must be < 97) followed by
the folder name and ".dat", for example "58Halloween-2026.dat". Names starting
"pix_" are per-pixel customs, which are not supported.

Pack file content: ASCII text of whitespace-separated two-digit hex bytes,
grouped into 65-byte records:
    offset 0-14    pattern name, NUL padded
    offset 15-18   background R G B W
    offset 19      animation id
    offset 20      direction
    offset 21      speed
    offset 22      brightness
    offset 23      0x03 marker (the app does not read it)
    offset 24      colour count, 1-10
    offset 25-64   ten R G B W colour slots
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from .protocol import Pattern

INDEX_URL = "https://www.gemstonelights.com/download/?view=json"
ALLOWED_HOST_SUFFIX = "gemstonelights.com"
RECORD_SIZE = 65
MAX_PACK_BYTES = 1_000_000  # refuse to parse larger downloads

# The app rejects icon ids from 97 up.
_MAX_ICON_ID = 96
_CUSTOM_PREFIX = "pix_"
_DAT_SUFFIX = ".dat"

_NAME_LEN = 15
_OFF_BACKGROUND = 15
_OFF_ANIMATION = 19
_OFF_DIRECTION = 20
_OFF_SPEED = 21
_OFF_BRIGHTNESS = 22
_OFF_COUNT = 24
_OFF_COLORS = 25
# A record has room for exactly ten colour slots.
_MAX_RECORD_COLORS = 10

_HTTPS_PORT = 443
_UTF8_BOM = b"\xef\xbb\xbf"
_BOM = "\N{ZERO WIDTH NO-BREAK SPACE}"

_ICON_RE = re.compile(r"([0-9]{2})(.*)", re.DOTALL)
_TOKEN_RE = re.compile(r"[0-9a-fA-F]{2}")
_HOST_RE = re.compile(r"[a-z0-9.-]+")


@dataclass(frozen=True, slots=True)
class PackInfo:
    """One downloadable pattern pack from the index."""

    category: str
    title: str  # display text ("Halloween 2026"), falls back to folder
    filename: str  # "58Halloween-2026.dat"
    folder: str  # "Halloween-2026"
    icon_id: int | None
    url: str
    size: int | None


def split_filename(filename: str) -> tuple[int | None, str]:
    """Split a pack file name into (icon id, folder name).

    "58Halloween-2026.dat" gives (58, "Halloween-2026"). Without two leading
    decimal digits the icon id is None and the whole name is the folder.
    Whitespace and a ".dat" suffix (any case) are stripped.
    """
    name = filename.strip()
    if name.lower().endswith(_DAT_SUFFIX):
        name = name[: -len(_DAT_SUFFIX)].strip()
    match = _ICON_RE.fullmatch(name)
    if match is None:
        return None, name
    return int(match.group(1)), match.group(2).strip()


def is_allowed_url(url: str) -> bool:
    """True for an https URL on gemstonelights.com or one of its subdomains.

    Rejects userinfo, any port other than the default 443, whitespace, control
    characters, backslashes and non-ASCII hosts.
    """
    if not isinstance(url, str) or not url:
        return False
    if any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in url):
        return False
    if "\\" in url:
        return False
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    if parts.scheme != "https" or "@" in parts.netloc:
        return False
    if port is not None and port != _HTTPS_PORT:
        return False
    host = parts.hostname
    if not host or not _HOST_RE.fullmatch(host):
        return False
    return host == ALLOWED_HOST_SUFFIX or host.endswith("." + ALLOWED_HOST_SUFFIX)


def _text(value: Any) -> str | None:
    """Return a stripped non-empty string, else None."""
    if isinstance(value, str):
        value = value.replace("\x00", "").strip()
        if value:
            return value
    return None


def _size(value: Any) -> int | None:
    """Return a non-negative int size (int or digit string), else None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    if isinstance(value, str) and value.strip().isascii() and value.strip().isdigit():
        return int(value.strip())
    return None


def _field(file: Mapping[str, Any], nested: Mapping[str, Any], key: str) -> Any:
    """Look a key up under "file_" first, then on the file object itself."""
    value = nested.get(key)
    if value is None:
        value = file.get(key)
    return value


def _parse_file(category: str, file: Any) -> PackInfo | None:
    """Return the PackInfo for one index file entry, or None to skip it."""
    if not isinstance(file, Mapping):
        return None
    nested = file.get("file_")
    if not isinstance(nested, Mapping):
        nested = {}

    filename = _text(_field(file, nested, "filename"))
    if filename is None or not filename.lower().endswith(_DAT_SUFFIX):
        return None
    # A path in the file name is malformed; callers may use it as a file name.
    if "/" in filename or "\\" in filename:
        return None
    icon_id, folder = split_filename(filename)
    if not folder:
        return None
    if filename.lower().startswith(_CUSTOM_PREFIX) or folder.lower().startswith(
        _CUSTOM_PREFIX
    ):
        return None
    if icon_id is not None and icon_id > _MAX_ICON_ID:
        return None

    url = _field(file, nested, "url")
    if not isinstance(url, str) or not is_allowed_url(url):
        return None

    # "text" is the display name on the current site; in the flat shape it is
    # "title". The nested "file_" title is a WordPress slug like
    # "58Halloween-2026", so it is not used.
    title = _text(file.get("text")) or _text(file.get("title")) or folder
    return PackInfo(
        category=category,
        title=title,
        filename=filename,
        folder=folder,
        icon_id=icon_id,
        url=url,
        size=_size(_field(file, nested, "filesize")),
    )


def parse_index(data: Any) -> list[PackInfo]:
    """Parse the decoded index JSON into packs, in index order.

    Raises ValueError when data is not a list. Malformed categories and files
    are skipped, as are files without a ".dat" name, "pix_" customs, icon ids
    of 97 or more and URLs failing is_allowed_url. A folder that appears more
    than once keeps its first entry.
    """
    if not isinstance(data, list):
        raise ValueError(  # noqa: TRY004
            f"pack index must be a JSON list of categories, got {type(data).__name__}"
        )
    packs: list[PackInfo] = []
    seen: set[str] = set()
    for category in data:
        if not isinstance(category, Mapping):
            continue
        files = category.get("files")
        if not isinstance(files, list):
            continue
        category_name = _text(category.get("category_name")) or ""
        for file in files:
            info = _parse_file(category_name, file)
            if info is None or info.folder in seen:
                continue
            seen.add(info.folder)
            packs.append(info)
    return packs


def _decode_text(text: Any) -> str:
    """Return pack text as str, enforcing MAX_PACK_BYTES and dropping a BOM."""
    if isinstance(text, (bytes, bytearray)):
        if len(text) > MAX_PACK_BYTES:
            raise ValueError(
                f"pack is too large: {len(text)} bytes, limit {MAX_PACK_BYTES}"
            )
        raw = bytes(text)
        if raw.startswith(_UTF8_BOM):
            raw = raw[len(_UTF8_BOM) :]
        return raw.decode("ascii", errors="replace")
    if isinstance(text, str):
        if len(text) > MAX_PACK_BYTES:
            raise ValueError(
                f"pack is too large: {len(text)} characters, limit {MAX_PACK_BYTES}"
            )
        return text.removeprefix(_BOM)
    raise ValueError(f"pack must be str or bytes, got {type(text).__name__}")


def _parse_bytes(text: str) -> bytes:
    """Convert whitespace-separated two-digit hex tokens to bytes."""
    tokens = text.split()
    for index, token in enumerate(tokens):
        if not _TOKEN_RE.fullmatch(token):
            raise ValueError(
                f"pack token {index} is not two hex digits: {token[:20]!r}"
            )
    return bytes(int(token, 16) for token in tokens)


def _parse_record(record: bytes) -> tuple[str, Pattern] | None:
    """Return (name, pattern) for one 65-byte record, or None to skip it."""
    name = (
        record[:_NAME_LEN].decode("utf-8", errors="replace").replace("\x00", "").strip()
    )
    if not name:
        return None
    count = record[_OFF_COUNT]
    if not 1 <= count <= _MAX_RECORD_COLORS:
        return None
    colors = tuple(
        (record[i], record[i + 1], record[i + 2], record[i + 3])
        for i in range(_OFF_COLORS, _OFF_COLORS + 4 * count, 4)
    )
    bg = record[_OFF_BACKGROUND : _OFF_BACKGROUND + 4]
    try:
        pattern = Pattern(
            colors=colors,
            animation=record[_OFF_ANIMATION],
            direction=record[_OFF_DIRECTION],
            speed=record[_OFF_SPEED],
            brightness=record[_OFF_BRIGHTNESS],
            background=(bg[0], bg[1], bg[2], bg[3]),
        )
    except ValueError:
        return None
    return name, pattern


def parse_pack(text: str | bytes, folder: str) -> list[dict[str, str]]:
    """Parse a pack file into {folder, name, dp101} rows, in file order.

    The rows are ready for PatternLibrary.from_entries. Raises ValueError when
    the input is larger than MAX_PACK_BYTES, a token is not exactly two hex
    digits, or no valid record results. A trailing partial record is ignored.
    Records with an empty name, a colour count of 0 or more than 10, or values
    Pattern rejects are skipped.
    """
    if not isinstance(folder, str) or not folder.strip():
        raise ValueError(f"folder must be a non-empty string, got {folder!r}")
    data = _parse_bytes(_decode_text(text))
    rows: list[dict[str, str]] = []
    usable = len(data) - len(data) % RECORD_SIZE
    for start in range(0, usable, RECORD_SIZE):
        parsed = _parse_record(data[start : start + RECORD_SIZE])
        if parsed is None:
            continue
        name, pattern = parsed
        rows.append({"folder": folder, "name": name, "dp101": pattern.encode()})
    if not rows:
        raise ValueError(
            f"pack has no valid {RECORD_SIZE}-byte pattern records "
            f"({len(data)} bytes parsed)"
        )
    return rows
