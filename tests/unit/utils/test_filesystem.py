from pathlib import Path

import pytest

from entitysdk.exception import EntitySDKError
from entitysdk.utils import filesystem as test_module
from entitysdk.utils.filesystem import create_dir, get_filesize


def test_create_dir(tmp_path):
    """Test creating a directory with create_dir function."""
    assert create_dir(tmp_path / "test_dir").is_dir() is True


def test_create_intermediate_directories(tmp_path):
    path = tmp_path / "foo" / "bar"

    assert not path.parent.is_dir()

    create_dir(path)

    assert path.parent.is_dir()
    assert path.parent.parent.is_dir()


def test_get_filesize_existing_file(tmp_path):
    file = tmp_path / "test.txt"
    content = b"hello world"
    file.write_bytes(content)

    assert get_filesize(file) == len(content)


def test_get_filesize_empty_file(tmp_path):
    file = tmp_path / "empty.txt"
    file.touch()

    assert get_filesize(file) == 0


def test_get_filesize_nonexistent_file(tmp_path):
    file = tmp_path / "missing_1.txt"

    with pytest.raises(FileNotFoundError):
        get_filesize(file)


def test_get_filesize_nonexistent_path(tmp_path):
    file_path = tmp_path / "missing_2.txt"

    with pytest.raises(FileNotFoundError, match="does not exist"):
        get_filesize(file_path)


def test_get_filesize_directory(tmp_path):
    dir_path = tmp_path / "subdir"
    dir_path.mkdir()

    with pytest.raises(IsADirectoryError, match="is not a file"):
        get_filesize(dir_path)


def test_get_filesize_with_string_path(tmp_path):
    file_path = tmp_path / "string_path.txt"
    content = b"abc"
    file_path.write_bytes(content)

    size = get_filesize(str(file_path))
    assert size == len(content)


def test_validate_filename_extension_consistency(tmp_path):
    assert test_module.validate_filename_extension_consistency(tmp_path / "foo.txt", ".txt")
    assert test_module.validate_filename_extension_consistency(tmp_path / "foo.txt", ".TXT")


def test_validate_no_control_chars():
    assert test_module.validate_no_control_chars("foo.txt") == "foo.txt"
    with pytest.raises(ValueError, match="Control characters"):
        test_module.validate_no_control_chars("foo\x00.txt")


@pytest.mark.parametrize(
    "path",
    ["", "/abs/a.txt", "../a.txt", "a/../b.txt", "foo/", "./foo"],
)
def test_validate_relative_path_str_rejects_invalid_paths(path):
    with pytest.raises(ValueError):
        test_module.validate_relative_path_str(path)


def test_validate_relative_path_str_rejects_control_characters():
    with pytest.raises(ValueError, match="Control characters"):
        test_module.validate_relative_path_str("foo\x00.txt")


def test_validate_relative_path_str_accepts_a_nested_path():
    assert test_module.validate_relative_path_str("figures/rate.png") == "figures/rate.png"


@pytest.mark.parametrize("name", ["", ".", "..", "a/b.txt", "foo/", "./foo"])
def test_validate_filename_component_rejects_invalid_names(name):
    with pytest.raises(ValueError):
        test_module.validate_filename_component(name)


def test_validate_filename_component_rejects_control_characters():
    with pytest.raises(ValueError, match="Control characters"):
        test_module.validate_filename_component("foo\x00.txt")


def test_find_directory_path_conflicts_finds_duplicates():
    assert (
        test_module.find_directory_path_conflicts(["a.png", "a.png"])
        == "Filenames must be unique within the directory."
    )


def test_find_directory_path_conflicts_finds_file_and_folder_clashes():
    assert test_module.find_directory_path_conflicts(["a", "a/b.png"]) == (
        "These paths are both a file and a folder: a"
    )


def test_find_directory_path_conflicts_accepts_distinct_paths():
    assert test_module.find_directory_path_conflicts(["a.png", "b/c.png"]) is None


def test_relative_posix_and_filename_component_raise_entity_sdk_errors():
    with pytest.raises(EntitySDKError, match="relative"):
        test_module.relative_posix(Path("../secret.txt"))
    with pytest.raises(EntitySDKError, match="Invalid file name"):
        test_module.filename_component("notes/log.md")
