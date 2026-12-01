"""Tests for custom_components/gemstone_hub1/library.py (no Home Assistant needed)."""

from __future__ import annotations

import collections
import json
import sys
from pathlib import Path

import pytest

# Make tests/_pure.py importable whatever pytest's rootdir or import mode.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from _pure import PATTERNS_JSON, ROOT_PATTERNS_JSON, library, protocol

Pattern = protocol.Pattern
PatternLibrary = library.PatternLibrary
LibraryPattern = library.LibraryPattern

RED = Pattern.build([(255, 0, 0)])
GREEN = Pattern.build([(0, 255, 0)])
BLUE = Pattern.build([(0, 0, 255)])
WHITE = Pattern.build([(0, 0, 0, 255)])


def _row(folder: str, name: str, pattern: Pattern | str) -> dict[str, str]:
    blob = pattern if isinstance(pattern, str) else pattern.encode()
    return {"folder": folder, "name": name, "dp101": blob}


def _raw_rows() -> list[dict[str, str]]:
    return json.loads(ROOT_PATTERNS_JSON.read_text(encoding="utf-8"))


def _clean(text: str) -> str:
    return text.replace("\x00", "").strip()


@pytest.fixture(scope="module")
def real() -> PatternLibrary:
    return PatternLibrary.load()


# --- the real library ---------------------------------------------------------


def test_packaged_json_matches_root_json() -> None:
    packaged = json.loads(PATTERNS_JSON.read_text(encoding="utf-8"))
    assert packaged == _raw_rows()
    assert all(set(row) == {"folder", "name", "dp101"} for row in packaged)


def test_real_library_loads_cleanly(real: PatternLibrary) -> None:
    rows = _raw_rows()
    assert len(rows) == 1389
    # Identical-blob duplicates are rows repeating an earlier (folder, name, dp101).
    distinct = {(_clean(r["folder"]), _clean(r["name"]), r["dp101"]) for r in rows}
    identical_duplicates = len(rows) - len(distinct)

    assert real.skipped == 0
    assert len(real) == 1389 - identical_duplicates
    assert len(list(real)) == len(real)
    assert real.duplicates_dropped == identical_duplicates
    assert len(real.folders) == 72


def test_real_library_rename_count(real: PatternLibrary) -> None:
    rows = _raw_rows()
    variants: dict[tuple[str, str], set[str]] = collections.defaultdict(set)
    for r in rows:
        variants[(_clean(r["folder"]), _clean(r["name"]))].add(r["dp101"])
    expected_renamed = sum(len(blobs) - 1 for blobs in variants.values())
    assert real.renamed == expected_renamed
    assert len(real) == len(variants) + expected_renamed


def test_default_load_equals_explicit_root_load(real: PatternLibrary) -> None:
    explicit = PatternLibrary.load(ROOT_PATTERNS_JSON)
    assert [(e.folder, e.name, e.pattern) for e in explicit] == [
        (e.folder, e.name, e.pattern) for e in real
    ]


def test_real_names_unique_within_every_folder(real: PatternLibrary) -> None:
    for folder in real.folders:
        names = real.names(folder)
        assert names, folder
        assert len(names) == len(set(names)), folder
    assert sum(len(real.names(folder)) for folder in real.folders) == len(real)


def test_real_folders_sorted_case_insensitively(real: PatternLibrary) -> None:
    folders = real.folders
    assert folders == sorted(folders, key=str.casefold)
    assert len(folders) == len(set(folders))


def test_real_library_preserves_every_blob(real: PatternLibrary) -> None:
    library_blobs = collections.Counter(entry.pattern.encode() for entry in real)
    distinct = {
        (_clean(r["folder"]), _clean(r["name"]), r["dp101"]) for r in _raw_rows()
    }
    source_blobs = collections.Counter(blob for _, _, blob in distinct)
    assert library_blobs == source_blobs


def test_real_duplicate_key_is_renamed_in_file_order(real: PatternLibrary) -> None:
    rows = _raw_rows()
    seen: dict[tuple[str, str], list[str]] = collections.defaultdict(list)
    for r in rows:
        key = (_clean(r["folder"]), _clean(r["name"]))
        if r["dp101"] not in seen[key]:
            seen[key].append(r["dp101"])
    multi = {key: blobs for key, blobs in seen.items() if len(blobs) > 1}
    assert multi, "expected duplicate keys in the real data"
    for (folder, name), blobs in multi.items():
        assert real.get(folder, name).pattern.encode() == blobs[0]
        for index, blob in enumerate(blobs[1:], start=2):
            entry = real.get(folder, f"{name} ({index})")
            assert entry is not None, (folder, name, index)
            assert entry.pattern.encode() == blob


def test_real_find_is_case_insensitive(real: PatternLibrary) -> None:
    counts = collections.Counter((e.folder, e.name.casefold()) for e in real)
    checked = 0
    for entry in real:
        if counts[(entry.folder, entry.name.casefold())] != 1:
            continue
        found = real.find(
            f"  {entry.name.upper()}  ", folder=f" {entry.folder.lower()} "
        )
        assert found is entry
        checked += 1
    assert checked > 1300


def test_real_find_without_folder(real: PatternLibrary) -> None:
    counts = collections.Counter(entry.name.casefold() for entry in real)
    unique = next(entry for entry in real if counts[entry.name.casefold()] == 1)
    assert real.find(unique.name.swapcase()) is unique


def test_real_find_ambiguous_lists_folders(real: PatternLibrary) -> None:
    entries_by_name: dict[str, list[LibraryPattern]] = collections.defaultdict(list)
    for entry in real:
        entries_by_name[entry.name.casefold()].append(entry)
    ambiguous = [
        entries
        for entries in entries_by_name.values()
        if len({e.folder for e in entries}) > 1
    ]
    assert ambiguous, "expected names shared across folders in the real data"
    for entries in ambiguous:
        with pytest.raises(LookupError, match="several folders") as info:
            real.find(entries[0].name.swapcase())
        for entry in entries:
            assert entry.folder in str(info.value)
        # Giving the folder resolves it.
        for entry in entries:
            assert real.find(entry.name, entry.folder) is entry


def test_real_find_suggests_close_matches(real: PatternLibrary) -> None:
    entry = next(iter(real))
    typo = entry.name[:-1] + ("x" if entry.name[-1] != "x" else "y") + "q"
    with pytest.raises(LookupError, match="did you mean") as info:
        real.find(typo, entry.folder)
    assert entry.label in str(info.value)


def test_real_case_variant_names_in_one_folder(real: PatternLibrary) -> None:
    by_key: dict[tuple[str, str], list[LibraryPattern]] = collections.defaultdict(list)
    for entry in real:
        by_key[(entry.folder, entry.name.casefold())].append(entry)
    variants = [entries for entries in by_key.values() if len(entries) > 1]
    if not variants:
        pytest.skip("no case-variant names in the data")
    first, second = variants[0][:2]
    assert real.find(first.name, first.folder) is first
    assert real.find(second.name, second.folder) is second
    other_case = first.name.upper()
    if other_case not in (first.name, second.name):
        with pytest.raises(LookupError, match="ambiguous"):
            real.find(other_case, first.folder)


# --- loading rules on synthetic data -------------------------------------------


def test_bad_rows_are_skipped() -> None:
    lib = PatternLibrary.from_entries(
        [
            _row("A", "good", RED),
            _row("A", "bad base64", "!!!"),
            _row("A", "bad marker", "BAAAAAAAAAAA5v8DA/8AAAD/AAAA////AA=="),
            _row("A", "truncated", "AwAAAAAAAAAA5v8DA/8AAAD/AAAA//8="),
            {"folder": "A", "name": "no blob"},
            {"folder": "A", "dp101": RED.encode()},
            {"folder": 1, "name": "x", "dp101": RED.encode()},
            {"folder": "A", "name": "x", "dp101": None},
            _row("A", "  \x00 ", RED),
            _row("", "empty folder", RED),
            "not a mapping",
            None,
            _row("B", "good too", GREEN),
        ]
    )
    assert lib.skipped == 11
    assert [entry.label for entry in lib] == ["A / good", "B / good too"]


def test_nul_and_whitespace_are_stripped() -> None:
    lib = PatternLibrary.from_entries([_row(" Xmas\x00 ", "\x00 Candy cane \x00", RED)])
    assert lib.folders == ["Xmas"]
    assert lib.names("Xmas") == ["Candy cane"]
    assert lib.get("Xmas", "Candy cane").pattern == RED


def test_identical_duplicates_dropped_and_different_ones_renamed() -> None:
    lib = PatternLibrary.from_entries(
        [
            _row("F", "Name", RED),
            _row("F", "Name", RED),
            _row("F", "Name", GREEN),
            _row("F", "Other", WHITE),
            _row("F", "Name", BLUE),
            _row("F", "Name", GREEN),
            _row("G", "Name", BLUE),
        ]
    )
    assert lib.names("F") == ["Name", "Name (2)", "Other", "Name (3)"]
    assert lib.get("F", "Name").pattern == RED
    assert lib.get("F", "Name (2)").pattern == GREEN
    assert lib.get("F", "Name (3)").pattern == BLUE
    assert lib.names("G") == ["Name"]
    assert lib.duplicates_dropped == 2
    assert lib.renamed == 2
    assert lib.skipped == 0
    assert len(lib) == 5


def test_duplicate_detection_uses_cleaned_keys() -> None:
    lib = PatternLibrary.from_entries(
        [_row("F", "Name", RED), _row("F ", " Name\x00", RED)]
    )
    assert len(lib) == 1
    assert lib.duplicates_dropped == 1


def test_generated_names_avoid_real_names() -> None:
    lib = PatternLibrary.from_entries(
        [
            _row("F", "Name", RED),
            _row("F", "Name", GREEN),
            _row("F", "Name (2)", WHITE),
        ]
    )
    assert lib.names("F") == ["Name", "Name (3)", "Name (2)"]
    assert lib.get("F", "Name (2)").pattern == WHITE
    assert lib.get("F", "Name (3)").pattern == GREEN


def test_load_rejects_non_list(tmp_path: Path) -> None:
    path = tmp_path / "patterns.json"
    path.write_text(
        json.dumps({"folder": "A", "name": "b", "dp101": RED.encode()}), "utf-8"
    )
    with pytest.raises(ValueError, match="JSON list"):
        PatternLibrary.load(path)


def test_load_reads_given_path(tmp_path: Path) -> None:
    path = tmp_path / "custom.json"
    path.write_text(json.dumps([_row("A", "b", RED), _row("A", "c", "junk")]), "utf-8")
    lib = PatternLibrary.load(path)
    assert len(lib) == 1
    assert lib.skipped == 1


def test_empty_library() -> None:
    lib = PatternLibrary.from_entries([])
    assert len(lib) == 0
    assert lib.folders == []
    assert list(lib) == []
    with pytest.raises(LookupError):
        lib.find("anything")


# --- accessors -----------------------------------------------------------------


@pytest.fixture
def small() -> PatternLibrary:
    return PatternLibrary.from_entries(
        [
            _row("beta", "Sunset", RED),
            _row("Alpha", "Ocean", BLUE),
            _row("beta", "Forest", GREEN),
            _row("gamma", "Sunset", WHITE),
            _row("Alpha", "Ocean Breeze", GREEN),
        ]
    )


def test_folders_sorted_case_insensitively(small: PatternLibrary) -> None:
    assert small.folders == ["Alpha", "beta", "gamma"]


def test_names_in_file_order(small: PatternLibrary) -> None:
    assert small.names("beta") == ["Sunset", "Forest"]
    assert small.names("Alpha") == ["Ocean", "Ocean Breeze"]
    assert small.names("nope") == []
    assert small.names("BETA") == []


def test_names_returns_a_copy(small: PatternLibrary) -> None:
    small.names("beta").append("x")
    assert small.names("beta") == ["Sunset", "Forest"]


def test_get_is_exact(small: PatternLibrary) -> None:
    entry = small.get("beta", "Forest")
    assert entry is not None
    assert entry.pattern == GREEN
    assert entry.label == "beta / Forest"
    assert small.get("Beta", "Forest") is None
    assert small.get("beta", "forest") is None
    assert small.get("beta", "Nope") is None


def test_iteration_order_and_len(small: PatternLibrary) -> None:
    assert len(small) == 5
    assert [entry.label for entry in small] == [
        "beta / Sunset",
        "Alpha / Ocean",
        "beta / Forest",
        "gamma / Sunset",
        "Alpha / Ocean Breeze",
    ]


def test_library_pattern_label() -> None:
    assert LibraryPattern("Xmas", "Candy", RED).label == "Xmas / Candy"


def test_find_case_insensitive_and_trimmed(small: PatternLibrary) -> None:
    assert small.find("  fOrEsT ").pattern == GREEN
    assert small.find("ocean", folder=" ALPHA ").pattern == BLUE
    assert small.find("SUNSET", folder="Gamma").pattern == WHITE


def test_find_ambiguous_across_folders(small: PatternLibrary) -> None:
    with pytest.raises(LookupError, match="several folders") as info:
        small.find("sunset")
    message = str(info.value)
    assert "beta" in message
    assert "gamma" in message


def test_find_wrong_folder(small: PatternLibrary) -> None:
    with pytest.raises(LookupError, match="did you mean"):
        small.find("Forest", folder="Alpha")


def test_find_suggestions(small: PatternLibrary) -> None:
    with pytest.raises(LookupError) as info:
        small.find("Ocaen")
    message = str(info.value)
    assert "Alpha / Ocean" in message
    assert "did you mean" in message


def test_find_suggestions_with_unknown_folder(small: PatternLibrary) -> None:
    with pytest.raises(LookupError) as info:
        small.find("Forrest", folder="betta")
    assert "beta / Forest" in str(info.value)


def test_find_no_suggestions() -> None:
    lib = PatternLibrary.from_entries([_row("A", "Sunset", RED)])
    with pytest.raises(LookupError) as info:
        lib.find("zzzzzzzzzz")
    assert "did you mean" not in str(info.value)
    assert "zzzzzzzzzz" in str(info.value)


def test_find_caps_suggestions_at_five() -> None:
    lib = PatternLibrary.from_entries(
        [_row(f"Folder {i}", "Candy cane", RED) for i in range(8)]
    )
    with pytest.raises(LookupError) as info:
        lib.find("Candy canes")
    assert str(info.value).count(" / Candy cane") == 5


def test_find_prefers_exact_case_within_a_folder() -> None:
    lib = PatternLibrary.from_entries(
        [_row("F", "Kansas City chi", RED), _row("F", "Kansas City Chi", GREEN)]
    )
    assert lib.find("Kansas City chi", "F").pattern == RED
    assert lib.find("Kansas City Chi", "F").pattern == GREEN
    assert lib.find("Kansas City Chi").pattern == GREEN
    with pytest.raises(LookupError, match="ambiguous"):
        lib.find("KANSAS CITY CHI", "F")


# --- merged --------------------------------------------------------------------


def test_merged_overrides_and_appends(small: PatternLibrary) -> None:
    extra = PatternLibrary.from_entries(
        [
            _row("beta", "Forest", BLUE),
            _row("delta", "Night", RED),
            _row("Alpha", "Reef", WHITE),
        ]
    )
    combined = small.merged(extra)
    assert combined.get("beta", "Forest").pattern == BLUE
    assert combined.get("beta", "Sunset").pattern == RED
    assert combined.get("delta", "Night").pattern == RED
    assert combined.names("beta") == ["Sunset", "Forest"]
    assert combined.names("Alpha") == ["Ocean", "Ocean Breeze", "Reef"]
    assert combined.folders == ["Alpha", "beta", "delta", "gamma"]
    assert len(combined) == 7

    # Originals are untouched.
    assert small.get("beta", "Forest").pattern == GREEN
    assert small.get("delta", "Night") is None
    assert len(small) == 5
    assert len(extra) == 3


def test_merged_override_is_exact_key(small: PatternLibrary) -> None:
    extra = PatternLibrary.from_entries([_row("beta", "forest", BLUE)])
    combined = small.merged(extra)
    assert combined.get("beta", "Forest").pattern == GREEN
    assert combined.get("beta", "forest").pattern == BLUE
    assert len(combined) == 6


def test_merged_sums_skipped(small: PatternLibrary) -> None:
    extra = PatternLibrary.from_entries([_row("x", "y", "junk"), _row("x", "z", RED)])
    assert small.merged(extra).skipped == 1


def test_merged_with_real_library(real: PatternLibrary) -> None:
    entry = next(iter(real))
    extra = PatternLibrary.from_entries(
        [_row(entry.folder, entry.name, WHITE), _row("My Patterns", "Mine", RED)]
    )
    combined = real.merged(extra)
    assert len(combined) == len(real) + 1
    assert combined.get(entry.folder, entry.name).pattern == WHITE
    assert "My Patterns" in combined.folders
    assert len(combined.folders) == 73
