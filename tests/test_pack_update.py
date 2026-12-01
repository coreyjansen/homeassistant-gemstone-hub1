"""Tests for the pattern pack download (button, action, library swap, files).

Every HTTP request goes to aioclient_mock; nothing reaches the network. A
request without a registered mock fails the test, so "not fetched" is checked
both by the absence of a mock and by the recorded calls.
"""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("pytest_homeassistant_custom_component")

import aiohttp
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import ATTR_ENTITY_ID, CONF_HOST
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)
from yarl import URL

from custom_components.gemstone_hub1.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.gemstone_hub1.library import PatternLibrary
from custom_components.gemstone_hub1.packs import INDEX_URL, parse_pack
from custom_components.gemstone_hub1.protocol import Pattern

from .conftest import LOCAL_KEY, FakeHub

DOMAIN = "gemstone_hub1"
LIGHT = "light.backyard"
FOLDER = "select.backyard_library_folder"
PATTERN = "select.backyard_library_pattern"
BUTTON = "button.backyard_update_pattern_library"

FIXTURE = Path(__file__).parent / "fixtures" / "58Halloween-2026.dat"
SITE = "https://www.gemstonelights.com"
# Pack A goes through the site's /track/ redirect, pack B is a direct link.
TRACK_A = f"{SITE}/track/?url=pack-a"
FILE_A = f"{SITE}/wp-content/uploads/90Test-Pack-A.dat"
FILE_B = f"{SITE}/wp-content/uploads/91Test-Pack-B.dat"
FILE_C = f"{SITE}/wp-content/uploads/92Test-Pack-C.dat"
FOLDER_A = "Test-Pack-A"
FOLDER_B = "Test-Pack-B"
FOLDER_C = "Test-Pack-C"
EXPECTED_HEADERS = {"User-Agent": "Mozilla/5.0"}


def _file(filename: str, url: str) -> dict[str, Any]:
    return {"text": filename, "file_": {"filename": filename, "url": url}}


def _index(*files: dict[str, Any]) -> list[dict[str, Any]]:
    return [{"category_name": "Tests", "files": list(files)}]


INDEX = _index(
    _file("90Test-Pack-A.dat", TRACK_A),
    _file("91Test-Pack-B.dat", FILE_B),
)


@pytest.fixture
def pack_bytes() -> bytes:
    """A real pack file from the vendor's site."""
    return FIXTURE.read_bytes()


@pytest.fixture
def pack_rows(pack_bytes: bytes) -> int:
    """How many patterns one copy of the fixture pack holds."""
    return len(parse_pack(pack_bytes, "x"))


@pytest.fixture
async def hub(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    fake_hub: FakeHub,
    config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    tmp_path: Path,
) -> MockConfigEntry:
    """Set up one hub with the config folder in tmp_path."""
    hass.config.config_dir = str(tmp_path)
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    fake_hub.writes.clear()
    return config_entry


def _mock_site(aioclient_mock: AiohttpClientMocker, pack_bytes: bytes) -> None:
    """Index plus packs A (via a redirect) and B."""
    aioclient_mock.get(INDEX_URL, json=INDEX)
    aioclient_mock.get(TRACK_A, status=302, headers={"Location": FILE_A})
    aioclient_mock.get(FILE_A, content=pack_bytes)
    aioclient_mock.get(FILE_B, content=pack_bytes)


async def _update(hass: HomeAssistant) -> dict[str, Any]:
    response = await hass.services.async_call(
        DOMAIN, "update_library", {}, blocking=True, return_response=True
    )
    await hass.async_block_till_done()
    return response


async def _press(hass: HomeAssistant) -> None:
    await hass.services.async_call(
        "button", "press", {ATTR_ENTITY_ID: BUTTON}, blocking=True
    )
    await hass.async_block_till_done()


def _downloaded(tmp_path: Path) -> Path:
    return tmp_path / "gemstone_hub1" / "downloaded_packs.json"


def _assert_only_site(aioclient_mock: AiohttpClientMocker) -> None:
    """Every request went to the vendor site over https with the generic headers."""
    for method, url, data, headers in aioclient_mock.mock_calls:
        assert method.upper() == "GET"
        assert url.scheme == "https"
        assert url.host == "www.gemstonelights.com"
        assert data is None
        assert headers == EXPECTED_HEADERS


async def test_update_via_action(
    hass: HomeAssistant,
    hub: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    fake_hub: FakeHub,
    pack_bytes: bytes,
    pack_rows: int,
    tmp_path: Path,
) -> None:
    """The action downloads both packs, saves them and grows the library."""
    _mock_site(aioclient_mock, pack_bytes)
    coordinator = hub.runtime_data
    before = len(coordinator.library)
    assert FOLDER_A not in coordinator.library.folders

    response = await _update(hass)

    library = coordinator.library
    assert response == {
        "packs": 2,
        "patterns": 2 * pack_rows,
        "failed": [],
        "library_patterns": len(library),
    }
    assert len(library) == before + 2 * pack_rows
    assert library.names(FOLDER_A) == library.names(FOLDER_B)
    assert len(library.names(FOLDER_A)) == pack_rows

    # Exactly index, redirect, pack A, pack B, all to the vendor site.
    assert [str(url) for _, url, _, _ in aioclient_mock.mock_calls[:1]] == [INDEX_URL]
    assert sorted(str(url) for _, url, _, _ in aioclient_mock.mock_calls[1:]) == (
        sorted([TRACK_A, FILE_A, FILE_B])
    )
    _assert_only_site(aioclient_mock)

    saved = json.loads(_downloaded(tmp_path).read_text(encoding="utf-8"))
    assert saved["version"] == 1
    assert saved["packs"] == 2
    assert saved["patterns"] == 2 * pack_rows
    assert isinstance(saved["fetched_at"], str)
    assert len(saved["entries"]) == 2 * pack_rows
    assert saved["entries"][0]["folder"] == FOLDER_A
    assert saved["entries"][-1]["folder"] == FOLDER_B

    # The selects offer the new folder at once, without a reload.
    folders = hass.states.get(FOLDER).attributes["options"]
    assert FOLDER_A in folders
    assert FOLDER_B in folders
    await hass.services.async_call(
        "select",
        "select_option",
        {ATTR_ENTITY_ID: FOLDER, "option": FOLDER_A},
        blocking=True,
    )
    await hass.async_block_till_done()
    assert hass.states.get(PATTERN).attributes["options"] == library.names(FOLDER_A)
    assert fake_hub.writes == []

    diag = await async_get_config_entry_diagnostics(hass, hub)
    assert diag["downloaded_packs"] == {
        "fetched_at": saved["fetched_at"],
        "packs": 2,
        "patterns": 2 * pack_rows,
        "failed": [],
    }
    assert diag["library"]["patterns"] == len(library)


async def test_update_via_button_reaches_every_hub(
    hass: HomeAssistant,
    hub: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    fake_hub: FakeHub,
    pack_bytes: bytes,
    tmp_path: Path,
) -> None:
    """One press updates every loaded hub; the running pattern is left alone."""
    second = MockConfigEntry(
        domain=DOMAIN,
        title="Front",
        unique_id="ebsecond00000000000000",
        data={
            CONF_HOST: "192.0.2.99",
            "device_id": "ebsecond00000000000000",
            "local_key": LOCAL_KEY,
        },
    )
    second.add_to_hass(hass)
    assert await hass.config_entries.async_setup(second.entry_id)
    await hass.async_block_till_done()

    coordinator = hub.runtime_data
    folder = coordinator.library.folders[2]
    item = coordinator.library.get(folder, coordinator.library.names(folder)[0])
    await coordinator.async_play_library(item)
    coordinator.set_selected_folder(folder)
    await hass.async_block_till_done()
    active = coordinator.active
    fake_hub.writes.clear()

    _mock_site(aioclient_mock, pack_bytes)
    await _press(hass)

    assert _downloaded(tmp_path).is_file()
    for entry in (hub, second):
        assert FOLDER_A in entry.runtime_data.library.folders
    assert (
        FOLDER_B in hass.states.get("select.front_library_folder").attributes["options"]
    )
    # Nothing was sent to the lights and the playing pattern is unchanged.
    assert fake_hub.writes == []
    assert coordinator.active is active
    assert coordinator.selected_folder == folder
    assert hass.states.get(LIGHT).attributes["pattern"] == item.label
    assert hass.states.get(PATTERN).state == item.name
    _assert_only_site(aioclient_mock)


async def test_failed_packs_are_skipped_and_reported(
    hass: HomeAssistant,
    hub: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    pack_bytes: bytes,
    pack_rows: int,
    tmp_path: Path,
) -> None:
    """A 404 pack and a malformed pack are skipped; the good one is applied."""
    aioclient_mock.get(
        INDEX_URL,
        json=_index(
            _file("90Test-Pack-A.dat", FILE_A),
            _file("91Test-Pack-B.dat", FILE_B),
            _file("92Test-Pack-C.dat", FILE_C),
        ),
    )
    aioclient_mock.get(FILE_A, status=404, text="not found")
    aioclient_mock.get(FILE_B, content=pack_bytes)
    aioclient_mock.get(FILE_C, text="<html>this is not a pack</html>")

    response = await _update(hass)

    assert response["packs"] == 1
    assert response["patterns"] == pack_rows
    assert response["failed"] == [FOLDER_A, FOLDER_C]
    library = hub.runtime_data.library
    assert FOLDER_B in library.folders
    assert FOLDER_A not in library.folders
    assert FOLDER_C not in library.folders
    saved = json.loads(_downloaded(tmp_path).read_text(encoding="utf-8"))
    assert saved["packs"] == 1
    assert {row["folder"] for row in saved["entries"]} == {FOLDER_B}

    diag = await async_get_config_entry_diagnostics(hass, hub)
    assert diag["downloaded_packs"]["failed"] == [FOLDER_A, FOLDER_C]


def _previous_download(tmp_path: Path) -> str:
    """Write an earlier downloaded_packs.json and return its text."""
    folder = tmp_path / "gemstone_hub1"
    folder.mkdir(parents=True, exist_ok=True)
    text = json.dumps(
        {
            "version": 1,
            "fetched_at": "2026-01-01T00:00:00+00:00",
            "packs": 1,
            "patterns": 1,
            "entries": [
                {
                    "folder": "Old-Pack",
                    "name": "Old",
                    "dp101": Pattern(colors=((1, 1, 1, 1),)).encode(),
                }
            ],
        }
    )
    _downloaded(tmp_path).write_text(text, encoding="utf-8")
    return text


@pytest.mark.parametrize(
    ("index_mock", "translation_key"),
    [
        ({"status": 500}, "pack_index_unreachable"),
        ({"exc": aiohttp.ClientConnectionError("boom")}, "pack_index_unreachable"),
        ({"exc": TimeoutError()}, "pack_index_unreachable"),
        ({"text": "{not json"}, "pack_index_invalid"),
        ({"json": {"files": []}}, "pack_index_invalid"),
        ({"json": []}, "pack_index_invalid"),
        (
            {"status": 302, "headers": {"Location": "https://evil.example.com/i"}},
            "pack_index_unreachable",
        ),
    ],
)
async def test_index_failure_changes_nothing(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    fake_hub: FakeHub,
    config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    tmp_path: Path,
    index_mock: dict[str, Any],
    translation_key: str,
) -> None:
    """Index problems raise a translated error; the file and library stay."""
    hass.config.config_dir = str(tmp_path)
    previous = _previous_download(tmp_path)
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    library = config_entry.runtime_data.library
    assert "Old-Pack" in library.folders

    aioclient_mock.get(INDEX_URL, **index_mock)
    with pytest.raises(HomeAssistantError) as err:
        await _update(hass)
    assert err.value.translation_key == translation_key

    assert config_entry.runtime_data.library is library
    assert _downloaded(tmp_path).read_text(encoding="utf-8") == previous
    # Only the index was requested; a redirect elsewhere was not followed.
    assert [str(url) for _, url, _, _ in aioclient_mock.mock_calls] == [INDEX_URL]


async def test_all_packs_failing_changes_nothing(
    hass: HomeAssistant,
    hub: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    tmp_path: Path,
) -> None:
    """With no usable pack nothing is written and an error is raised."""
    aioclient_mock.get(INDEX_URL, json=_index(_file("91Test-Pack-B.dat", FILE_B)))
    aioclient_mock.get(FILE_B, status=404)
    library = hub.runtime_data.library
    with pytest.raises(HomeAssistantError) as err:
        await _update(hass)
    assert err.value.translation_key == "no_packs_downloaded"
    assert not _downloaded(tmp_path).exists()
    assert hub.runtime_data.library is library


async def test_disallowed_urls_in_index_are_not_fetched(
    hass: HomeAssistant,
    hub: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    pack_bytes: bytes,
) -> None:
    """Pack URLs off the vendor site, or not https, are never requested."""
    aioclient_mock.get(
        INDEX_URL,
        json=_index(
            _file("80Evil-One.dat", "https://evil.example.com/80Evil-One.dat"),
            _file("81Evil-Two.dat", "http://www.gemstonelights.com/81Evil-Two.dat"),
            _file("82Evil-Three.dat", "https://gemstonelights.com.evil.example/x.dat"),
            _file("91Test-Pack-B.dat", FILE_B),
        ),
    )
    aioclient_mock.get(FILE_B, content=pack_bytes)

    response = await _update(hass)

    assert response["packs"] == 1
    assert [str(url) for _, url, _, _ in aioclient_mock.mock_calls] == [
        INDEX_URL,
        FILE_B,
    ]
    assert "Evil-One" not in hub.runtime_data.library.folders


@pytest.mark.parametrize(
    "target",
    [
        "https://evil.example.com/90Test-Pack-A.dat",
        "http://www.gemstonelights.com/wp-content/uploads/90Test-Pack-A.dat",
        "https://www.gemstonelights.com:8443/90Test-Pack-A.dat",
    ],
)
async def test_disallowed_redirect_is_not_followed(
    hass: HomeAssistant,
    hub: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    pack_bytes: bytes,
    target: str,
) -> None:
    """A redirect off the vendor site fails that pack without requesting it."""
    aioclient_mock.get(INDEX_URL, json=INDEX)
    aioclient_mock.get(TRACK_A, status=302, headers={"Location": target})
    aioclient_mock.get(FILE_B, content=pack_bytes)

    response = await _update(hass)

    assert response["failed"] == [FOLDER_A]
    assert response["packs"] == 1
    requested = {str(url) for _, url, _, _ in aioclient_mock.mock_calls}
    assert requested == {INDEX_URL, TRACK_A, FILE_B}
    assert target not in requested


async def test_relative_redirect_is_followed(
    hass: HomeAssistant,
    hub: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    pack_bytes: bytes,
) -> None:
    """A same-site relative Location is resolved against the request URL."""
    aioclient_mock.get(INDEX_URL, json=_index(_file("90Test-Pack-A.dat", TRACK_A)))
    aioclient_mock.get(
        TRACK_A,
        status=302,
        headers={"Location": "/wp-content/uploads/90Test-Pack-A.dat"},
    )
    aioclient_mock.get(FILE_A, content=pack_bytes)
    response = await _update(hass)
    assert response["failed"] == []
    assert FOLDER_A in hub.runtime_data.library.folders


async def test_redirect_loop_fails_the_pack(
    hass: HomeAssistant,
    hub: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    pack_bytes: bytes,
) -> None:
    """A pack that keeps redirecting is given up after a few hops."""
    aioclient_mock.get(INDEX_URL, json=INDEX)
    aioclient_mock.get(TRACK_A, status=302, headers={"Location": TRACK_A})
    aioclient_mock.get(FILE_B, content=pack_bytes)
    response = await _update(hass)
    assert response["failed"] == [FOLDER_A]
    track_calls = [u for _, u, _, _ in aioclient_mock.mock_calls if u.path == "/track/"]
    assert len(track_calls) == 6


async def test_oversize_body_is_refused(
    hass: HomeAssistant,
    hub: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    pack_bytes: bytes,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A body past the size cap fails that pack while it is being read."""
    # Lower the cap below the fixture's size so only the reader can refuse it
    # (parse_pack keeps its own, larger limit).
    monkeypatch.setattr(
        "custom_components.gemstone_hub1.pack_update.MAX_PACK_BYTES",
        len(pack_bytes) - 1,
    )
    aioclient_mock.get(INDEX_URL, json=INDEX)
    aioclient_mock.get(TRACK_A, status=302, headers={"Location": FILE_A})
    aioclient_mock.get(FILE_A, content=pack_bytes)
    # Pack B: the first ten records only, well under the lowered cap.
    aioclient_mock.get(FILE_B, content=b" ".join(pack_bytes.split()[: 65 * 10]))

    response = await _update(hass)

    assert response["failed"] == [FOLDER_A]
    assert response["packs"] == 1


async def test_huge_body_is_refused(
    hass: HomeAssistant,
    hub: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    pack_bytes: bytes,
) -> None:
    """A pack over MAX_PACK_BYTES (1 MB) is refused."""
    aioclient_mock.get(INDEX_URL, json=INDEX)
    aioclient_mock.get(TRACK_A, status=302, headers={"Location": FILE_A})
    aioclient_mock.get(FILE_A, content=b"00 " * 400_000)
    aioclient_mock.get(FILE_B, content=pack_bytes)
    response = await _update(hass)
    assert response["failed"] == [FOLDER_A]


async def test_concurrent_update_is_refused(
    hass: HomeAssistant,
    hub: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    pack_bytes: bytes,
) -> None:
    """A second press while a download runs raises; the first one completes."""
    release = asyncio.Event()
    started = asyncio.Event()

    async def slow_index(method: str, url: URL, data: Any) -> AiohttpClientMockResponse:
        started.set()
        await release.wait()
        return AiohttpClientMockResponse(method, URL(INDEX_URL), json=INDEX)

    aioclient_mock.get(INDEX_URL, side_effect=slow_index)
    aioclient_mock.get(TRACK_A, status=302, headers={"Location": FILE_A})
    aioclient_mock.get(FILE_A, content=pack_bytes)
    aioclient_mock.get(FILE_B, content=pack_bytes)

    first = hass.async_create_task(
        hass.services.async_call(
            "button", "press", {ATTR_ENTITY_ID: BUTTON}, blocking=True
        )
    )
    await started.wait()
    with pytest.raises(HomeAssistantError) as err:
        await _update(hass)
    assert err.value.translation_key == "update_in_progress"
    with pytest.raises(HomeAssistantError):
        await _press(hass)

    release.set()
    await first
    await hass.async_block_till_done()
    assert FOLDER_A in hub.runtime_data.library.folders
    index_calls = [u for _, u, _, _ in aioclient_mock.mock_calls if str(u) == INDEX_URL]
    assert len(index_calls) == 1


def _write(folder: Path, name: str, data: object) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    text = data if isinstance(data, str) else json.dumps(data)
    (folder / name).write_text(text, encoding="utf-8")


async def test_downloaded_file_loaded_and_user_file_wins(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    fake_hub: FakeHub,
    config_entry: MockConfigEntry,
    tmp_path: Path,
) -> None:
    """Setup merges bundled, then downloaded, then the user file."""
    hass.config.config_dir = str(tmp_path)
    folder = tmp_path / "gemstone_hub1"
    downloaded_a = Pattern(colors=((1, 0, 0, 0),), animation=3).encode()
    downloaded_b = Pattern(colors=((2, 0, 0, 0),), animation=4).encode()
    user_a = Pattern(colors=((3, 0, 0, 0),), animation=5).encode()
    _write(
        folder,
        "downloaded_packs.json",
        {
            "version": 1,
            "fetched_at": "2026-11-30T12:00:00+00:00",
            "packs": 1,
            "patterns": 2,
            "entries": [
                {"folder": "DL-Pack", "name": "A", "dp101": downloaded_a},
                {"folder": "DL-Pack", "name": "B", "dp101": downloaded_b},
            ],
        },
    )
    _write(
        folder,
        "patterns.json",
        [{"folder": "DL-Pack", "name": "A", "dp101": user_a}],
    )
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    library = config_entry.runtime_data.library
    bundled = await hass.async_add_executor_job(PatternLibrary.load)
    assert len(library) == len(bundled) + 2
    assert library.get("DL-Pack", "A").pattern.encode() == user_a
    assert library.get("DL-Pack", "B").pattern.encode() == downloaded_b

    diag = await async_get_config_entry_diagnostics(hass, config_entry)
    assert diag["downloaded_packs"] == {
        "fetched_at": "2026-11-30T12:00:00+00:00",
        "packs": 1,
        "patterns": 2,
        "failed": None,
    }


@pytest.mark.parametrize(
    "content",
    [
        "{not json",
        [],
        {"version": 2, "entries": []},
        {"version": 1, "entries": {"folder": "x"}},
    ],
)
async def test_corrupt_downloaded_file_is_ignored(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    fake_hub: FakeHub,
    config_entry: MockConfigEntry,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    content: object,
) -> None:
    """A broken downloaded file logs a warning; the user file still loads."""
    hass.config.config_dir = str(tmp_path)
    folder = tmp_path / "gemstone_hub1"
    _write(folder, "downloaded_packs.json", content)
    user = Pattern(colors=((3, 0, 0, 0),), animation=5).encode()
    _write(folder, "patterns.json", [{"folder": "Mine", "name": "A", "dp101": user}])
    config_entry.add_to_hass(hass)
    with caplog.at_level(logging.WARNING):
        assert await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()
    assert config_entry.state is ConfigEntryState.LOADED
    assert "Ignoring the pattern file" in caplog.text
    assert "downloaded_packs.json" in caplog.text
    library = config_entry.runtime_data.library
    assert library.get("Mine", "A") is not None
    diag = await async_get_config_entry_diagnostics(hass, config_entry)
    assert diag["downloaded_packs"] is None


async def test_set_library_fixes_a_vanished_folder(
    hass: HomeAssistant, hub: MockConfigEntry
) -> None:
    """When the browsed folder is gone, the first folder is selected."""
    coordinator = hub.runtime_data
    coordinator.set_selected_folder("Nowhere")
    blob = Pattern(colors=((1, 2, 3, 4),)).encode()
    small = PatternLibrary.from_entries(
        [
            {"folder": "Zed", "name": "One", "dp101": blob},
            {"folder": "Alpha", "name": "Two", "dp101": blob},
        ]
    )
    coordinator.set_library(small)
    await hass.async_block_till_done()
    assert coordinator.selected_folder == "Alpha"
    assert hass.states.get(FOLDER).attributes["options"] == ["Alpha", "Zed"]
    assert hass.states.get(FOLDER).state == "Alpha"
    assert hass.states.get(PATTERN).attributes["options"] == ["Two"]
