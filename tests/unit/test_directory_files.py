import hashlib
import threading
import uuid
from pathlib import Path

import httpx
import pytest

from entitysdk import directory_files as test_module
from entitysdk.config import S3_SINGLE_PUT_MAX_SIZE
from entitysdk.directory_files import LocalFile, PresignedUpload
from entitysdk.exception import DirectoryAddFilesError, EntitySDKError
from entitysdk.models.asset import Asset
from entitysdk.schemas.asset import DirectoryAddFile, DirectoryAddFilesResponse
from entitysdk.types import AssetLabel, ContentType
from entitysdk.utils.http import (
    ConnectError,
    ConnectTimeout,
    HTTPClient,
    PoolTimeout,
    ReadError,
    ReadTimeout,
    RemoteProtocolError,
    WriteError,
    WriteTimeout,
)

S3 = "http://s3.test"


@pytest.fixture(autouse=True)
def _no_backoff(monkeypatch):
    monkeypatch.setattr("entitysdk.utils.execution.time.sleep", lambda _delay: None)


@pytest.fixture
def http_client():
    with HTTPClient() as client:
        yield client


def _local(tmp_path: Path, path: str, data: bytes) -> LocalFile:
    local_path = tmp_path / uuid.uuid4().hex
    local_path.write_bytes(data)
    return LocalFile(
        path=path,
        local_path=local_path,
        size=len(data),
        sha256_digest=hashlib.sha256(data).hexdigest(),
    )


def _signed_headers(size: int) -> dict[str, str]:
    return {
        "If-None-Match": "*",
        "Content-Length": str(size),
        "Content-Type": "text/plain",
        "Content-Disposition": "attachment",
        "x-amz-checksum-sha256": "abc123==",
    }


def _upload(tmp_path: Path, path: str, data: bytes = b"data") -> PresignedUpload:
    return PresignedUpload(
        file=_local(tmp_path, path, data),
        url=f"{S3}/{path}",
        headers=_signed_headers(len(data)),
    )


def _directory_asset() -> Asset:
    return Asset(
        id=uuid.uuid4(),
        path="files",
        full_path="internal/files",
        is_directory=True,
        content_type=ContentType.application_vnd_directory,
        size=-1,
        status="created",
        meta={},
        sha256_digest=None,
        label=AssetLabel.research_log_files,
        storage_type="aws_s3_internal",
    )


def _added(files: dict[str, str], headers: dict[str, dict[str, str]]) -> DirectoryAddFilesResponse:
    return DirectoryAddFilesResponse(
        asset=_directory_asset(),
        files={Path(k): v for k, v in files.items()},
        headers={Path(k): v for k, v in headers.items()},
    )


# ---------------------------------------------------------------- LocalFile


def test_local_file_to_request(tmp_path):
    file = _local(tmp_path, "a/b.txt", b"abc")
    assert file.to_request() == DirectoryAddFile(
        path="a/b.txt", size=3, sha256_digest=hashlib.sha256(b"abc").hexdigest()
    )


# ---------------------------------------------------------------- prepare_directory_add_files


def test_prepare_hashes_and_sizes_each_file_in_order(tmp_path):
    first = tmp_path / "first.bin"
    second = tmp_path / "second.bin"
    first.write_bytes(b"12345")
    second.write_bytes(b"")
    files = test_module.prepare_directory_add_files({"z/first.bin": first, "a.bin": second})
    assert files == [
        LocalFile(
            path="z/first.bin",
            local_path=first,
            size=5,
            sha256_digest=hashlib.sha256(b"12345").hexdigest(),
        ),
        LocalFile(
            path="a.bin",
            local_path=second,
            size=0,
            sha256_digest=hashlib.sha256(b"").hexdigest(),
        ),
    ]


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        ("a.txt", "a.txt"),
        ("a/b.txt", "a/b.txt"),
        ("a//b.txt", "a/b.txt"),
        ("a/./b.txt", "a/b.txt"),
        ("./a.txt", "a.txt"),
        ("figs/", "figs"),
        (Path("x/y.txt"), "x/y.txt"),
    ],
)
def test_prepare_normalizes_paths(tmp_path, given, expected):
    local = tmp_path / "f"
    local.write_bytes(b"x")
    assert [f.path for f in test_module.prepare_directory_add_files({given: local})] == [expected]


def test_prepare_accepts_str_local_paths(tmp_path):
    local = tmp_path / "f"
    local.write_bytes(b"x")
    [file] = test_module.prepare_directory_add_files({"a.txt": str(local)})
    assert file.local_path == local


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("figs", "figs/"),
        ("a/b", "a/./b"),
        ("a/b", "a//b"),
        ("a.txt", "./a.txt"),
        ("x/y", Path("x/y")),
    ],
)
def test_prepare_rejects_paths_that_name_the_same_file(tmp_path, first, second):
    local = tmp_path / "f"
    local.write_bytes(b"x")
    with pytest.raises(EntitySDKError, match="These paths name the same file") as exc:
        test_module.prepare_directory_add_files({first: local, second: local})
    assert repr(str(first)) in str(exc.value)
    assert repr(str(second)) in str(exc.value)


def test_prepare_lists_every_group_of_duplicates(tmp_path):
    local = tmp_path / "f"
    local.write_bytes(b"x")
    with pytest.raises(EntitySDKError) as exc:
        test_module.prepare_directory_add_files(
            {"a": local, "a/": local, "b/c": local, "b//c": local, "ok": local}
        )
    assert str(exc.value) == "These paths name the same file: 'a', 'a/'; 'b/c', 'b//c'"


@pytest.mark.parametrize(
    "paths",
    [
        ["a", "a/b.txt"],
        ["a/b", "a/b/c/d.txt"],
        ["a/b/c.txt", "a/b"],
        ["a/", "a/b.txt"],
    ],
)
def test_prepare_rejects_a_path_that_is_also_a_folder(tmp_path, paths):
    local = tmp_path / "f"
    local.write_bytes(b"x")
    with pytest.raises(EntitySDKError, match="both a file and a folder"):
        test_module.prepare_directory_add_files(dict.fromkeys(paths, local))


@pytest.mark.parametrize(
    ("path", "match"),
    [
        ("", "must be relative"),
        (".", "must be relative"),
        ("/abs.txt", "must be relative"),
        ("../up.txt", "must not contain '..'"),
        ("a/../b.txt", "must not contain '..'"),
        ("a\x00b.txt", "Control characters"),
        ("a/\nb.txt", "Control characters"),
    ],
)
def test_prepare_rejects_invalid_paths(tmp_path, path, match):
    local = tmp_path / "f"
    local.write_bytes(b"x")
    with pytest.raises(EntitySDKError, match=match):
        test_module.prepare_directory_add_files({path: local})


def test_prepare_validates_every_path_before_reading_any_file(tmp_path):
    # The invalid path comes after a missing file: the path error wins, so nothing is read.
    with pytest.raises(EntitySDKError, match="must be relative"):
        test_module.prepare_directory_add_files(
            {"ok.txt": tmp_path / "missing", "/abs.txt": tmp_path / "missing"}
        )


def test_prepare_raises_for_a_missing_local_file(tmp_path):
    with pytest.raises(FileNotFoundError):
        test_module.prepare_directory_add_files({"a.txt": tmp_path / "missing"})


def test_prepare_raises_for_a_local_directory(tmp_path):
    with pytest.raises(IsADirectoryError):
        test_module.prepare_directory_add_files({"a.txt": tmp_path})


def test_prepare_returns_nothing_for_no_paths():
    assert test_module.prepare_directory_add_files({}) == []


def test_prepare_refuses_a_file_over_one_put(tmp_path, monkeypatch):
    local = tmp_path / "big"
    local.write_bytes(b"123")
    monkeypatch.setattr(test_module, "S3_SINGLE_PUT_MAX_SIZE", 2)
    with pytest.raises(EntitySDKError, match="big.bin is 3 bytes.*at most 2 bytes"):
        test_module.prepare_directory_add_files({"big.bin": local})


def test_prepare_accepts_a_file_of_exactly_one_put(tmp_path, monkeypatch):
    local = tmp_path / "big"
    local.write_bytes(b"12")
    monkeypatch.setattr(test_module, "S3_SINGLE_PUT_MAX_SIZE", 2)
    [file] = test_module.prepare_directory_add_files({"big.bin": local})
    assert file.size == 2


def test_single_put_limit_is_five_gib():
    assert S3_SINGLE_PUT_MAX_SIZE == 5 * 1024**3
    assert test_module.S3_SINGLE_PUT_MAX_SIZE == S3_SINGLE_PUT_MAX_SIZE


# ---------------------------------------------------------------- pair_presigned_uploads


def test_pair_matches_each_file_with_its_url_and_headers(tmp_path):
    first = _local(tmp_path, "a.txt", b"a")
    second = _local(tmp_path, "d/b.txt", b"bb")
    added = _added(
        files={"a.txt": f"{S3}/a", "d/b.txt": f"{S3}/b"},
        headers={"a.txt": _signed_headers(1), "d/b.txt": _signed_headers(2)},
    )
    uploads = test_module.pair_presigned_uploads([first, second], added)
    assert uploads == [
        PresignedUpload(file=first, url=f"{S3}/a", headers=_signed_headers(1)),
        PresignedUpload(file=second, url=f"{S3}/b", headers=_signed_headers(2)),
    ]
    # The headers are copied: changing them doesn't change the response.
    uploads[0].headers["X"] = "y"
    assert "X" not in added.headers[Path("a.txt")]


@pytest.mark.parametrize("header", ["content-length", "CONTENT-LENGTH", "Content-length"])
def test_pair_reads_content_length_case_insensitively(tmp_path, header):
    file = _local(tmp_path, "a.txt", b"abc")
    headers = {header: "3", "Content-Type": "text/plain"}
    added = _added(files={"a.txt": f"{S3}/a"}, headers={"a.txt": headers})
    [upload] = test_module.pair_presigned_uploads([file], added)
    assert upload.headers == headers


@pytest.mark.parametrize(
    ("files", "headers"),
    [
        ({}, {}),
        ({"a.txt": f"{S3}/a"}, {}),
        ({}, {"a.txt": _signed_headers(1)}),
        ({"other.txt": f"{S3}/a"}, {"other.txt": _signed_headers(1)}),
    ],
)
def test_pair_rejects_a_missing_link(tmp_path, files, headers):
    file = _local(tmp_path, "a.txt", b"a")
    with pytest.raises(EntitySDKError, match="did not return an upload link for a.txt"):
        test_module.pair_presigned_uploads([file], _added(files=files, headers=headers))


@pytest.mark.parametrize(
    ("headers", "match"),
    [
        ({"Content-Type": "text/plain"}, "Content-Length None, expected 1"),
        ({"Content-Length": "2"}, "Content-Length '2', expected 1"),
        ({"Content-Length": "abc"}, "Content-Length 'abc', expected 1"),
        ({"Content-Length": " 1"}, "Content-Length ' 1', expected 1"),
    ],
)
def test_pair_rejects_a_wrong_content_length(tmp_path, headers, match):
    file = _local(tmp_path, "a.txt", b"a")
    added = _added(files={"a.txt": f"{S3}/a"}, headers={"a.txt": headers})
    with pytest.raises(EntitySDKError, match=match):
        test_module.pair_presigned_uploads([file], added)


# ---------------------------------------------------------------- _put_presigned_file


def test_put_sends_the_signed_headers_and_a_fixed_length_body(tmp_path, httpx_mock, http_client):
    data = b"x" * (test_module.STREAM_DATA_BUFFER_SIZE * 2 + 7)
    upload = _upload(tmp_path, "d/a.bin", data)
    seen: list[httpx.Request] = []

    def _put(request):
        seen.append(request)
        return httpx.Response(200)

    httpx_mock.add_callback(_put, method="PUT", url=upload.url)
    test_module._put_presigned_file(upload, http_client)

    [request] = seen
    for key, value in upload.headers.items():
        assert request.headers[key] == value
    assert "transfer-encoding" not in request.headers
    assert "authorization" not in request.headers
    assert request.content == data


@pytest.mark.parametrize(
    "error",
    [ConnectError, ConnectTimeout, PoolTimeout, WriteError, WriteTimeout],
)
def test_put_retries_errors_after_which_nothing_is_stored(tmp_path, httpx_mock, http_client, error):
    upload = _upload(tmp_path, "a.txt", b"abc")
    bodies: list[bytes] = []

    def _put(request):
        bodies.append(request.read())
        if len(bodies) < 3:
            raise error("transient")
        return httpx.Response(200)

    httpx_mock.add_callback(_put, method="PUT", url=upload.url)
    test_module._put_presigned_file(upload, http_client)
    # Each attempt sends the whole file again.
    assert bodies == [b"abc"] * 3


@pytest.mark.parametrize("error", [ReadError, ReadTimeout, RemoteProtocolError])
def test_put_does_not_retry_errors_after_which_the_object_may_be_stored(
    tmp_path, httpx_mock, http_client, error
):
    upload = _upload(tmp_path, "a.txt")
    attempts = 0

    def _put(_request):
        nonlocal attempts
        attempts += 1
        raise error("lost response")

    httpx_mock.add_callback(_put, method="PUT", url=upload.url)
    with pytest.raises(EntitySDKError, match="Failed to upload a.txt") as exc:
        test_module._put_presigned_file(upload, http_client)
    assert attempts == 1
    assert isinstance(exc.value.__cause__, error)


def test_put_gives_up_after_max_attempts(tmp_path, httpx_mock, http_client):
    upload = _upload(tmp_path, "a.txt")
    attempts = 0

    def _put(_request):
        nonlocal attempts
        attempts += 1
        raise WriteError("reset")

    httpx_mock.add_callback(_put, method="PUT", url=upload.url)
    with pytest.raises(EntitySDKError, match="Failed to upload a.txt: WriteError"):
        test_module._put_presigned_file(upload, http_client)
    assert attempts == test_module.MAX_ATTEMPTS


def test_retriable_exceptions_exclude_read_side_errors():
    assert set(test_module.RETRIABLE_EXCEPTIONS) == {
        ConnectError,
        ConnectTimeout,
        PoolTimeout,
        WriteError,
        WriteTimeout,
    }


@pytest.mark.parametrize(
    ("status_code", "hint"),
    [
        (403, "The upload link may have expired. Add this file again."),
        (412, "The path was created before this upload finished"),
        (400, None),
        (500, None),
    ],
)
def test_put_reports_http_errors(tmp_path, httpx_mock, http_client, status_code, hint):
    upload = _upload(tmp_path, "d/a.txt")
    httpx_mock.add_response(method="PUT", url=upload.url, status_code=status_code, text="body")
    with pytest.raises(EntitySDKError) as exc:
        test_module._put_presigned_file(upload, http_client)
    message = str(exc.value)
    assert message.startswith(f"Failed to upload d/a.txt: HTTP {status_code}\nbody")
    if hint:
        assert hint in message
    else:
        assert message == f"Failed to upload d/a.txt: HTTP {status_code}\nbody"


def test_put_does_not_retry_http_errors(tmp_path, httpx_mock, http_client):
    upload = _upload(tmp_path, "a.txt")
    attempts = 0

    def _put(_request):
        nonlocal attempts
        attempts += 1
        return httpx.Response(503)

    httpx_mock.add_callback(_put, method="PUT", url=upload.url)
    with pytest.raises(EntitySDKError, match="HTTP 503"):
        test_module._put_presigned_file(upload, http_client)
    assert attempts == 1


def test_put_explains_a_412_after_a_retried_write(tmp_path, httpx_mock, http_client):
    upload = _upload(tmp_path, "a.txt")
    attempts = 0

    def _put(_request):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise WriteTimeout("slow")
        return httpx.Response(412, text="exists")

    httpx_mock.add_callback(_put, method="PUT", url=upload.url)
    with pytest.raises(EntitySDKError) as exc:
        test_module._put_presigned_file(upload, http_client)
    assert attempts == 2
    assert "An earlier attempt of this upload may have stored it" in str(exc.value)
    assert "were not written" not in str(exc.value)


# ---------------------------------------------------------------- upload_presigned_files


@pytest.mark.parametrize("max_concurrency", [1, 2, 10])
def test_upload_presigned_files_uploads_every_file(
    tmp_path, httpx_mock, http_client, max_concurrency
):
    uploads = [_upload(tmp_path, f"f{i}.txt", f"{i}".encode()) for i in range(5)]
    received: dict[str, bytes] = {}

    def _put(request):
        received[request.url.path] = request.content
        return httpx.Response(200)

    for upload in uploads:
        httpx_mock.add_callback(_put, method="PUT", url=upload.url)
    failed = test_module.upload_presigned_files(
        uploads, http_client=http_client, max_concurrency=max_concurrency
    )
    assert failed == {}
    assert received == {f"/f{i}.txt": f"{i}".encode() for i in range(5)}


@pytest.mark.parametrize("max_concurrency", [1, 3])
def test_upload_presigned_files_tries_every_file_and_returns_each_failure(
    tmp_path, httpx_mock, http_client, max_concurrency
):
    uploads = [_upload(tmp_path, f"f{i}.txt") for i in range(5)]
    tried: list[str] = []
    lock = threading.Lock()

    def _put(request):
        with lock:
            tried.append(request.url.path)
        if request.url.path in {"/f0.txt", "/f3.txt"}:
            return httpx.Response(403, text="expired")
        return httpx.Response(200)

    for upload in uploads:
        httpx_mock.add_callback(_put, method="PUT", url=upload.url)
    failed = test_module.upload_presigned_files(
        uploads, http_client=http_client, max_concurrency=max_concurrency
    )
    assert sorted(tried) == [f"/f{i}.txt" for i in range(5)]
    assert set(failed) == {"f0.txt", "f3.txt"}
    assert all(isinstance(error, EntitySDKError) for error in failed.values())
    assert "HTTP 403" in str(failed["f0.txt"])


@pytest.mark.parametrize("max_concurrency", [1, 2])
def test_upload_presigned_files_returns_unexpected_errors_too(
    tmp_path, httpx_mock, http_client, max_concurrency
):
    good = _upload(tmp_path, "good.txt")
    gone = _upload(tmp_path, "gone.txt")
    gone.file.local_path.unlink()
    httpx_mock.add_response(method="PUT", url=good.url)
    httpx_mock.add_response(method="PUT", url=gone.url)
    failed = test_module.upload_presigned_files(
        [gone, good], http_client=http_client, max_concurrency=max_concurrency
    )
    assert list(failed) == ["gone.txt"]
    assert isinstance(failed["gone.txt"], FileNotFoundError)


def test_upload_presigned_files_runs_uploads_at_the_same_time(tmp_path, httpx_mock, http_client):
    uploads = [_upload(tmp_path, f"f{i}.txt") for i in range(3)]
    barrier = threading.Barrier(3, timeout=5)

    def _put(_request):
        barrier.wait()  # fails unless the three uploads run at once
        return httpx.Response(200)

    for upload in uploads:
        httpx_mock.add_callback(_put, method="PUT", url=upload.url)
    assert (
        test_module.upload_presigned_files(uploads, http_client=http_client, max_concurrency=3)
        == {}
    )


def test_upload_presigned_files_with_no_uploads(http_client):
    assert test_module.upload_presigned_files([], http_client=http_client, max_concurrency=4) == {}


# ---------------------------------------------------------------- directory_add_files_error


def test_directory_add_files_error_lists_every_outcome():
    asset_id = uuid.uuid4()
    upload_error = EntitySDKError("Failed to upload b.txt: HTTP 403\nexpired")
    error = test_module.directory_add_files_error(
        asset_id=asset_id,
        stored=["a.txt"],
        failed={"b.txt": upload_error},
        not_attempted=["c.txt", "d.txt"],
    )
    assert isinstance(error, DirectoryAddFilesError)
    assert isinstance(error, EntitySDKError)
    assert error.stored == ["a.txt"]
    assert error.failed == {"b.txt": upload_error}
    assert error.not_attempted == ["c.txt", "d.txt"]
    assert str(error) == (
        f"3 of 4 file(s) were not added to directory asset {asset_id}.\n"
        "Stored: a.txt\n"
        "Failed:\n"
        "  b.txt: Failed to upload b.txt: HTTP 403\n"
        "    expired\n"
        "Not attempted: c.txt, d.txt\n"
        "Call add_directory_files again with the failed and not attempted files only."
    )


def test_directory_add_files_error_shows_a_shared_error_once():
    asset_id = uuid.uuid4()
    request_error = EntitySDKError("HTTP error 409")
    other = EntitySDKError("HTTP 400")
    error = test_module.directory_add_files_error(
        asset_id=asset_id,
        stored=[],
        failed={"a": request_error, "b": request_error, "c": other},
        not_attempted=[],
    )
    assert str(error) == (
        f"3 of 3 file(s) were not added to directory asset {asset_id}.\n"
        "Failed:\n"
        "  a, b: HTTP error 409\n"
        "  c: HTTP 400\n"
        "Call add_directory_files again with the failed and not attempted files only."
    )


class _Abort(BaseException):
    """An error that is not an ``Exception``, like ``KeyboardInterrupt`` or ``gevent.Timeout``."""


@pytest.mark.parametrize("max_concurrency", [1, 3])
def test_upload_presigned_files_raises_errors_that_are_not_exceptions(
    tmp_path, http_client, monkeypatch, max_concurrency
):
    uploads = [_upload(tmp_path, f"f{i}.txt") for i in range(3)]
    tried: list[str] = []
    lock = threading.Lock()

    def _put(upload, _http_client):
        with lock:
            tried.append(upload.file.path)
        if upload.file.path == "f0.txt":
            raise _Abort

    monkeypatch.setattr(test_module, "_put_presigned_file", _put)
    with pytest.raises(_Abort):
        test_module.upload_presigned_files(
            uploads, http_client=http_client, max_concurrency=max_concurrency
        )
    assert "f0.txt" in tried


def test_upload_presigned_files_finishes_the_other_uploads_before_raising(
    tmp_path, http_client, monkeypatch
):
    # In a thread pool the other uploads of the batch still run to the end, then the error
    # that is not an Exception is raised again instead of the file being reported as stored.
    uploads = [_upload(tmp_path, f"f{i}.txt") for i in range(3)]
    finished: list[str] = []
    lock = threading.Lock()

    def _put(upload, _http_client):
        if upload.file.path == "f1.txt":
            raise _Abort
        with lock:
            finished.append(upload.file.path)

    monkeypatch.setattr(test_module, "_put_presigned_file", _put)
    with pytest.raises(_Abort):
        test_module.upload_presigned_files(uploads, http_client=http_client, max_concurrency=3)
    assert sorted(finished) == ["f0.txt", "f2.txt"]


def test_try_put_returns_an_exception_and_none_on_success(tmp_path, http_client, monkeypatch):
    upload = _upload(tmp_path, "a.txt")
    error = EntitySDKError("boom")

    def _fail(_upload, _http_client):
        raise error

    monkeypatch.setattr(test_module, "_put_presigned_file", _fail)
    assert test_module._try_put(upload, http_client) is error
    monkeypatch.setattr(test_module, "_put_presigned_file", lambda _upload, _http_client: None)
    assert test_module._try_put(upload, http_client) is None
