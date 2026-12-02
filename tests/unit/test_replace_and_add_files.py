import hashlib
import io
import json
import re
import uuid
from pathlib import Path

import httpx
import pytest
from pydantic import ValidationError

from entitysdk.config import settings
from entitysdk.exception import EntitySDKError
from entitysdk.models.asset import Asset
from entitysdk.models.entity import Entity
from entitysdk.schemas.asset import DirectoryAddFile, DirectoryAddFilesRequest
from entitysdk.types import AssetLabel, ContentType
from entitysdk.utils.http import ConnectError, WriteError

OLD_DIGEST = "ab" * 32


def _file_asset(asset_id, **overrides):
    data = {
        "id": str(asset_id),
        "path": "log.md",
        "full_path": "internal/log.md",
        "is_directory": False,
        "content_type": ContentType.text_markdown,
        "size": 5,
        "status": "created",
        "meta": {},
        "sha256_digest": hashlib.sha256(b"hello").hexdigest(),
        "label": AssetLabel.research_log_document,
        "storage_type": "aws_s3_internal",
    }
    return data | overrides


def _directory_asset(asset_id):
    return {
        "id": str(asset_id),
        "path": "files",
        "full_path": "internal/files",
        "is_directory": True,
        "content_type": ContentType.application_vnd_directory,
        "size": -1,
        "status": "created",
        "meta": {},
        "sha256_digest": None,
        "label": AssetLabel.research_log_files,
        "storage_type": "aws_s3_internal",
    }


def _signed_headers(path: str, size: int) -> dict[str, str]:
    return {
        "If-None-Match": "*",
        "Content-Length": str(size),
        "Content-Type": "text/plain",
        "Content-Disposition": f"attachment; filename*=UTF-8''{Path(path).name}",
        "x-amz-checksum-sha256": "abc123==",
    }


def test_replace_file_sends_if_match_on_the_admin_route(
    tmp_path, client, httpx_mock, api_url, request_headers_no_context
):
    entity_id = uuid.uuid4()
    asset_id = uuid.uuid4()
    path = tmp_path / "note.md"
    path.write_bytes(b"hello")
    updated = _file_asset(asset_id)

    def _put(request: httpx.Request) -> httpx.Response:
        assert "project-id" not in request.headers
        assert "virtual-lab-id" not in request.headers
        assert request.headers["authorization"] == request_headers_no_context["Authorization"]
        assert request.headers["if-match"] == f'"{OLD_DIGEST}"'
        assert b'filename="note.md"' in request.content
        assert b"text/markdown" in request.content
        assert b"hello" in request.content
        return httpx.Response(200, json=updated)

    httpx_mock.add_callback(
        _put,
        method="PUT",
        url=f"{api_url}/admin/entity/{entity_id}/assets/{asset_id}",
    )

    res = client.replace_file(
        entity_id=entity_id,
        entity_type=Entity,
        asset_id=asset_id,
        file_path=path,
        file_content_type=ContentType.text_markdown,
        expected_sha256=f'"{OLD_DIGEST.upper()}"',
    )

    assert res == Asset.model_validate(updated)


def test_replace_content_accepts_an_empty_body(
    client, httpx_mock, api_url, request_headers_no_context
):
    entity_id = uuid.uuid4()
    asset_id = uuid.uuid4()
    updated = _file_asset(asset_id, size=0, sha256_digest=hashlib.sha256(b"").hexdigest())

    httpx_mock.add_response(
        method="PUT",
        url=f"{api_url}/admin/entity/{entity_id}/assets/{asset_id}",
        match_headers=request_headers_no_context | {"If-Match": f'"{OLD_DIGEST}"'},
        match_files={"file": ("log.md", b"", "text/markdown")},
        json=updated,
    )

    res = client.replace_content(
        entity_id=entity_id,
        entity_type=Entity,
        asset_id=asset_id,
        file_content=b"",
        file_name="log.md",
        file_content_type="text/markdown",
        expected_sha256=OLD_DIGEST,
    )
    assert res.size == 0
    assert res.id == asset_id


@pytest.mark.parametrize(
    "digest",
    ["abc", "zz" * 32, f'W/"{OLD_DIGEST}"', f"{OLD_DIGEST}, {OLD_DIGEST}"],
)
def test_replace_file_rejects_a_bad_digest(tmp_path, client, digest):
    path = tmp_path / "note.md"
    path.write_bytes(b"hello")
    with pytest.raises(EntitySDKError, match="SHA-256"):
        client.replace_file(
            entity_id=uuid.uuid4(),
            entity_type=Entity,
            asset_id=uuid.uuid4(),
            file_path=path,
            file_content_type=ContentType.text_markdown,
            expected_sha256=digest,
        )


def test_replace_file_rejects_a_file_over_the_small_upload_limit(tmp_path, client, monkeypatch):
    path = tmp_path / "note.md"
    path.write_bytes(b"hello")
    monkeypatch.setattr(
        "entitysdk.core.get_filesize", lambda _path: settings.asset_post_max_size + 1
    )
    with pytest.raises(EntitySDKError, match="at most"):
        client.replace_file(
            entity_id=uuid.uuid4(),
            entity_type=Entity,
            asset_id=uuid.uuid4(),
            file_path=path,
            file_content_type=ContentType.text_markdown,
            expected_sha256=OLD_DIGEST,
        )


def test_replace_content_rejects_a_nested_file_name(client):
    with pytest.raises(EntitySDKError, match="Invalid file name"):
        client.replace_content(
            entity_id=uuid.uuid4(),
            entity_type=Entity,
            asset_id=uuid.uuid4(),
            file_content=b"hello",
            file_name="notes/log.md",
            file_content_type=ContentType.text_markdown,
            expected_sha256=OLD_DIGEST,
        )


def test_add_directory_files_uploads_with_the_signed_headers(
    tmp_path, client, httpx_mock, api_url, request_headers
):
    entity_id = uuid.uuid4()
    asset_id = uuid.uuid4()
    figure = tmp_path / "rate.png"
    empty = tmp_path / "empty.txt"
    figure.write_bytes(b"png")
    empty.write_bytes(b"")
    files = {"figures/rate.png": figure, "empty.txt": empty}
    puts: list[httpx.Request] = []

    def _post(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        payload_files = {}
        payload_headers = {}
        for item in body["files"]:
            payload_files[item["path"]] = f"http://s3.test/{item['path']}"
            payload_headers[item["path"]] = _signed_headers(item["path"], item["size"])
        return httpx.Response(
            200,
            json={
                "asset": _directory_asset(asset_id),
                "files": payload_files,
                "headers": payload_headers,
            },
        )

    def _put(request: httpx.Request) -> httpx.Response:
        puts.append(request)
        return httpx.Response(200)

    httpx_mock.add_callback(
        _post,
        method="POST",
        url=f"{api_url}/entity/{entity_id}/assets/{asset_id}/directory/add",
        match_headers=request_headers,
        match_json={
            "files": [
                {
                    "path": "figures/rate.png",
                    "size": 3,
                    "sha256_digest": hashlib.sha256(b"png").hexdigest(),
                },
                {
                    "path": "empty.txt",
                    "size": 0,
                    "sha256_digest": hashlib.sha256(b"").hexdigest(),
                },
            ]
        },
    )
    httpx_mock.add_callback(_put, method="PUT", url=re.compile(r"http://s3\.test/.*"))

    res = client.add_directory_files(
        entity_id=entity_id,
        entity_type=Entity,
        asset_id=asset_id,
        paths=files,
        max_concurrency=2,
    )

    assert res.id == asset_id
    assert res.is_directory is True
    uploaded = {request.url.path: request for request in puts}
    figure_upload = uploaded["/figures/rate.png"]
    assert figure_upload.headers["if-none-match"] == "*"
    assert figure_upload.headers["content-length"] == "3"
    assert figure_upload.headers["content-type"] == "text/plain"
    assert figure_upload.headers["content-disposition"] == "attachment; filename*=UTF-8''rate.png"
    assert figure_upload.headers["x-amz-checksum-sha256"] == "abc123=="
    assert "transfer-encoding" not in figure_upload.headers
    assert "authorization" not in figure_upload.headers
    assert figure_upload.content == b"png"

    empty_upload = uploaded["/empty.txt"]
    assert empty_upload.headers["content-length"] == "0"
    assert empty_upload.content == b""


def test_add_directory_files_batches_requests(
    tmp_path, client, httpx_mock, api_url, request_headers
):
    entity_id = uuid.uuid4()
    asset_id = uuid.uuid4()
    paths = {}
    for index in range(settings.directory_add_files_max + 1):
        local = tmp_path / f"f{index}.txt"
        local.write_bytes(b"x")
        paths[f"f{index}.txt"] = local
    post_sizes: list[int] = []
    puts: list[str] = []

    def _post(request: httpx.Request) -> httpx.Response:
        files = json.loads(request.content)["files"]
        post_sizes.append(len(files))
        return httpx.Response(
            200,
            json={
                "asset": _directory_asset(asset_id),
                "files": {item["path"]: f"http://s3.test/{item['path']}" for item in files},
                "headers": {
                    item["path"]: _signed_headers(item["path"], item["size"]) for item in files
                },
            },
        )

    def _put(request: httpx.Request) -> httpx.Response:
        puts.append(request.url.path)
        return httpx.Response(200)

    httpx_mock.add_callback(
        _post,
        method="POST",
        url=f"{api_url}/entity/{entity_id}/assets/{asset_id}/directory/add",
        match_headers=request_headers,
    )
    httpx_mock.add_callback(_put, method="PUT", url=re.compile(r"http://s3\.test/.*"))

    client.add_directory_files(
        entity_id=entity_id,
        entity_type=Entity,
        asset_id=asset_id,
        paths=paths,
        max_concurrency=1,
    )

    assert post_sizes == [settings.directory_add_files_max, 1]
    assert len(puts) == settings.directory_add_files_max + 1


def test_add_directory_files_rejects_a_path_that_is_also_a_folder(tmp_path, client):
    first = tmp_path / "a"
    second = tmp_path / "b.txt"
    first.write_bytes(b"a")
    second.write_bytes(b"b")
    with pytest.raises(EntitySDKError, match="both a file and a folder"):
        client.add_directory_files(
            entity_id=uuid.uuid4(),
            entity_type=Entity,
            asset_id=uuid.uuid4(),
            paths={Path("a"): first, Path("a/b.txt"): second},
        )


def test_add_directory_files_rejects_parent_traversal(tmp_path, client):
    local = tmp_path / "secret.txt"
    local.write_bytes(b"x")
    with pytest.raises(EntitySDKError, match="relative"):
        client.add_directory_files(
            entity_id=uuid.uuid4(),
            entity_type=Entity,
            asset_id=uuid.uuid4(),
            paths={Path("../secret.txt"): local},
        )


def test_add_directory_files_requires_a_file(client):
    with pytest.raises(EntitySDKError, match="At least one file"):
        client.add_directory_files(
            entity_id=uuid.uuid4(),
            entity_type=Entity,
            asset_id=uuid.uuid4(),
            paths={},
        )


@pytest.mark.parametrize(
    ("status_code", "message"),
    [(403, "expired"), (412, "were not written")],
)
def test_add_directory_files_reports_a_storage_refusal(
    tmp_path, client, httpx_mock, api_url, request_headers, status_code, message
):
    entity_id = uuid.uuid4()
    asset_id = uuid.uuid4()
    local = tmp_path / "rate.png"
    local.write_bytes(b"png")
    relative = "figures/rate.png"
    url = f"http://s3.test/{relative}"
    httpx_mock.add_response(
        method="POST",
        url=f"{api_url}/entity/{entity_id}/assets/{asset_id}/directory/add",
        match_headers=request_headers,
        json={
            "asset": _directory_asset(asset_id),
            "files": {relative: url},
            "headers": {relative: _signed_headers(relative, 3)},
        },
    )
    httpx_mock.add_response(method="PUT", url=url, status_code=status_code, text="nope")

    with pytest.raises(EntitySDKError, match=message):
        client.add_directory_files(
            entity_id=entity_id,
            entity_type=Entity,
            asset_id=asset_id,
            paths={relative: local},
        )


def test_add_directory_files_retries_a_connection_error(
    tmp_path, client, httpx_mock, api_url, request_headers, monkeypatch
):
    monkeypatch.setattr("entitysdk.utils.execution.time.sleep", lambda _delay: None)
    entity_id = uuid.uuid4()
    asset_id = uuid.uuid4()
    local = tmp_path / "rate.png"
    local.write_bytes(b"png")
    relative = "figures/rate.png"
    url = f"http://s3.test/{relative}"
    httpx_mock.add_response(
        method="POST",
        url=f"{api_url}/entity/{entity_id}/assets/{asset_id}/directory/add",
        match_headers=request_headers,
        json={
            "asset": _directory_asset(asset_id),
            "files": {relative: url},
            "headers": {relative: _signed_headers(relative, 3)},
        },
    )
    attempts = 0

    def _put(_request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise ConnectError("down")
        return httpx.Response(200)

    httpx_mock.add_callback(_put, method="PUT", url=url)

    client.add_directory_files(
        entity_id=entity_id,
        entity_type=Entity,
        asset_id=asset_id,
        paths={relative: local},
    )
    assert attempts == 2


def test_add_directory_files_does_not_retry_after_the_body_may_have_been_sent(
    tmp_path, client, httpx_mock, api_url, request_headers
):
    entity_id = uuid.uuid4()
    asset_id = uuid.uuid4()
    local = tmp_path / "rate.png"
    local.write_bytes(b"png")
    relative = "figures/rate.png"
    url = f"http://s3.test/{relative}"
    httpx_mock.add_response(
        method="POST",
        url=f"{api_url}/entity/{entity_id}/assets/{asset_id}/directory/add",
        match_headers=request_headers,
        json={
            "asset": _directory_asset(asset_id),
            "files": {relative: url},
            "headers": {relative: _signed_headers(relative, 3)},
        },
    )
    attempts = 0

    def _put(_request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        raise WriteError("reset")

    httpx_mock.add_callback(_put, method="PUT", url=url)

    with pytest.raises(EntitySDKError, match="Failed to upload figures/rate.png"):
        client.add_directory_files(
            entity_id=entity_id,
            entity_type=Entity,
            asset_id=asset_id,
            paths={relative: local},
        )
    assert attempts == 1


def test_replace_content_rejects_content_over_the_small_upload_limit(client, monkeypatch):
    monkeypatch.setattr(settings, "asset_post_max_size", 2)
    with pytest.raises(EntitySDKError, match="at most"):
        client.replace_content(
            entity_id=uuid.uuid4(),
            entity_type=Entity,
            asset_id=uuid.uuid4(),
            file_content=b"hello",
            file_name="log.md",
            file_content_type=ContentType.text_markdown,
            expected_sha256=OLD_DIGEST,
        )


def test_replace_content_skips_size_check_for_a_non_seekable_stream(
    client, httpx_mock, api_url, request_headers_no_context
):
    entity_id = uuid.uuid4()
    asset_id = uuid.uuid4()
    updated = _file_asset(asset_id)

    class NonSeekable(io.BufferedIOBase):
        def __init__(self, data: bytes):
            self._data = data

        def seekable(self):
            return False

        def readable(self):
            return True

        def read(self, size=-1):
            data, self._data = self._data, b""
            return data if size is None or size < 0 else data[:size]

    httpx_mock.add_response(
        method="PUT",
        url=f"{api_url}/admin/entity/{entity_id}/assets/{asset_id}",
        match_headers=request_headers_no_context | {"If-Match": f'"{OLD_DIGEST}"'},
        json=updated,
    )

    res = client.replace_content(
        entity_id=entity_id,
        entity_type=Entity,
        asset_id=asset_id,
        file_content=NonSeekable(b"hello"),
        file_name="log.md",
        file_content_type=ContentType.text_markdown,
        expected_sha256=OLD_DIGEST,
    )
    assert res.id == asset_id


def test_add_directory_files_rejects_max_concurrency_below_one(tmp_path, client):
    local = tmp_path / "a.txt"
    local.write_bytes(b"x")
    with pytest.raises(EntitySDKError, match="max_concurrency"):
        client.add_directory_files(
            entity_id=uuid.uuid4(),
            entity_type=Entity,
            asset_id=uuid.uuid4(),
            paths={"a.txt": local},
            max_concurrency=0,
        )


def test_add_directory_files_rejects_a_file_over_the_single_put_limit(
    tmp_path, client, monkeypatch
):
    local = tmp_path / "big.bin"
    local.write_bytes(b"x")
    monkeypatch.setattr(settings, "s3_single_put_max_size", 0)
    with pytest.raises(EntitySDKError, match="at most"):
        client.add_directory_files(
            entity_id=uuid.uuid4(),
            entity_type=Entity,
            asset_id=uuid.uuid4(),
            paths={"big.bin": local},
        )


def test_add_directory_files_rejects_a_missing_upload_link(
    tmp_path, client, httpx_mock, api_url, request_headers
):
    entity_id = uuid.uuid4()
    asset_id = uuid.uuid4()
    local = tmp_path / "a.txt"
    local.write_bytes(b"x")
    httpx_mock.add_response(
        method="POST",
        url=f"{api_url}/entity/{entity_id}/assets/{asset_id}/directory/add",
        match_headers=request_headers,
        json={"asset": _directory_asset(asset_id), "files": {}, "headers": {}},
    )
    with pytest.raises(EntitySDKError, match="did not return an upload link"):
        client.add_directory_files(
            entity_id=entity_id,
            entity_type=Entity,
            asset_id=asset_id,
            paths={"a.txt": local},
        )


def test_add_directory_files_rejects_a_content_length_mismatch(
    tmp_path, client, httpx_mock, api_url, request_headers
):
    entity_id = uuid.uuid4()
    asset_id = uuid.uuid4()
    local = tmp_path / "a.txt"
    local.write_bytes(b"x")
    relative = "a.txt"
    headers = _signed_headers(relative, 1)
    headers["Content-Length"] = "999"
    httpx_mock.add_response(
        method="POST",
        url=f"{api_url}/entity/{entity_id}/assets/{asset_id}/directory/add",
        match_headers=request_headers,
        json={
            "asset": _directory_asset(asset_id),
            "files": {relative: f"http://s3.test/{relative}"},
            "headers": {relative: headers},
        },
    )
    with pytest.raises(EntitySDKError, match="Content-Length"):
        client.add_directory_files(
            entity_id=entity_id,
            entity_type=Entity,
            asset_id=asset_id,
            paths={relative: local},
        )


@pytest.mark.parametrize(
    ("headers", "match"),
    [
        ({"Content-Type": "text/plain"}, r"Content-Length None"),
        (
            {
                "Content-Length": "abc",
                "Content-Type": "text/plain",
            },
            r"Content-Length 'abc'",
        ),
    ],
)
def test_add_directory_files_rejects_a_bad_content_length_header(
    tmp_path, client, httpx_mock, api_url, request_headers, headers, match
):
    entity_id = uuid.uuid4()
    asset_id = uuid.uuid4()
    local = tmp_path / "a.txt"
    local.write_bytes(b"x")
    relative = "a.txt"
    httpx_mock.add_response(
        method="POST",
        url=f"{api_url}/entity/{entity_id}/assets/{asset_id}/directory/add",
        match_headers=request_headers,
        json={
            "asset": _directory_asset(asset_id),
            "files": {relative: f"http://s3.test/{relative}"},
            "headers": {relative: headers},
        },
    )
    with pytest.raises(EntitySDKError, match=match):
        client.add_directory_files(
            entity_id=entity_id,
            entity_type=Entity,
            asset_id=asset_id,
            paths={relative: local},
        )


def test_add_directory_files_raises_when_prepare_returns_no_files(client, monkeypatch):
    monkeypatch.setattr("entitysdk.core.prepare_directory_add_files", lambda _paths: [])
    with pytest.raises(EntitySDKError, match="At least one file"):
        client.add_directory_files(
            entity_id=uuid.uuid4(),
            entity_type=Entity,
            asset_id=uuid.uuid4(),
            paths={"a.txt": Path("a.txt")},
        )


def test_directory_add_files_request_rejects_duplicate_paths():
    digest = OLD_DIGEST
    with pytest.raises(ValidationError, match="unique"):
        DirectoryAddFilesRequest(
            files=[
                DirectoryAddFile(path="a.png", size=1, sha256_digest=digest),
                DirectoryAddFile(path="a.png", size=1, sha256_digest=digest),
            ]
        )


def test_directory_add_files_request_rejects_a_file_and_folder_clash():
    digest = OLD_DIGEST
    with pytest.raises(ValidationError, match="both a file and a folder"):
        DirectoryAddFilesRequest(
            files=[
                DirectoryAddFile(path="a", size=1, sha256_digest=digest),
                DirectoryAddFile(path="a/b.png", size=1, sha256_digest=digest),
            ]
        )
