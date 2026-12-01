"""Tests for custom_components/gemstone_hub1/packs.py (no Home Assistant needed)."""

from __future__ import annotations

import base64
import copy
import importlib
import json
import sys
from pathlib import Path
from typing import Any

import pytest

# Make tests/_pure.py importable whatever pytest's rootdir or import mode.
sys.path.insert(0, str(Path(__file__).resolve().parent))

import _pure
from _pure import ROOT_PATTERNS_JSON, library, protocol

# _pure registers the synthetic package; load packs through it the same way.
packs = importlib.import_module(f"{_pure.PACKAGE_NAME}.packs")

Pattern = protocol.Pattern
PatternLibrary = library.PatternLibrary
PackInfo = packs.PackInfo
parse_index = packs.parse_index
parse_pack = packs.parse_pack
split_filename = packs.split_filename
is_allowed_url = packs.is_allowed_url

FIXTURES = Path(__file__).resolve().parent / "fixtures"
PACK_FILE = FIXTURES / "58Halloween-2026.dat"
INDEX_FILE = FIXTURES / "pack_index.json"

GOOD_URL = "https://www.gemstonelights.com/track/?url=x.dat"

BOM = "\N{ZERO WIDTH NO-BREAK SPACE}"
REPLACEMENT = "\N{REPLACEMENT CHARACTER}"
CAFE = "Caf\N{LATIN SMALL LETTER E WITH ACUTE}"
ARABIC_12 = "\N{ARABIC-INDIC DIGIT ONE}\N{ARABIC-INDIC DIGIT TWO}"
DOTLESS_I = "\N{LATIN SMALL LETTER DOTLESS I}"


def _clean(text: str) -> str:
    return text.replace("\x00", "").strip()


def _record(
    name: bytes = b"Test",
    *,
    background: tuple[int, int, int, int] = (1, 2, 3, 4),
    animation: int = 5,
    direction: int = 1,
    speed: int = 128,
    brightness: int = 255,
    marker: int = 0x03,
    count: int | None = None,
    colors: tuple[tuple[int, int, int, int], ...] = ((255, 0, 0, 0),),
) -> bytes:
    """Build one 65-byte pack record."""
    head = name.ljust(15, b"\x00")[:15]
    slots = b"".join(bytes(c) for c in colors).ljust(40, b"\x00")[:40]
    body = bytes(
        [
            *background,
            animation,
            direction,
            speed,
            brightness,
            marker,
            len(colors) if count is None else count,
        ]
    )
    record = head + body + slots
    assert len(record) == packs.RECORD_SIZE
    return record


def _hex(data: bytes, sep: str = " ") -> str:
    return sep.join(f"{b:02x}" for b in data)


def _file(
    filename: str, *, text: str | None = None, url: str = GOOD_URL, size: Any = 100
) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "file_": {
            "title": filename.removesuffix(".dat"),
            "filename": filename,
            "filesize": size,
            "url": url,
            "link": "https://www.gemstonelights.com/download/x/",
        }
    }
    if text is not None:
        entry["text"] = text
    return entry


def _index(*files: dict[str, Any], category: str = "Cat") -> list[dict[str, Any]]:
    return [{"category_name": category, "files": list(files)}]


# --- the real pack fixture -----------------------------------------------------


def test_fixture_pack_matches_repo_library() -> None:
    rows = parse_pack(PACK_FILE.read_text(encoding="ascii"), "Halloween-2026")
    assert len(rows) == 31
    assert all(set(row) == {"folder", "name", "dp101"} for row in rows)
    assert all(row["folder"] == "Halloween-2026" for row in rows)

    repo = json.loads(ROOT_PATTERNS_JSON.read_text(encoding="utf-8"))
    expected = [
        (_clean(r["name"]), r["dp101"])
        for r in repo
        if _clean(r["folder"]) == "Halloween-2026"
    ]
    assert len(expected) == 31
    assert {(row["name"], row["dp101"]) for row in rows} == set(expected)


def test_fixture_pack_loads_into_library() -> None:
    rows = parse_pack(PACK_FILE.read_bytes(), "Halloween-2026")
    lib = PatternLibrary.from_entries(rows)
    assert lib.skipped == 0
    assert lib.folders == ["Halloween-2026"]
    assert len(lib) + lib.duplicates_dropped == 31
    assert lib.names("Halloween-2026")[0] == rows[0]["name"]


def test_fixture_pack_first_record() -> None:
    first = parse_pack(PACK_FILE.read_bytes(), "Halloween-2026")[0]
    assert first["name"] == "Motionless Hall"
    pattern = Pattern.decode(first["dp101"])
    assert pattern.speed == 0x80
    assert pattern.brightness == 0xFF
    assert len(pattern.colors) == 4


# --- parse_pack on synthetic data ----------------------------------------------


def test_parse_pack_fields() -> None:
    record = _record(
        b"Sunset",
        background=(9, 8, 7, 6),
        animation=12,
        direction=2,
        speed=40,
        brightness=200,
        colors=((1, 2, 3, 4), (5, 6, 7, 8), (9, 10, 11, 12)),
    )
    rows = parse_pack(_hex(record), "F")
    assert rows == [
        {
            "folder": "F",
            "name": "Sunset",
            "dp101": Pattern(
                colors=((1, 2, 3, 4), (5, 6, 7, 8), (9, 10, 11, 12)),
                animation=12,
                direction=2,
                speed=40,
                brightness=200,
                background=(9, 8, 7, 6),
            ).encode(),
        }
    ]
    blob = base64.b64decode(rows[0]["dp101"])
    assert blob[12] == 3
    assert len(blob) == 13 + 12


def test_parse_pack_keeps_file_order_and_ignores_marker() -> None:
    text = _hex(_record(b"B", marker=0x00) + _record(b"A", marker=0x7F))
    assert [row["name"] for row in parse_pack(text, "F")] == ["B", "A"]


def test_parse_pack_ten_colours() -> None:
    colors = tuple((i, i, i, i) for i in range(10))
    rows = parse_pack(_hex(_record(colors=colors)), "F")
    assert Pattern.decode(rows[0]["dp101"]).colors == colors


def test_parse_pack_ignores_trailing_partial_record() -> None:
    data = _record(b"One") + _record(b"Two")[:30]
    assert [row["name"] for row in parse_pack(_hex(data), "F")] == ["One"]


def test_parse_pack_only_partial_record_is_error() -> None:
    with pytest.raises(ValueError, match="no valid"):
        parse_pack(_hex(_record()[:64]), "F")


@pytest.mark.parametrize("count", [0, 11, 255])
def test_parse_pack_skips_bad_colour_count(count: int) -> None:
    text = _hex(_record(b"Bad", count=count) + _record(b"Good"))
    assert [row["name"] for row in parse_pack(text, "F")] == ["Good"]


def test_parse_pack_skips_empty_name() -> None:
    data = _record(b"") + _record(b"  \x00 ") + _record(b"\x00Ok\x00 ")
    assert [row["name"] for row in parse_pack(_hex(data), "F")] == ["Ok"]


def test_parse_pack_name_decoding() -> None:
    data = _record(CAFE.encode()) + _record(b"Bad \xff byte")
    names = [row["name"] for row in parse_pack(_hex(data), "F")]
    assert names == [CAFE, f"Bad {REPLACEMENT} byte"]


def test_parse_pack_all_records_bad_is_error() -> None:
    with pytest.raises(ValueError, match="no valid"):
        parse_pack(_hex(_record(count=0) + _record(b"")), "F")


@pytest.mark.parametrize("text", ["", "   \r\n\t ", b"", BOM, b"\xef\xbb\xbf"])
def test_parse_pack_empty_is_error(text: str | bytes) -> None:
    with pytest.raises(ValueError, match="no valid"):
        parse_pack(text, "F")


@pytest.mark.parametrize(
    "token", ["0", "000", "0g", "zz", "0x", "+1", "-1", ARABIC_12, REPLACEMENT]
)
def test_parse_pack_rejects_bad_token(token: str) -> None:
    text = _hex(_record()) + " " + token
    with pytest.raises(ValueError, match="two hex digits"):
        parse_pack(text, "F")


def test_parse_pack_rejects_glued_tokens() -> None:
    with pytest.raises(ValueError, match="two hex digits"):
        parse_pack(_hex(_record(), sep=""), "F")


def test_parse_pack_non_ascii_bytes_rejected() -> None:
    data = _hex(_record()).encode() + b" \xc3\xa9"
    with pytest.raises(ValueError, match="two hex digits"):
        parse_pack(data, "F")


def test_parse_pack_upper_case_hex() -> None:
    rows = parse_pack(_hex(_record(b"Up")).upper(), "F")
    assert rows[0]["name"] == "Up"


def test_parse_pack_crlf_bom_and_mixed_whitespace() -> None:
    data = _record(b"One") + _record(b"Two")
    tokens = _hex(data).split()
    lines = [" ".join(tokens[i : i + 25]) for i in range(0, len(tokens), 25)]
    crlf = "\r\n".join(lines) + "\r\n"
    expected = parse_pack(_hex(data), "F")
    assert parse_pack(crlf, "F") == expected
    assert parse_pack(BOM + crlf, "F") == expected
    assert parse_pack(b"\xef\xbb\xbf" + crlf.encode("ascii"), "F") == expected
    assert parse_pack("\t\t" + "\n\n  ".join(tokens) + "\r", "F") == expected


def test_parse_pack_bytes_input() -> None:
    data = _record(b"One")
    assert parse_pack(_hex(data).encode("ascii"), "F") == parse_pack(_hex(data), "F")
    assert parse_pack(bytearray(_hex(data).encode("ascii")), "F")[0]["name"] == "One"


def test_parse_pack_oversize() -> None:
    limit = packs.MAX_PACK_BYTES
    with pytest.raises(ValueError, match="too large"):
        parse_pack(" " * (limit + 1), "F")
    with pytest.raises(ValueError, match="too large"):
        parse_pack(b" " * (limit + 1), "F")
    # Exactly at the limit is parsed (and here fails only for having no records).
    with pytest.raises(ValueError, match="no valid"):
        parse_pack(b" " * limit, "F")


def test_parse_pack_rejects_bad_types() -> None:
    with pytest.raises(ValueError, match="str or bytes"):
        parse_pack(None, "F")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="folder"):
        parse_pack(_hex(_record()), "  ")


def test_parse_pack_rows_load_into_library() -> None:
    data = _record(b"Same") + _record(b"Same", speed=1) + _record(b"Other")
    lib = PatternLibrary.from_entries(parse_pack(_hex(data), "Mine"))
    assert lib.skipped == 0
    assert lib.names("Mine") == ["Same", "Same (2)", "Other"]


# --- split_filename ------------------------------------------------------------


@pytest.mark.parametrize(
    ("filename", "expected"),
    [
        ("58Halloween-2026.dat", (58, "Halloween-2026")),
        ("00Christmas-1.dat", (0, "Christmas-1")),
        ("  09NBA.DAT  ", (9, "NBA")),
        ("10Photo Ready.Dat", (10, "Photo Ready")),
        ("99Late.dat", (99, "Late")),
        ("Christmas.dat", (None, "Christmas")),
        ("5Five.dat", (None, "5Five")),
        ("123Abc.dat", (12, "3Abc")),
        ("58.dat", (58, "")),
        ("58 Spaced .dat", (58, "Spaced")),
        ("58NoSuffix", (58, "NoSuffix")),
        ("58Name.dat.txt", (58, "Name.dat.txt")),
        (f"{ARABIC_12}Arabic.dat", (None, f"{ARABIC_12}Arabic")),
        ("pix_10Custom.dat", (None, "pix_10Custom")),
        ("", (None, "")),
    ],
)
def test_split_filename(filename: str, expected: tuple[int | None, str]) -> None:
    assert split_filename(filename) == expected


# --- is_allowed_url ------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "https://www.gemstonelights.com/track/?url=https%3A%2F%2Fx.dat",
        "https://gemstonelights.com/x.dat",
        "https://cdn.eu.gemstonelights.com/x.dat",
        "https://WWW.GemstoneLights.COM/x.dat",
        "HTTPS://www.gemstonelights.com/x.dat",
        "https://www.gemstonelights.com:443/x.dat",
        "https://www.gemstonelights.com",
    ],
)
def test_allowed_urls(url: str) -> None:
    assert is_allowed_url(url) is True


@pytest.mark.parametrize(
    "url",
    [
        "http://www.gemstonelights.com/x.dat",
        "ftp://www.gemstonelights.com/x.dat",
        "//www.gemstonelights.com/x.dat",
        "www.gemstonelights.com/x.dat",
        "https://evilgemstonelights.com/x.dat",
        "https://gemstonelights.com.evil.com/x.dat",
        "https://gemstonelights.co/x.dat",
        "https://www.gemstonelights.com.:443/x.dat",
        "https://gemstonelights.com./x.dat",
        "https://user@www.gemstonelights.com/x.dat",
        "https://user:pw@www.gemstonelights.com/x.dat",
        "https://www.gemstonelights.com@evil.com/x.dat",
        "https://evil.com\\@www.gemstonelights.com/x.dat",
        "https://www.gemstonelights.com:8443/x.dat",
        "https://www.gemstonelights.com:80/x.dat",
        "https://www.gemstonelights.com:99999/x.dat",
        "https://www.gemstonelights.com:abc/x.dat",
        "https://www.gemstonelights.com /x.dat",
        "https://www.gemstonelights.com/x.dat\n",
        "https://www.gemstonelights.com/x\x00.dat",
        f"https://www.gemstonel{DOTLESS_I}ghts.com/x.dat",
        "https://[::1]/x.dat",
        "https:///x.dat",
        "",
        None,
        42,
    ],
)
def test_rejected_urls(url: Any) -> None:
    assert is_allowed_url(url) is False


# --- parse_index -----------------------------------------------------------------


def test_fixture_index() -> None:
    data = json.loads(INDEX_FILE.read_text(encoding="utf-8"))
    assert parse_index(data) == [
        PackInfo(
            category="Holidays",
            title="Halloween 2026",
            filename="58Halloween-2026.dat",
            folder="Halloween-2026",
            icon_id=58,
            url="https://www.gemstonelights.com/track/?url=https%3A%2F%2Fwww.gemstonelights.com%2Fwp-content%2Fuploads%2F2026%2F10%2F58Halloween-2026.dat&file_name=Halloween+2026&category_name=Holidays",
            size=6106,
        ),
        PackInfo(
            category="Holidays",
            title="Easter Eggs",
            filename="57Easter-Eggs.dat",
            folder="Easter-Eggs",
            icon_id=57,
            url="https://www.gemstonelights.com/track/?url=https%3A%2F%2Fwww.gemstonelights.com%2Fwp-content%2Fuploads%2F2026%2F04%2F57Easter-Eggs.dat&file_name=Easter+Eggs&category_name=Holidays",
            size=6894,
        ),
        PackInfo(
            category="Holidays",
            title="Holidays 2025",
            filename="61Holidays-2025.dat",
            folder="Holidays-2025",
            icon_id=61,
            url="https://www.gemstonelights.com/track/?url=https%3A%2F%2Fwww.gemstonelights.com%2Fwp-content%2Fuploads%2F2025%2F12%2F61Holidays-2025.dat&file_name=Holidays+2025&category_name=Holidays",
            size=3940,
        ),
        PackInfo(
            category="Kids",
            title="Minecraft",
            filename="31Minecraft.dat",
            folder="Minecraft",
            icon_id=31,
            url="https://www.gemstonelights.com/track/?url=https%3A%2F%2Fwww.gemstonelights.com%2Fwp-content%2Fuploads%2F2026%2F03%2F31Minecraft.dat&file_name=Minecraft&category_name=Kids",
            size=2560,
        ),
        PackInfo(
            category="Kids",
            title="Disney Colors",
            filename="16Disney.dat",
            folder="Disney",
            icon_id=16,
            url="https://www.gemstonelights.com/track/?url=https%3A%2F%2Fwww.gemstonelights.com%2Fwp-content%2Fuploads%2F2019%2F05%2F16Disney.dat&file_name=Disney+Colors&category_name=Kids",
            size=2955,
        ),
    ]


def test_fixture_index_folder_matches_pack_fixture() -> None:
    data = json.loads(INDEX_FILE.read_text(encoding="utf-8"))
    info = parse_index(data)[0]
    assert info.filename == PACK_FILE.name
    assert parse_pack(PACK_FILE.read_bytes(), info.folder)[0]["folder"] == (
        "Halloween-2026"
    )


def test_index_flat_shape() -> None:
    data = [
        {
            "category_name": " Old ",
            "files": [
                {
                    "title": "Presets ",
                    "filename": "10Old-Pre-Sets.dat",
                    "icon": "x.png",
                    "link": "https://www.gemstonelights.com/download/x/",
                    "url": GOOD_URL,
                }
            ],
        }
    ]
    assert parse_index(data) == [
        PackInfo(
            "Old", "Presets", "10Old-Pre-Sets.dat", "Old-Pre-Sets", 10, GOOD_URL, None
        )
    ]


def test_index_nested_shape_without_text_falls_back_to_folder() -> None:
    (info,) = parse_index(_index(_file("58Halloween-2026.dat")))
    # The nested title "58Halloween-2026" is a slug, not a display name.
    assert info.title == "Halloween-2026"
    assert info.size == 100


def test_index_mixed_fields_prefer_nested() -> None:
    entry = _file("12A.dat", text="A")
    entry["url"] = "https://evil.com/x.dat"
    entry["filename"] = "13B.dat"
    (info,) = parse_index(_index(entry))
    assert (info.filename, info.url) == ("12A.dat", GOOD_URL)

    flat_url = _file("14C.dat", text="C")
    del flat_url["file_"]["url"]
    flat_url["url"] = GOOD_URL
    (info,) = parse_index(_index(flat_url))
    assert info.url == GOOD_URL


@pytest.mark.parametrize(
    ("size", "expected"),
    [(6106, 6106), ("6106", 6106), (0, 0), (-1, None), (True, None), ("1.5", None)],
)
def test_index_size(size: Any, expected: int | None) -> None:
    (info,) = parse_index(_index(_file("12A.dat", size=size)))
    assert info.size == expected


def test_index_no_icon_digits_is_kept() -> None:
    (info,) = parse_index(_index(_file("Plain.dat", text="Plain")))
    assert (info.icon_id, info.folder) == (None, "Plain")


@pytest.mark.parametrize(
    "filename",
    [
        "pix_Custom.dat",
        "PIX_Custom.dat",
        "12pix_Custom.dat",
        "12 pix_Custom.dat",
        "97Late.dat",
        "99Late.dat",
        "58Readme.txt",
        "58Halloween",
        "58.dat",
        ".dat",
        "uploads/58Halloween.dat",
        "..\\58Halloween.dat",
        "",
    ],
)
def test_index_rejected_filenames(filename: str) -> None:
    data = _index(_file(filename), _file("12Good.dat"))
    assert [info.folder for info in parse_index(data)] == ["Good"]


def test_index_icon_96_is_allowed() -> None:
    (info,) = parse_index(_index(_file("96Edge.dat")))
    assert info.icon_id == 96


@pytest.mark.parametrize(
    "url",
    [
        "http://www.gemstonelights.com/x.dat",
        "https://evilgemstonelights.com/x.dat",
        "https://u@www.gemstonelights.com/x.dat",
        "https://www.gemstonelights.com:8080/x.dat",
        None,
        123,
    ],
)
def test_index_rejects_bad_url(url: Any) -> None:
    data = _index(_file("12Bad.dat", url=url), _file("13Good.dat"))
    assert [info.folder for info in parse_index(data)] == ["Good"]


def test_index_duplicate_folder_first_wins() -> None:
    data = [
        {"category_name": "A", "files": [_file("10Same.dat", text="First")]},
        {
            "category_name": "B",
            "files": [_file("20Same.dat", text="Second"), _file("30Other.dat")],
        },
    ]
    infos = parse_index(data)
    assert [(i.category, i.title, i.icon_id) for i in infos] == [
        ("A", "First", 10),
        ("B", "Other", 30),
    ]


def test_index_skips_malformed_entries() -> None:
    good = _file("12Good.dat", text="Good")
    data = [
        "not a category",
        None,
        {"category_name": "No files"},
        {"category_name": "Files not a list", "files": {"a": good}},
        {"files": [_file("13NoCategory.dat")]},
        {
            "category_name": 7,
            "files": [
                None,
                "x",
                {"file_": "not a mapping"},
                {"file_": {"filename": 58, "url": GOOD_URL}},
                {"file_": {"filename": "14NoUrl.dat"}},
                good,
            ],
        },
    ]
    infos = parse_index(data)
    assert [(i.category, i.folder) for i in infos] == [
        ("", "NoCategory"),
        ("", "Good"),
    ]


def test_index_keeps_order() -> None:
    names = ["30C.dat", "10A.dat", "20B.dat"]
    infos = parse_index(_index(*(_file(n) for n in names)))
    assert [i.filename for i in infos] == names


@pytest.mark.parametrize("data", [{}, {"files": []}, "[]", None, 3, ()])
def test_index_non_list_is_error(data: Any) -> None:
    with pytest.raises(ValueError, match="JSON list"):
        parse_index(data)


def test_index_empty_list() -> None:
    assert parse_index([]) == []


def test_parse_index_does_not_mutate_input() -> None:
    data = json.loads(INDEX_FILE.read_text(encoding="utf-8"))
    before = copy.deepcopy(data)
    parse_index(data)
    assert data == before


def test_pack_info_is_frozen() -> None:
    info = PackInfo("C", "T", "10T.dat", "T", 10, GOOD_URL, None)
    with pytest.raises(AttributeError):
        info.title = "x"  # type: ignore[misc]
