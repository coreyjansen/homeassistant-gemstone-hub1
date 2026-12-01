"""The built-in Gemstone pattern library (patterns.json) and lookups over it."""

from __future__ import annotations

import difflib
import json
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .protocol import Pattern

DEFAULT_PATH = Path(__file__).with_name("patterns.json")

_MAX_SUGGESTIONS = 5

type _Key = tuple[str, str]


def _clean(text: str) -> str:
    return text.replace("\x00", "").strip()


@dataclass(frozen=True, slots=True)
class LibraryPattern:
    """A named pattern from the library."""

    folder: str
    name: str
    pattern: Pattern

    @property
    def label(self) -> str:
        """Display label, "Folder / Name"."""
        return f"{self.folder} / {self.name}"


class PatternLibrary:
    """An ordered, de-duplicated collection of library patterns.

    Attributes:
        skipped: rows that could not be loaded (bad blob or malformed row).
        duplicates_dropped: rows dropped because they repeat an earlier
            (folder, name) with an identical pattern.
        renamed: rows kept under a "Name (2)" style name because they reuse an
            earlier (folder, name) with a different pattern.

    """

    __slots__ = (
        "_by_folder",
        "_entries",
        "_index",
        "duplicates_dropped",
        "renamed",
        "skipped",
    )

    def __init__(
        self,
        entries: Iterable[LibraryPattern] = (),
        *,
        skipped: int = 0,
        duplicates_dropped: int = 0,
        renamed: int = 0,
    ) -> None:
        self._entries: list[LibraryPattern] = []
        self._index: dict[_Key, LibraryPattern] = {}
        self._by_folder: dict[str, list[str]] = {}
        for entry in entries:
            key = (entry.folder, entry.name)
            if key in self._index:
                raise ValueError(f"duplicate library entry {entry.label!r}")
            self._entries.append(entry)
            self._index[key] = entry
            self._by_folder.setdefault(entry.folder, []).append(entry.name)
        self.skipped = skipped
        self.duplicates_dropped = duplicates_dropped
        self.renamed = renamed

    @classmethod
    def load(cls, path: Path | None = None) -> PatternLibrary:
        """Read a patterns JSON file (blocking). Defaults to patterns.json next to this module."""
        file = DEFAULT_PATH if path is None else Path(path)
        data = json.loads(file.read_text(encoding="utf-8"))
        if not isinstance(data, list):
            # The API contract is ValueError, not TypeError.
            raise ValueError(  # noqa: TRY004
                f"{file} must contain a JSON list of patterns, got {type(data).__name__}"
            )
        return cls.from_entries(data)

    @classmethod
    def from_entries(cls, entries: Iterable[Mapping[str, Any]]) -> PatternLibrary:
        """Build a library from {folder, name, dp101} rows.

        Bad rows are skipped and counted. Exact duplicates of an earlier
        (folder, name, pattern) are dropped. A repeated (folder, name) with a
        different pattern is kept and renamed "Name (2)", "Name (3)" and so on,
        in input order.
        """
        rows: list[tuple[str, str, Pattern]] = []
        skipped = 0
        for row in entries:
            parsed = _parse_row(row)
            if parsed is None:
                skipped += 1
            else:
                rows.append(parsed)

        # Every name that appears verbatim, so a generated "Name (2)" never
        # collides with a real pattern of that name.
        taken: set[_Key] = {(folder, name) for folder, name, _ in rows}
        variants: dict[_Key, list[Pattern]] = {}
        next_suffix: dict[_Key, int] = {}
        result: list[LibraryPattern] = []
        dropped = 0
        renamed = 0
        for folder, name, pattern in rows:
            key = (folder, name)
            seen = variants.get(key)
            if seen is None:
                variants[key] = [pattern]
                result.append(LibraryPattern(folder, name, pattern))
                continue
            if pattern in seen:
                dropped += 1
                continue
            seen.append(pattern)
            suffix = next_suffix.get(key, 2)
            while (folder, f"{name} ({suffix})") in taken:
                suffix += 1
            next_suffix[key] = suffix + 1
            new_name = f"{name} ({suffix})"
            taken.add((folder, new_name))
            result.append(LibraryPattern(folder, new_name, pattern))
            renamed += 1
        return cls(result, skipped=skipped, duplicates_dropped=dropped, renamed=renamed)

    def merged(self, other: PatternLibrary) -> PatternLibrary:
        """Return a new library: entries of other replace same folder+name, new ones are appended."""
        entries = [other._index.get((e.folder, e.name), e) for e in self._entries]
        entries.extend(
            e for e in other._entries if (e.folder, e.name) not in self._index
        )
        return PatternLibrary(
            entries,
            skipped=self.skipped + other.skipped,
            duplicates_dropped=self.duplicates_dropped + other.duplicates_dropped,
            renamed=self.renamed + other.renamed,
        )

    @property
    def folders(self) -> list[str]:
        """Folder names, sorted case-insensitively."""
        return sorted(self._by_folder, key=lambda folder: (folder.casefold(), folder))

    def names(self, folder: str) -> list[str]:
        """Pattern names in a folder, in file order. Empty for an unknown folder."""
        return list(self._by_folder.get(folder, ()))

    def get(self, folder: str, name: str) -> LibraryPattern | None:
        """Exact (case-sensitive) lookup."""
        return self._index.get((folder, name))

    def find(self, name: str, folder: str | None = None) -> LibraryPattern:
        """Case-insensitive, whitespace-trimmed lookup by name (and folder when given).

        Raises LookupError listing the candidate folders when the name exists in
        several folders and no folder was given, and listing up to five close
        matches when nothing matches. When one folder holds names that differ
        only in case, an exact-case match wins; otherwise that is a LookupError
        too.
        """
        want_name = name.strip()
        want_folder = folder.strip() if folder is not None else None
        name_key = want_name.casefold()
        folder_key = want_folder.casefold() if want_folder is not None else None

        matches = [
            entry
            for entry in self._entries
            if entry.name.casefold() == name_key
            and (folder_key is None or entry.folder.casefold() == folder_key)
        ]
        if len(matches) == 1:
            return matches[0]
        if matches:
            folders = list(dict.fromkeys(entry.folder for entry in matches))
            if len(folders) > 1:
                raise LookupError(
                    f"pattern {want_name!r} is in several folders, pick one of: "
                    + ", ".join(folders)
                )
            # Same folder, names differing only in case: an exact-case match wins.
            exact = [entry for entry in matches if entry.name == want_name]
            if len(exact) == 1:
                return exact[0]
            raise LookupError(
                f"pattern {want_name!r} is ambiguous, pick one of: "
                + ", ".join(entry.label for entry in matches)
            )

        target = (
            f"{want_folder} / {want_name}" if want_folder is not None else want_name
        )
        suggestions = self._suggest(want_name, folder_key)
        message = f"no pattern named {target!r}"
        if suggestions:
            message += "; did you mean: " + ", ".join(suggestions)
        raise LookupError(message)

    def _suggest(self, name: str, folder_key: str | None) -> list[str]:
        """Up to _MAX_SUGGESTIONS close matches as "Folder / Name" labels.

        With a known folder, names in that folder are tried first, then the whole
        library. With an unknown folder, full labels are compared so a typo in
        the folder counts too.
        """
        if folder_key is not None:
            in_folder = [e for e in self._entries if e.folder.casefold() == folder_key]
            if in_folder:
                labels = _close_by_name(name, in_folder)
                if labels:
                    return labels
            else:
                by_label = {e.label.casefold(): e for e in self._entries}
                hits = difflib.get_close_matches(
                    f"{folder_key} / {name.casefold()}", by_label, n=_MAX_SUGGESTIONS
                )
                return [by_label[hit].label for hit in hits]
        return _close_by_name(name, self._entries)

    def __len__(self) -> int:
        return len(self._entries)

    def __iter__(self) -> Iterator[LibraryPattern]:
        return iter(self._entries)

    def __repr__(self) -> str:
        return (
            f"PatternLibrary({len(self._entries)} patterns, {len(self._by_folder)} folders, "
            f"skipped={self.skipped})"
        )


def _close_by_name(name: str, pool: Iterable[LibraryPattern]) -> list[str]:
    """Labels of entries whose name is close to name, best first, at most five."""
    by_name: dict[str, list[LibraryPattern]] = {}
    for entry in pool:
        by_name.setdefault(entry.name.casefold(), []).append(entry)
    hits = difflib.get_close_matches(name.casefold(), by_name, n=_MAX_SUGGESTIONS)
    labels = [entry.label for hit in hits for entry in by_name[hit]]
    return labels[:_MAX_SUGGESTIONS]


def _parse_row(row: Any) -> tuple[str, str, Pattern] | None:
    """Return (folder, name, pattern) for a valid row, else None."""
    if not isinstance(row, Mapping):
        return None
    folder, name, blob = row.get("folder"), row.get("name"), row.get("dp101")
    if (
        not isinstance(folder, str)
        or not isinstance(name, str)
        or not isinstance(blob, str)
    ):
        return None
    folder, name = _clean(folder), _clean(name)
    if not folder or not name:
        return None
    try:
        pattern = Pattern.decode(blob)
    except ValueError:
        return None
    return folder, name, pattern
