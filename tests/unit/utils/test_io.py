import io
import re
from pathlib import Path

import pytest

from entitysdk.exception import EntitySDKError
from entitysdk.utils import io as test_module


def create_tmp_file(tmp_dir: Path, size: int):
    """Create a temporary file with dummy content."""
    path = tmp_dir / f"file_{size}.bin"
    # Fill the file with a repeating byte pattern (0-255)
    content = bytes([i % 256 for i in range(size)])
    path.write_bytes(content)
    return path, content


def test_iter_bytes_chunk__size_equals_buffer(tmp_path):
    size = 12
    file_path, file_content = create_tmp_file(tmp_path, size)
    chunks = list(
        test_module.iter_bytes_chunk(path=file_path, offset=0, size=size, buffer_size=size)
    )
    assert len(chunks) == 1
    assert len(chunks[0]) == size

    assert b"".join(chunks) == file_content
    assert sum(len(c) for c in chunks) == size


def test_iter_bytes_chunk__buffer_larger_than_size(tmp_path):
    size = 12
    file_path, file_content = create_tmp_file(tmp_path, size)
    chunks = list(
        test_module.iter_bytes_chunk(path=file_path, offset=0, size=size, buffer_size=1000)
    )
    assert len(chunks) == 1
    assert len(chunks[0]) == size

    assert b"".join(chunks) == file_content
    assert sum(len(c) for c in chunks) == size


def test_iter_bytes_chunk__buffer_multiple_of_size(tmp_path):
    size = 50
    file_path, file_content = create_tmp_file(tmp_path, size)

    chunks = list(test_module.iter_bytes_chunk(file_path, offset=10, size=20, buffer_size=5))

    assert len(chunks) == 4
    assert [len(c) for c in chunks] == [5, 5, 5, 5]

    content = b"".join(chunks)
    assert content == file_content[10:30]


def test_iter_bytes_chunk__inexact_buffer(tmp_path):
    size = 50
    file_path, file_content = create_tmp_file(tmp_path, size)

    chunks = list(test_module.iter_bytes_chunk(file_path, offset=10, size=20, buffer_size=6))

    assert len(chunks) == 4
    assert [len(c) for c in chunks] == [6, 6, 6, 2]

    content = b"".join(chunks)
    assert content == file_content[10:30]


def test_iter_bytes_chunk__offset_at_eof(tmp_path):
    size = 10
    file_path, file_content = create_tmp_file(tmp_path, size)

    chunks = list(test_module.iter_bytes_chunk(file_path, offset=10, size=20, buffer_size=6))
    assert chunks == []


def test_iter_bytes_chunk_offset__offset_plus_size_exceeds_eof(tmp_path):
    size = 10
    file_path, file_content = create_tmp_file(tmp_path, size)

    chunks = list(test_module.iter_bytes_chunk(file_path, offset=7, size=5, buffer_size=4))
    content = b"".join(chunks)

    assert content == file_content[7:10]


def test_content_size_for_bytes_and_seekable_streams():
    assert test_module.content_size(b"abc") == 3
    stream = io.BytesIO(b"hello")
    stream.read(2)
    assert test_module.content_size(stream) == 5
    assert stream.tell() == 2


def test_content_size_returns_none_for_a_non_seekable_stream():
    class NonSeekable(io.BufferedIOBase):
        def seekable(self):
            return False

        def readable(self):
            return True

        def read(self, size=-1):
            return b""

    assert test_module.content_size(NonSeekable()) is None


def test_quoted_sha256_if_match_normalizes_and_rejects():
    digest = "ab" * 32
    assert test_module.quoted_sha256_if_match(f'"{digest.upper()}"') == f'"{digest}"'
    with pytest.raises(EntitySDKError, match="SHA-256"):
        test_module.quoted_sha256_if_match("abc")


DIGEST = "ab" * 32


@pytest.mark.parametrize(
    "given",
    [
        DIGEST,
        DIGEST.upper(),
        f'"{DIGEST}"',
        f'"{DIGEST.upper()}"',
        f"  {DIGEST}\n",
        f' "{DIGEST}" ',
    ],
)
def test_quoted_sha256_if_match_accepts(given):
    assert test_module.quoted_sha256_if_match(given) == f'"{DIGEST}"'


@pytest.mark.parametrize(
    "given",
    [
        "",
        '""',
        DIGEST[:-1],
        DIGEST + "a",
        "zz" * 32,
        f'"{DIGEST}',
        f'{DIGEST}"',
        f'W/"{DIGEST}"',
        f"{DIGEST}, {DIGEST}",
        f"'{DIGEST}'",
        "*",
    ],
)
def test_quoted_sha256_if_match_rejects(given):
    with pytest.raises(EntitySDKError, match="64 hexadecimal characters"):
        test_module.quoted_sha256_if_match(given)


def test_content_size_of_an_object_without_seekable():
    class Plain:
        def read(self):
            return b""

    assert test_module.content_size(Plain()) is None


def test_sha256_hex_pattern_matches_only_a_full_digest():
    assert re.search(test_module.SHA256_HEX_PATTERN, DIGEST)
    assert not re.search(test_module.SHA256_HEX_PATTERN, f"x{DIGEST}")
    assert not re.search(test_module.SHA256_HEX_PATTERN, DIGEST[:-1])
