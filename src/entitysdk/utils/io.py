"""IO utilities."""

import hashlib
import json
import re
from collections.abc import Iterator
from io import SEEK_END
from pathlib import Path

from entitysdk.exception import EntitySDKError
from entitysdk.types import BytesOrStream, StrOrPath

READ_FILE_CHUNK = 64 * 1024
SHA256_HEX_PATTERN = r"^[a-fA-F0-9]{64}$"
_SHA256_HEX = re.compile(SHA256_HEX_PATTERN)


def write_json(data: dict, path: StrOrPath, **json_kwargs) -> None:
    """Write dictionary to file as JSON."""
    Path(path).write_text(json.dumps(data, **json_kwargs))


def load_json(path: StrOrPath) -> dict:
    """Load JSON file to dict."""
    return json.loads(Path(path).read_bytes())


def calculate_sha256_digest(path: Path) -> str:
    """Calculate the sha256 digest of a file."""
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(READ_FILE_CHUNK):
            h.update(chunk)
    return h.hexdigest()


def content_size(content: BytesOrStream) -> int | None:
    """Return the total size of bytes or a seekable stream, or ``None`` for a non-seekable one."""
    if isinstance(content, bytes):
        return len(content)
    seekable = getattr(content, "seekable", None)
    if not callable(seekable) or not seekable():
        return None
    position = content.tell()
    end = content.seek(0, SEEK_END)
    content.seek(position)
    return end


def quoted_sha256_if_match(expected_sha256: str) -> str:
    """Return one SHA-256 digest as a quoted, lowercase ``If-Match`` value.

    The digest may be quoted, uppercase, or padded with whitespace.

    Raises:
        EntitySDKError: If the value is not one 64-character hexadecimal digest.
    """
    digest = expected_sha256.strip()
    if len(digest) == 66 and digest.startswith('"') and digest.endswith('"'):
        digest = digest[1:-1]
    if _SHA256_HEX.fullmatch(digest) is None:
        raise EntitySDKError(
            "expected_sha256 must be one SHA-256 digest, 64 hexadecimal characters."
        )
    return f'"{digest.lower()}"'


def iter_bytes_chunk(path: Path, offset: int, size: int, buffer_size: int) -> Iterator[bytes]:
    """Yield a specific chunk of bytes from a file in smaller pieces.

    Args:
        path (Path): Path to the file.
        offset (int): Byte offset to start reading from.
        size (int): Total number of bytes to read.
        buffer_size (int): Maximum number of bytes to read per iteration.

    Yields:
        bytes: Pieces of the requested file chunk.
    """
    with path.open("rb") as f:
        f.seek(offset)

        remaining = size
        while remaining > 0:
            read_size = min(buffer_size, remaining)

            if not (data := f.read(read_size)):
                break

            yield data
            remaining -= read_size
