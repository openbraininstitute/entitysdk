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


def validate_no_control_chars(value: str) -> str:
    """Refuse control characters, which storage and file systems reject."""
    if any(unicodedata.category(char) == "Cc" for char in value):
        msg = "Control characters are forbidden in paths."
        raise ValueError(msg)
    return value


def validate_relative_path_str(path: str) -> str:
    """Validate a normalized relative path."""
    candidate = Path(path)
    if not candidate.parts or candidate.is_absolute() or ".." in candidate.parts:
        msg = f"Path {path!r} must be relative and must not contain '..'."
        raise ValueError(msg)
    if candidate.as_posix() != path:
        msg = f"Path must be normalized as {candidate.as_posix()!r}."
        raise ValueError(msg)
    return validate_no_control_chars(path)


def validate_filename_component(name: str) -> str:
    """Validate a single file name, not a nested path."""
    candidate = Path(name)
    if len(candidate.parts) != 1 or candidate.parts[0] in {"..", "/", "."}:
        msg = f"Invalid file name {name!r}."
        raise ValueError(msg)
    if candidate.as_posix() != name:
        msg = f"Invalid file name {name!r}."
        raise ValueError(msg)
    return validate_no_control_chars(name)


def find_directory_path_conflicts(paths: list[str]) -> str | None:
    """Return an error message when paths repeat or a file is also a folder."""
    if len(set(paths)) != len(paths):
        return "Filenames must be unique within the directory."
    folders = {
        parent.as_posix() for path in paths for parent in Path(path).parents if parent != Path(".")
    }
    if clashes := sorted(folders.intersection(paths)):
        return f"These paths are both a file and a folder: {', '.join(clashes)}"
    return None


def relative_posix(path: Path) -> str:
    """Return a normalized relative path, or raise EntitySDKError."""
    try:
        return validate_relative_path_str(Path(path).as_posix())
    except ValueError as exc:
        raise EntitySDKError(str(exc)) from exc


def filename_component(file_name: str) -> str:
    """Return ``file_name`` when it is a single path component."""
    try:
        return validate_filename_component(file_name)
    except ValueError as exc:
        raise EntitySDKError(str(exc)) from exc
