"""Upload of files added to an existing directory asset, through presigned PUT URLs.

entitycore has no multipart endpoint for adding files to a directory, so each file is sent with
one PUT. One PUT can't exceed ``S3_SINGLE_PUT_MAX_SIZE``, and a failed transfer restarts from
the beginning of the file.

The backend signs each URL with the file's size, SHA-256 and ``If-None-Match: *``. Storage then
accepts only those exact bytes, and only while the name is free. The URLs expire a few minutes
after signing, and storage checks the expiry when an upload starts, so the caller should ask
only for the links it can start right away.
"""

import logging
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from entitysdk.config import S3_SINGLE_PUT_MAX_SIZE
from entitysdk.exception import DirectoryAddFilesError, EntitySDKError
from entitysdk.multipart_upload import BACKOFF_BASE, MAX_ATTEMPTS, STREAM_DATA_BUFFER_SIZE, TIMEOUT
from entitysdk.schemas.asset import DirectoryAddFile, DirectoryAddFilesResponse
from entitysdk.types import ID, StrOrPath
from entitysdk.utils.execution import execute_with_retry
from entitysdk.utils.filesystem import (
    ensure_no_file_folder_clashes,
    get_filesize,
    normalize_relative_path,
)
from entitysdk.utils.http import (
    CONNECTION_PHASE_EXCEPTIONS,
    HTTPClient,
    HTTPStatusError,
    RequestError,
    WriteError,
    WriteTimeout,
)
from entitysdk.utils.io import calculate_sha256_digest, iter_bytes_chunk

L = logging.getLogger(__name__)

# Errors after which storage can't have stored the object, so a retry is safe. A connection
# error happens before the request is sent. A write error or timeout stops the body before its
# end, and storage stores nothing unless it receives exactly the signed Content-Length.
# A read-side error is not retried: storage may have stored the object, and a second PUT to the
# same name gets HTTP 412. Multipart parts can retry those too, because a part can be uploaded
# again.
RETRIABLE_EXCEPTIONS = (*CONNECTION_PHASE_EXCEPTIONS, WriteError, WriteTimeout)


@dataclass(frozen=True)
class LocalFile:
    """A local file to add to a directory, with the size and digest storage will check."""

    path: str
    local_path: Path
    size: int
    sha256_digest: str

    def to_request(self) -> DirectoryAddFile:
        """Return the file as sent to the backend."""
        return DirectoryAddFile(path=self.path, size=self.size, sha256_digest=self.sha256_digest)


@dataclass(frozen=True)
class PresignedUpload:
    """A local file paired with the URL and headers the backend signed for it."""

    file: LocalFile
    url: str
    headers: dict[str, str]


def prepare_directory_add_files(paths: dict[StrOrPath, StrOrPath]) -> list[LocalFile]:
    """Validate the paths and hash the local files.

    Args:
        paths: Mapping of paths relative to the directory to local file paths.

    Returns:
        One ``LocalFile`` per entry, in the order of ``paths``.

    Raises:
        EntitySDKError: If a path is invalid, two paths are the same after normalization, a path
            is also a folder of another path, or a file is larger than one PUT allows.
        FileNotFoundError: If a local file doesn't exist.
        IsADirectoryError: If a local path is not a file.
    """
    originals: dict[str, list[str]] = {}
    for relative in paths:
        originals.setdefault(normalize_relative_path(relative), []).append(str(relative))
    if duplicates := [names for names in originals.values() if len(names) > 1]:
        listed = "; ".join(", ".join(repr(name) for name in names) for names in duplicates)
        raise EntitySDKError(f"These paths name the same file: {listed}")
    ensure_no_file_folder_clashes(list(originals))

    files: list[LocalFile] = []
    for relative, local in paths.items():
        path = normalize_relative_path(relative)
        local_path = Path(local)
        size = get_filesize(local_path)
        if size > S3_SINGLE_PUT_MAX_SIZE:
            raise EntitySDKError(
                f"{path} is {size} bytes. A file added to a directory must be at most "
                f"{S3_SINGLE_PUT_MAX_SIZE} bytes."
            )
        files.append(
            LocalFile(
                path=path,
                local_path=local_path,
                size=size,
                sha256_digest=calculate_sha256_digest(local_path),
            )
        )
    return files


def pair_presigned_uploads(
    files: list[LocalFile],
    added: DirectoryAddFilesResponse,
) -> list[PresignedUpload]:
    """Pair each requested file with the URL and headers the backend signed.

    Raises:
        EntitySDKError: If a file has no URL or headers, or the signed ``Content-Length`` is not
            the file's size.
    """
    uploads: list[PresignedUpload] = []
    for file in files:
        relative = Path(file.path)
        if relative not in added.files or relative not in added.headers:
            raise EntitySDKError(f"The server did not return an upload link for {file.path}.")
        headers = dict(added.headers[relative])
        signed_length = next(
            (value for key, value in headers.items() if key.lower() == "content-length"), None
        )
        if signed_length != str(file.size):
            raise EntitySDKError(
                f"Upload link for {file.path} has Content-Length {signed_length!r}, "
                f"expected {file.size}."
            )
        uploads.append(PresignedUpload(file=file, url=added.files[relative], headers=headers))
    return uploads


def upload_presigned_files(
    uploads: list[PresignedUpload],
    *,
    http_client: HTTPClient,
    max_concurrency: int,
) -> dict[str, Exception]:
    """PUT each file to its presigned URL, and return the failures.

    Every upload is tried, even when another one fails, so the caller knows the outcome of each
    file. The headers are part of the signature and are sent unchanged, with the signed
    ``Content-Length``, so the body is not chunked.

    Args:
        uploads: Files to upload, with the URL and the signed headers of each.
        http_client: HTTP client to use for the uploads.
        max_concurrency: Maximum number of concurrent uploads.

    Returns:
        The error of each failed upload, by path relative to the directory. Empty when all the
        files are stored.
    """
    if max_concurrency > 1 and len(uploads) > 1:
        with ThreadPoolExecutor(max_workers=min(max_concurrency, len(uploads))) as pool:
            futures = {
                upload.file.path: pool.submit(_put_presigned_file, upload, http_client)
                for upload in uploads
            }
        outcomes = {path: future.exception() for path, future in futures.items()}
    else:
        outcomes = {upload.file.path: _try_put(upload, http_client) for upload in uploads}
    return {path: error for path, error in outcomes.items() if isinstance(error, Exception)}


def _try_put(upload: PresignedUpload, http_client: HTTPClient) -> Exception | None:
    try:
        _put_presigned_file(upload, http_client)
    except Exception as exc:  # noqa: BLE001  reported with the other files' outcomes
        return exc
    return None


def _put_presigned_file(upload: PresignedUpload, http_client: HTTPClient) -> None:
    """PUT one file to its presigned URL with the signed headers.

    Raises:
        EntitySDKError: If the upload fails.
    """
    attempts = 0

    def _send() -> None:
        nonlocal attempts
        attempts += 1
        body = iter_bytes_chunk(
            path=upload.file.local_path,
            offset=0,
            size=upload.file.size,
            buffer_size=STREAM_DATA_BUFFER_SIZE,
        )
        response = http_client.put(
            url=upload.url, content=body, headers=upload.headers, timeout=TIMEOUT
        )
        response.raise_for_status()

    relative_path = upload.file.path
    try:
        execute_with_retry(
            _send,
            max_attempts=MAX_ATTEMPTS,
            backoff_base=BACKOFF_BASE,
            retry_on=RETRIABLE_EXCEPTIONS,
        )
    except RequestError as exc:
        raise EntitySDKError(f"Failed to upload {relative_path}: {exc!r}") from exc
    except HTTPStatusError as exc:
        status_code = exc.response.status_code
        message = f"Failed to upload {relative_path}: HTTP {status_code}\n{exc.response.text}"
        if status_code == 403:
            message += "\nThe upload link may have expired. Add this file again."
        elif status_code == 412 and attempts > 1:
            message += (
                "\nThe path exists. An earlier attempt of this upload may have stored it: "
                "check with list_directory."
            )
        elif status_code == 412:
            message += (
                "\nThe path was created before this upload finished, so the bytes were not written."
            )
        raise EntitySDKError(message) from exc


def directory_add_files_error(
    *,
    asset_id: ID,
    stored: list[str],
    failed: dict[str, Exception],
    not_attempted: list[str],
) -> DirectoryAddFilesError:
    """Build the error raised when some files of a directory add were not stored."""
    total = len(stored) + len(failed) + len(not_attempted)
    lines = [
        f"{len(failed) + len(not_attempted)} of {total} file(s) were not added to directory "
        f"asset {asset_id}."
    ]
    if stored:
        lines.append(f"Stored: {', '.join(stored)}")
    # A failed request fails all the files of its batch with the same error: show it once.
    by_error: dict[int, tuple[Exception, list[str]]] = {}
    for path, error in failed.items():
        by_error.setdefault(id(error), (error, []))[1].append(path)
    lines.append("Failed:")
    lines.extend(
        f"  {', '.join(paths)}: " + str(error).replace("\n", "\n    ")
        for error, paths in by_error.values()
    )
    if not_attempted:
        lines.append(f"Not attempted: {', '.join(not_attempted)}")
    lines.append("Call add_directory_files again with the failed and not attempted files only.")
    return DirectoryAddFilesError(
        "\n".join(lines), stored=stored, failed=failed, not_attempted=not_attempted
    )
