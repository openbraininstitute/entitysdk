"""Utility functions for filesystem operations."""

import unicodedata
from pathlib import Path

from entitysdk.exception import EntitySDKError
from entitysdk.types import StrOrPath


def create_dir(path: StrOrPath) -> Path:
    """Create directory and parents if it doesn't already exist."""
    path = Path(path)
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_filesize(path: StrOrPath) -> int:
    """Return filesize."""
    path = Path(path)

    if not path.exists():
        raise FileNotFoundError(f"Path {path} does not exist.")

    if not path.is_file():
        raise IsADirectoryError(f"Path {path} is not a file.")

    return path.stat().st_size


def validate_filename_extension_consistency(path: Path, expected_extension: str) -> Path:
    """Validate file path extension against expected extension."""
    if path.suffix.lower() == expected_extension.lower():
        return path
    raise EntitySDKError(f"File path {path} does not have expected extension {expected_extension}.")


def _ensure_no_control_chars(value: str) -> None:
    """Refuse control characters, which storage and file systems reject."""
    if any(unicodedata.category(char) == "Cc" for char in value):
        raise EntitySDKError(f"Control characters are forbidden in paths: {value!r}.")


def normalize_relative_path(path: StrOrPath) -> str:
    """Return ``path`` as a normalized relative POSIX path.

    Redundant separators and ``.`` parts are dropped, so ``"a//b/"`` and ``"a/./b"`` both
    become ``"a/b"``.

    Raises:
        EntitySDKError: If the path is empty, absolute, contains ``..``, or contains a control
            character.
    """
    candidate = Path(path)
    if not candidate.parts or candidate.is_absolute() or ".." in candidate.parts:
        raise EntitySDKError(f"Path {str(path)!r} must be relative and must not contain '..'.")
    normalized = candidate.as_posix()
    _ensure_no_control_chars(normalized)
    return normalized


def validate_file_name(name: str) -> str:
    """Return ``name`` when it is a single file name, not a nested path.

    Raises:
        EntitySDKError: If the name is empty, ``.``, ``..``, contains a separator, or contains a
            control character.
    """
    candidate = Path(name)
    if (
        len(candidate.parts) != 1
        or candidate.parts[0] in {"..", "/"}
        or candidate.as_posix() != name
    ):
        raise EntitySDKError(f"Invalid file name {name!r}.")
    _ensure_no_control_chars(name)
    return name


def ensure_no_file_folder_clashes(paths: list[str]) -> None:
    """Refuse a path that is also a parent folder of another path.

    Raises:
        EntitySDKError: If a path is both a file and a folder.
    """
    folders = {parent.as_posix() for path in paths for parent in Path(path).parents}
    if clashes := sorted(folders.intersection(paths)):
        raise EntitySDKError(f"These paths are both a file and a folder: {', '.join(clashes)}")
