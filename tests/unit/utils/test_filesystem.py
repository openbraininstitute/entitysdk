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


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("a.txt", "a.txt"),
        ("a/b/c.txt", "a/b/c.txt"),
        ("a//b", "a/b"),
        ("a/./b", "a/b"),
        ("./a", "a"),
        ("a/", "a"),
        ("a b/ü.txt", "a b/ü.txt"),
        ("a\\b", "a\\b"),
        (Path("x") / "y.txt", "x/y.txt"),
    ],
)
def test_normalize_relative_path(path, expected):
    assert test_module.normalize_relative_path(path) == expected


@pytest.mark.parametrize(
    ("path", "match"),
    [
        ("", "must be relative"),
        (".", "must be relative"),
        ("./", "must be relative"),
        ("/abs/a.txt", "must be relative"),
        (Path("/abs"), "must be relative"),
        ("..", "must not contain '..'"),
        ("../a.txt", "must not contain '..'"),
        ("a/../b.txt", "must not contain '..'"),
        ("a\x00.txt", "Control characters"),
        ("a\t.txt", "Control characters"),
        ("a/\x7f", "Control characters"),
    ],
)
def test_normalize_relative_path_rejects(path, match):
    with pytest.raises(EntitySDKError, match=match):
        test_module.normalize_relative_path(path)


@pytest.mark.parametrize("name", ["log.md", "a b.txt", ".hidden", "ü.txt", "a..b"])
def test_validate_file_name_accepts(name):
    assert test_module.validate_file_name(name) == name


@pytest.mark.parametrize(
    ("name", "match"),
    [
        ("", "Invalid file name"),
        (".", "Invalid file name"),
        ("..", "Invalid file name"),
        ("/", "Invalid file name"),
        ("a/b.txt", "Invalid file name"),
        ("foo/", "Invalid file name"),
        ("./foo", "Invalid file name"),
        ("/foo", "Invalid file name"),
        ("foo\x00.txt", "Control characters"),
        ("foo\n", "Control characters"),
    ],
)
def test_validate_file_name_rejects(name, match):
    with pytest.raises(EntitySDKError, match=match):
        test_module.validate_file_name(name)


@pytest.mark.parametrize(
    "paths",
    [
        [],
        ["a.png"],
        ["a.png", "b/c.png"],
        ["a/b", "a/c"],
        ["ab", "a/b"],
        ["a.txt", "a.txt.bak"],
    ],
)
def test_ensure_no_file_folder_clashes_accepts(paths):
    test_module.ensure_no_file_folder_clashes(paths)


@pytest.mark.parametrize(
    ("paths", "clashes"),
    [
        (["a", "a/b.png"], "a"),
        (["a/b/c", "a"], "a"),
        (["a/b", "a/b/c/d", "a"], "a, a/b"),
        (["x/y", "x/y/z", "m", "m/n"], "m, x/y"),
    ],
)
def test_ensure_no_file_folder_clashes_rejects(paths, clashes):
    with pytest.raises(EntitySDKError) as exc:
        test_module.ensure_no_file_folder_clashes(paths)
    assert str(exc.value) == f"These paths are both a file and a folder: {clashes}"
