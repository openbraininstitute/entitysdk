import hashlib
import io
import json
import re
import threading
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import uuid4

import httpx
import pytest
from pydantic import ValidationError

from entitysdk import core as test_module
from entitysdk import models
from entitysdk.common import ProjectContext
from entitysdk.config import settings
from entitysdk.exception import (
    AssetVersionMismatchError,
    DirectoryAddFilesError,
    EntitySDKError,
)
from entitysdk.models import Asset
from entitysdk.schemas.asset import DirectoryAddFilesTransferConfig
from entitysdk.types import (
    AssetStatus,
    FetchContentStrategy,
    FetchFileStrategy,
    StorageType,
)
from entitysdk.utils.http import ConnectError, HTTPClient


@pytest.fixture
def token_manager():
    class TokenManager:
        def get_token(self):
            return "my-token"

    return TokenManager()


@pytest.fixture
def asset_file(tmp_path):
    """Create a temporary file with dummy content."""
    file_path = tmp_path / "test_asset.json"
    # 20 bytes repeated 10 times = 200 bytes
    file_path.write_bytes(b"01234567890123456789" * 10)
    return file_path


def test_get_api_version(httpx_mock, token_from_value_manager):
    api_url = "http://mock-host:8000"
    httpx_mock.add_response(
        method="GET",
        url=f"{api_url}/version",
        json={"app_name": "entitycore", "app_version": "2.0.0", "commit_sha": "def456"},
    )

    with HTTPClient() as client:
        result = test_module.get_api_version(
            api_url=api_url,
            token_manager=token_from_value_manager,
            http_client=client,
        )

    assert result.app_name == "entitycore"
    assert result.app_version == "2.0.0"
    assert result.commit_sha == "def456"


def test_upload_asset_file(asset_file, token_manager):
    transfer_config = Mock()
    transfer_config.threshold = 100

    with (
        patch("entitysdk.core.get_filesize", return_value=101, autospec=True),
        patch("entitysdk.core.upload_asset_content", autospec=True) as patched_content,
    ):
        test_module.upload_asset_file(
            api_url="my-url",
            entity_id=uuid4(),
            entity_type=models.CellMorphology,
            project_context=None,
            token_manager=token_manager,
            asset_path=asset_file,
            asset_metadata=None,
            http_client=HTTPClient(),
            admin=False,
        )
        patched_content.assert_called_once()

    with (
        patch("entitysdk.core.get_filesize", return_value=99, autospec=True),
        patch("entitysdk.core.upload_asset_content", autospec=True) as patched_content,
    ):
        test_module.upload_asset_file(
            api_url="my-url",
            entity_id=uuid4(),
            entity_type=models.CellMorphology,
            project_context=None,
            token_manager=token_manager,
            asset_path=asset_file,
            asset_metadata=None,
            transfer_config=transfer_config,
            http_client=HTTPClient(),
            admin=False,
        )
        patched_content.assert_called_once()

    with (
        patch("entitysdk.core.get_filesize", return_value=101, autospec=True),
        patch("entitysdk.core.multipart_upload_asset_file", autospec=True) as patched_file,
    ):
        test_module.upload_asset_file(
            api_url="my-url",
            entity_id=uuid4(),
            entity_type=models.CellMorphology,
            project_context=None,
            token_manager=token_manager,
            asset_path=asset_file,
            asset_metadata=None,
            transfer_config=transfer_config,
            http_client=HTTPClient(),
            admin=False,
        )
        patched_file.assert_called_once()


def test_fetch_asset_content_copy_or_download_reads_from_store_when_asset_is_provided(
    token_from_value_manager,
):
    entity_id = uuid4()
    asset_id = uuid4()
    asset = Asset(
        id=asset_id,
        path="foo.txt",
        full_path="/foo/foo.txt",
        storage_type=StorageType.aws_s3_internal,
        is_directory=False,
        content_type="text/plain",
        label="morphology",
        size=1,
        status=AssetStatus.created,
    )

    store = Mock()
    store.path_exists.return_value = True
    store.read_bytes.return_value = b"from-store"

    content = test_module.fetch_asset_content(
        api_url="http://mock-host:8000",
        entity_id=entity_id,
        entity_type=models.Entity,
        asset_or_id=asset,
        token_manager=token_from_value_manager,
        local_store=store,
        strategy=FetchContentStrategy.local_or_download,
        http_client=HTTPClient(),
        admin=False,
    )

    assert content == b"from-store"
    store.read_bytes.assert_called_once()


def test_fetch_asset_file_download_streams_to_disk(tmp_path, token_from_value_manager):
    asset_id = uuid4()
    asset = Asset(
        id=asset_id,
        path="foo.bin",
        full_path="/foo/foo.bin",
        storage_type=StorageType.aws_s3_internal,
        is_directory=False,
        content_type="text/plain",
        label="morphology",
        size=1,
        status="created",
    )

    with (
        patch(
            "entitysdk.core.fetch_asset_content", side_effect=AssertionError("should not be called")
        ),
        patch("entitysdk.core.download_asset_file", autospec=True) as download_asset_file,
    ):

        def _write(*, target_path, **_kwargs):
            target_path.write_bytes(b"abcdef")
            return target_path

        download_asset_file.side_effect = _write
        out = test_module.fetch_asset_file(
            api_url="http://mock-host:8000",
            entity_id=uuid4(),
            entity_type=models.Entity,
            asset_or_id=asset,
            output_path=tmp_path,
            token_manager=token_from_value_manager,
            strategy=FetchFileStrategy.download_only,
            http_client=HTTPClient(),
            admin=False,
        )

    assert out.read_bytes() == b"abcdef"
    download_asset_file.assert_called_once()


def test_fetch_asset_file_download_stream_sets_context_headers(tmp_path, token_from_value_manager):
    asset_id = uuid4()
    asset = Asset(
        id=asset_id,
        path="foo.txt",
        full_path="/foo/foo.txt",
        storage_type=StorageType.aws_s3_internal,
        is_directory=False,
        content_type="text/plain",
        label="morphology",
        size=1,
        status="created",
    )

    ctx = ProjectContext(
        project_id="f373e771-3a2f-4f45-ab59-0955efd7b1f4",
        virtual_lab_id="ff888f05-f314-4702-8a92-b86f754270bb",
    )

    with patch("entitysdk.core.download_asset_file", autospec=True) as download_asset_file:

        def _write(*, target_path, **_kwargs):
            target_path.write_text("x")
            return target_path

        download_asset_file.side_effect = _write
        out = test_module.fetch_asset_file(
            api_url="http://mock-host:8000",
            entity_id=uuid4(),
            entity_type=models.Entity,
            asset_or_id=asset,
            output_path=tmp_path,
            token_manager=token_from_value_manager,
            project_context=ctx,
            strategy=FetchFileStrategy.download_only,
            http_client=HTTPClient(),
            admin=False,
        )

    assert out.read_text() == "x"
    _, kwargs = download_asset_file.call_args
    assert kwargs["project_context"] == ctx


def test_fetch_asset_file_download_request_error_raises(tmp_path, token_from_value_manager):
    asset_id = uuid4()
    asset = Asset(
        id=asset_id,
        path="foo.txt",
        full_path="/foo/foo.txt",
        storage_type=StorageType.aws_s3_internal,
        is_directory=False,
        content_type="text/plain",
        label="morphology",
        size=1,
        status="created",
    )

    err = EntitySDKError("Request error: boom")
    with patch("entitysdk.core.download_asset_file", side_effect=err):
        with pytest.raises(EntitySDKError, match="Request error: boom"):
            test_module.fetch_asset_file(
                api_url="http://mock-host:8000",
                entity_id=uuid4(),
                entity_type=models.Entity,
                asset_or_id=asset,
                output_path=tmp_path,
                token_manager=token_from_value_manager,
                strategy=FetchFileStrategy.download_only,
                http_client=HTTPClient(),
                admin=False,
            )


def test_fetch_asset_file_download_http_status_error_raises(tmp_path, token_from_value_manager):
    asset_id = uuid4()
    asset = Asset(
        id=asset_id,
        path="foo.txt",
        full_path="/foo/foo.txt",
        storage_type=StorageType.aws_s3_internal,
        is_directory=False,
        content_type="text/plain",
        label="morphology",
        size=1,
        status="created",
    )

    err = EntitySDKError("HTTP error 404 for GET http://mock-host:8000/entity/x/assets/y/download")
    with patch("entitysdk.core.download_asset_file", side_effect=err):
        with pytest.raises(EntitySDKError, match="HTTP error 404 for GET"):
            test_module.fetch_asset_file(
                api_url="http://mock-host:8000",
                entity_id=uuid4(),
                entity_type=models.Entity,
                asset_or_id=asset,
                output_path=tmp_path,
                token_manager=token_from_value_manager,
                strategy=FetchFileStrategy.download_only,
                http_client=HTTPClient(),
                admin=False,
            )


def test_fetch_asset_file_unsupported_strategy_raises(tmp_path, token_from_value_manager):
    entity_id = uuid4()
    asset_id = uuid4()
    asset = Asset(
        id=asset_id,
        path="foo.txt",
        full_path="/foo/foo.txt",
        storage_type=StorageType.aws_s3_internal,
        is_directory=False,
        content_type="text/plain",
        label="morphology",
        size=1,
        status="created",
    )

    with pytest.raises(EntitySDKError, match="Unsupported strategy"):
        test_module.fetch_asset_file(
            api_url="http://mock-host:8000",
            entity_id=entity_id,
            entity_type=models.Entity,
            asset_or_id=asset,
            output_path=tmp_path / "out.txt",
            token_manager=token_from_value_manager,
            strategy="unsupported-strategy",
            http_client=HTTPClient(),
            admin=False,
        )


def test_fetch_asset_content_unsupported_strategy_raises(token_from_value_manager):
    entity_id = uuid4()
    asset_id = uuid4()
    asset = Asset(
        id=asset_id,
        path="foo.txt",
        full_path="/foo/foo.txt",
        storage_type=StorageType.aws_s3_internal,
        is_directory=False,
        content_type="text/plain",
        label="morphology",
        size=1,
        status="created",
    )

    with pytest.raises(EntitySDKError, match="Unsupported strategy"):
        test_module.fetch_asset_content(
            api_url="http://mock-host:8000",
            entity_id=entity_id,
            entity_type=models.Entity,
            asset_or_id=asset,
            token_manager=token_from_value_manager,
            strategy="unsupported-strategy",
            http_client=HTTPClient(),
            admin=False,
        )


def test_download_asset_file_without_project_context(
    tmp_path, httpx_mock, token_from_value_manager, auth_token
):
    out = tmp_path / "downloaded.bin"
    api_url = "http://mock-host:8000"
    entity_id = uuid4()
    asset_id = uuid4()
    httpx_mock.add_response(
        method="GET",
        url=f"{api_url}/entity/{entity_id}/assets/{asset_id}/download",
        match_headers={"Authorization": f"Bearer {auth_token}"},
        content=b"payload",
    )

    with HTTPClient() as client:
        res = test_module.download_asset_file(
            api_url=api_url,
            entity_id=entity_id,
            entity_type=models.Entity,
            asset_id=asset_id,
            target_path=out,
            token_manager=token_from_value_manager,
            project_context=None,
            http_client=client,
            admin=False,
        )

    assert res == out
    assert out.read_bytes() == b"payload"


def test_download_asset_file_project_context_without_virtual_lab_id(
    tmp_path, httpx_mock, token_from_value_manager, auth_token
):
    out = tmp_path / "downloaded.bin"
    api_url = "http://mock-host:8000"
    entity_id = uuid4()
    asset_id = uuid4()
    ctx = ProjectContext(project_id="f373e771-3a2f-4f45-ab59-0955efd7b1f4")
    httpx_mock.add_response(
        method="GET",
        url=f"{api_url}/entity/{entity_id}/assets/{asset_id}/download",
        match_headers={
            "Authorization": f"Bearer {auth_token}",
            "project-id": str(ctx.project_id),
        },
        content=b"z",
    )

    with HTTPClient() as client:
        res = test_module.download_asset_file(
            api_url=api_url,
            entity_id=entity_id,
            entity_type=models.Entity,
            asset_id=asset_id,
            target_path=out,
            token_manager=token_from_value_manager,
            project_context=ctx,
            http_client=client,
            admin=False,
        )

    assert res == out
    assert out.read_bytes() == b"z"


def test_download_asset_file_with_asset_path_query(tmp_path, httpx_mock, token_from_value_manager):
    out = tmp_path / "nested.txt"
    entity_id = uuid4()
    asset_id = uuid4()
    api_url = "http://mock-host:8000"
    httpx_mock.add_response(
        method="GET",
        url=f"{api_url}/entity/{entity_id}/assets/{asset_id}/download?asset_path=sub%2Ffile.txt",
        content=b"inner",
    )

    with HTTPClient() as client:
        res = test_module.download_asset_file(
            api_url=api_url,
            entity_id=entity_id,
            entity_type=models.Entity,
            asset_id=asset_id,
            target_path=out,
            token_manager=token_from_value_manager,
            project_context=None,
            http_client=client,
            asset_path=Path("sub/file.txt"),
            admin=False,
        )

    assert res == out
    assert out.read_bytes() == b"inner"


def test_download_asset_file_skips_empty_chunks(tmp_path, token_from_value_manager):
    out = tmp_path / "out.bin"

    def _fake_stream(**_kwargs):
        yield b""
        yield b"ab"

    with patch("entitysdk.core.stream_response", side_effect=_fake_stream):
        with HTTPClient() as client:
            res = test_module.download_asset_file(
                api_url="http://mock-host:8000",
                entity_id=uuid4(),
                entity_type=models.Entity,
                asset_id=uuid4(),
                target_path=out,
                token_manager=token_from_value_manager,
                http_client=client,
                admin=False,
            )

    assert res == out
    assert out.read_bytes() == b"ab"


# ---------------------------------------------------------------- replace_asset_content


REPLACE_DIGEST = "ab" * 32


def _file_asset_json(asset_id, **overrides):
    data = {
        "id": str(asset_id),
        "path": "log.md",
        "full_path": "internal/log.md",
        "is_directory": False,
        "content_type": "text/markdown",
        "size": 5,
        "status": "created",
        "meta": {},
        "sha256_digest": hashlib.sha256(b"hello").hexdigest(),
        "label": "research_log_document",
        "storage_type": "aws_s3_internal",
    }
    return data | overrides


def _replace(api_url, token_manager, http_client, entity_id, asset_id, **overrides):
    kwargs = {
        "api_url": api_url,
        "entity_id": entity_id,
        "entity_type": models.ResearchLog,
        "asset_id": asset_id,
        "asset_content": b"hello",
        "file_name": "log.md",
        "content_type": "text/markdown",
        "expected_sha256": REPLACE_DIGEST,
        "token_manager": token_manager,
        "http_client": http_client,
    }
    return test_module.replace_asset_content(**(kwargs | overrides))


@pytest.fixture
def no_backoff(monkeypatch):
    monkeypatch.setattr("entitysdk.utils.execution.time.sleep", lambda _delay: None)


@pytest.fixture
def forbid_requests(httpx_mock):
    """Fail the test if any request is sent."""
    sent: list[httpx.Request] = []

    def _record(request):
        sent.append(request)
        return httpx.Response(500)

    httpx_mock.add_callback(_record, url=re.compile(r".*"))
    yield
    assert sent == []


def test_replace_asset_content_puts_on_the_admin_route_with_if_match(
    httpx_mock, api_url, token_from_value_manager, auth_token
):
    entity_id, asset_id = uuid4(), uuid4()
    seen: list[httpx.Request] = []

    def _put(request):
        seen.append(request)
        return httpx.Response(200, json=_file_asset_json(asset_id))

    httpx_mock.add_callback(
        _put, method="PUT", url=f"{api_url}/admin/research-log/{entity_id}/assets/{asset_id}"
    )
    with HTTPClient() as http_client:
        result = _replace(
            api_url,
            token_from_value_manager,
            http_client,
            entity_id,
            asset_id,
            asset_content=b"new bytes",
            expected_sha256=f'  "{REPLACE_DIGEST.upper()}" ',
        )

    assert result == Asset.model_validate(_file_asset_json(asset_id))
    [request] = seen
    assert request.headers["if-match"] == f'"{REPLACE_DIGEST}"'
    assert request.headers["authorization"] == f"Bearer {auth_token}"
    assert "project-id" not in request.headers
    assert "virtual-lab-id" not in request.headers
    body = request.read()
    assert b'name="file"; filename="log.md"' in body
    assert b"Content-Type: text/markdown" in body
    assert b"new bytes" in body


def test_replace_asset_file_sends_the_local_file_under_its_name(
    tmp_path, httpx_mock, api_url, token_from_value_manager
):
    entity_id, asset_id = uuid4(), uuid4()
    path = tmp_path / "notes.md"
    path.write_bytes(b"# from disk")
    seen: list[bytes] = []

    def _put(request):
        seen.append(request.read())
        return httpx.Response(200, json=_file_asset_json(asset_id))

    httpx_mock.add_callback(_put, method="PUT", url=re.compile(r".*/admin/research-log/.*"))
    with HTTPClient() as http_client:
        test_module.replace_asset_file(
            api_url=api_url,
            entity_id=entity_id,
            entity_type=models.ResearchLog,
            asset_id=asset_id,
            asset_path=path,
            content_type="text/markdown",
            expected_sha256=REPLACE_DIGEST,
            token_manager=token_from_value_manager,
            http_client=http_client,
        )
    [body] = seen
    assert b'filename="notes.md"' in body
    assert b"# from disk" in body


def test_replace_asset_file_raises_for_a_missing_file(tmp_path, api_url, token_from_value_manager):
    with HTTPClient() as http_client, pytest.raises(FileNotFoundError):
        test_module.replace_asset_file(
            api_url=api_url,
            entity_id=uuid4(),
            entity_type=models.ResearchLog,
            asset_id=uuid4(),
            asset_path=tmp_path / "missing.md",
            content_type="text/markdown",
            expected_sha256=REPLACE_DIGEST,
            token_manager=token_from_value_manager,
            http_client=http_client,
        )


def test_replace_asset_content_raises_a_version_mismatch_with_the_current_digest(
    httpx_mock, api_url, token_from_value_manager
):
    entity_id, asset_id = uuid4(), uuid4()
    current = "cd" * 32
    httpx_mock.add_response(
        method="PUT",
        url=f"{api_url}/admin/research-log/{entity_id}/assets/{asset_id}",
        status_code=412,
        json={
            "error_code": "ASSET_VERSION_MISMATCH",
            "message": "The asset changed since you read it",
            "details": {"sha256_digest": current},
        },
    )
    with HTTPClient() as http_client, pytest.raises(AssetVersionMismatchError) as exc:
        _replace(api_url, token_from_value_manager, http_client, entity_id, asset_id)

    assert isinstance(exc.value, EntitySDKError)
    assert exc.value.current_sha256 == current
    assert str(exc.value) == (
        f"Asset {asset_id} changed since it was read, so nothing was written. "
        f"Its current sha256 is {current}. Read it again, then replace it."
    )
    assert exc.value.__cause__.response.status_code == 412


@pytest.mark.parametrize(
    "body",
    [
        {"text": "not json"},
        {"json": {}},
        {"json": []},
        {"json": {"details": None}},
        {"json": {"details": {}}},
        {"json": {"details": {"sha256_digest": 5}}},
    ],
)
def test_replace_asset_content_version_mismatch_without_a_reported_digest(
    httpx_mock, api_url, token_from_value_manager, body
):
    entity_id, asset_id = uuid4(), uuid4()
    httpx_mock.add_response(method="PUT", status_code=412, url=re.compile(r".*"), **body)
    with HTTPClient() as http_client, pytest.raises(AssetVersionMismatchError) as exc:
        _replace(api_url, token_from_value_manager, http_client, entity_id, asset_id)
    assert exc.value.current_sha256 is None
    assert "Its current sha256 is None." in str(exc.value)


@pytest.mark.parametrize("status_code", [400, 403, 404, 409, 422, 500])
def test_replace_asset_content_other_http_errors_are_not_a_version_mismatch(
    httpx_mock, api_url, token_from_value_manager, status_code
):
    httpx_mock.add_response(
        method="PUT",
        status_code=status_code,
        url=re.compile(r".*"),
        json={"details": {"sha256_digest": "cd" * 32}},
    )
    with HTTPClient() as http_client, pytest.raises(EntitySDKError) as exc:
        _replace(api_url, token_from_value_manager, http_client, uuid4(), uuid4())
    assert not isinstance(exc.value, AssetVersionMismatchError)
    assert f"HTTP error {status_code} for PUT" in str(exc.value)


def test_replace_asset_content_request_errors_are_not_a_version_mismatch(
    httpx_mock, api_url, token_from_value_manager, no_backoff
):
    httpx_mock.add_exception(ConnectError("down"), method="PUT", url=re.compile(r".*"))
    with HTTPClient() as http_client, pytest.raises(EntitySDKError, match="Request error") as exc:
        _replace(api_url, token_from_value_manager, http_client, uuid4(), uuid4())
    assert not isinstance(exc.value, AssetVersionMismatchError)


@pytest.mark.parametrize(
    ("overrides", "match"),
    [
        ({"expected_sha256": "abc"}, "64 hexadecimal"),
        ({"expected_sha256": "zz" * 32}, "64 hexadecimal"),
        ({"expected_sha256": f'W/"{REPLACE_DIGEST}"'}, "64 hexadecimal"),
        ({"expected_sha256": f"{REPLACE_DIGEST},{REPLACE_DIGEST}"}, "64 hexadecimal"),
        ({"file_name": "a/log.md"}, "Invalid file name"),
        ({"file_name": ""}, "Invalid file name"),
        ({"file_name": ".."}, "Invalid file name"),
        ({"file_name": "log\x00.md"}, "Control characters"),
        ({"asset_content": b"123456"}, "File is 6 bytes. A replaced file must be at most 5"),
        ({"asset_content": io.BytesIO(b"123456")}, "File is 6 bytes"),
    ],
)
def test_replace_asset_content_rejects_bad_input_before_sending(
    api_url, token_from_value_manager, forbid_requests, monkeypatch, overrides, match
):
    monkeypatch.setattr(settings, "asset_post_max_size", 5)
    with HTTPClient() as http_client, pytest.raises(EntitySDKError, match=match):
        _replace(api_url, token_from_value_manager, http_client, uuid4(), uuid4(), **overrides)


class _NonSeekable(io.RawIOBase):
    def __init__(self, data: bytes):
        self._buffer = io.BytesIO(data)

    def readable(self):
        return True

    def seekable(self):
        return False

    def readinto(self, b):
        chunk = self._buffer.read(len(b))
        b[: len(chunk)] = chunk
        return len(chunk)


@pytest.mark.parametrize(
    "content",
    [
        b"12345",
        b"",
        pytest.param(io.BytesIO(b"12345"), id="seekable-at-limit"),
        pytest.param(io.BufferedReader(_NonSeekable(b"123456789")), id="non-seekable-over"),
    ],
)
def test_replace_asset_content_sends_content_within_the_limit_or_of_unknown_size(
    httpx_mock, api_url, token_from_value_manager, monkeypatch, content
):
    monkeypatch.setattr(settings, "asset_post_max_size", 5)
    asset_id = uuid4()
    httpx_mock.add_response(method="PUT", url=re.compile(r".*"), json=_file_asset_json(asset_id))
    with HTTPClient() as http_client:
        result = _replace(
            api_url, token_from_value_manager, http_client, uuid4(), asset_id, asset_content=content
        )
    assert result.id == asset_id


# ---------------------------------------------------------------- add_directory_files


def _directory_asset_json(asset_id, **overrides):
    data = {
        "id": str(asset_id),
        "path": "files",
        "full_path": "internal/files",
        "is_directory": True,
        "content_type": "application/vnd.directory",
        "size": -1,
        "status": "created",
        "meta": {},
        "sha256_digest": None,
        "label": "research_log_files",
        "storage_type": "aws_s3_internal",
    }
    return data | overrides


class _Storage:
    """Fake entitycore add endpoint and storage, recording every call in order."""

    def __init__(self, httpx_mock, api_url):
        self.entity_id = uuid4()
        self.asset_id = uuid4()
        self.events: list[tuple[str, ...]] = []
        self.batches: list[list[dict]] = []
        self.post_headers: list[httpx.Headers] = []
        self.stored: dict[str, bytes] = {}
        self.put_status: dict[str, int] = {}
        self.post_responses: dict[int, httpx.Response] = {}
        self.drop_links: dict[int, set[str]] = {}
        self._lock = threading.Lock()
        httpx_mock.add_callback(
            self._post,
            method="POST",
            url=f"{api_url}/research-log/{self.entity_id}/assets/{self.asset_id}/directory/add",
        )
        httpx_mock.add_callback(self._put, method="PUT", url=re.compile(r"http://s3\.test/.*"))

    def _post(self, request):
        files = json.loads(request.content)["files"]
        number = len(self.batches) + 1
        self.batches.append(files)
        self.post_headers.append(request.headers)
        self.events.append(("post", *(f["path"] for f in files)))
        if number in self.post_responses:
            return self.post_responses[number]
        links = [f for f in files if f["path"] not in self.drop_links.get(number, set())]
        return httpx.Response(
            200,
            json={
                "asset": _directory_asset_json(self.asset_id, meta={"batch": number}),
                "files": {f["path"]: f"http://s3.test/{f['path']}" for f in links},
                "headers": {
                    f["path"]: {"Content-Length": str(f["size"]), "If-None-Match": "*"}
                    for f in links
                },
            },
        )

    def _put(self, request):
        path = request.url.path.removeprefix("/")
        with self._lock:
            self.events.append(("put", path))
        status = self.put_status.get(path, 200)
        if status == 200:
            with self._lock:
                self.stored[path] = request.read()
        return httpx.Response(status, text="refused")

    @property
    def batch_paths(self):
        return [[f["path"] for f in batch] for batch in self.batches]


def _write_files(tmp_path, count, prefix="f"):
    paths = {}
    for index in range(count):
        local = tmp_path / f"{prefix}{index}.bin"
        local.write_bytes(f"content {index}".encode())
        paths[f"{prefix}{index}.txt"] = local
    return paths


def _add(storage, api_url, token_manager, paths, *, max_concurrency=10, project_context=None):
    with HTTPClient() as http_client:
        return test_module.add_directory_files(
            api_url=api_url,
            entity_id=storage.entity_id,
            entity_type=models.ResearchLog,
            asset_id=storage.asset_id,
            paths=paths,
            project_context=project_context,
            token_manager=token_manager,
            http_client=http_client,
            transfer_config=DirectoryAddFilesTransferConfig(max_concurrency=max_concurrency),
        )


@pytest.fixture
def make_storage(httpx_mock, api_url):
    return lambda: _Storage(httpx_mock, api_url)


@pytest.mark.parametrize(
    ("count", "max_concurrency", "settings_max", "expected"),
    [
        (1, 10, 10, [1]),
        (5, 10, 10, [5]),
        (10, 10, 10, [10]),
        (11, 10, 10, [10, 1]),
        (25, 20, 10, [10, 10, 5]),
        (5, 1, 10, [1, 1, 1, 1, 1]),
        (7, 3, 10, [3, 3, 1]),
        (4, 10, 2, [2, 2]),
    ],
)
def test_add_directory_files_asks_only_for_links_it_can_start_at_once(
    tmp_path,
    make_storage,
    api_url,
    token_from_value_manager,
    monkeypatch,
    count,
    max_concurrency,
    settings_max,
    expected,
):
    monkeypatch.setattr(settings, "directory_add_files_max", settings_max)
    storage = make_storage()
    paths = _write_files(tmp_path, count)
    _add(storage, api_url, token_from_value_manager, paths, max_concurrency=max_concurrency)
    assert [len(batch) for batch in storage.batches] == expected
    assert [path for batch in storage.batch_paths for path in batch] == list(paths)
    assert storage.stored == {relative: local.read_bytes() for relative, local in paths.items()}


def test_add_directory_files_sends_each_file_size_and_digest(
    tmp_path, make_storage, api_url, token_from_value_manager, project_context, request_headers
):
    storage = make_storage()
    big = tmp_path / "big.bin"
    empty = tmp_path / "empty.bin"
    big.write_bytes(b"x" * 1000)
    empty.write_bytes(b"")
    _add(
        storage,
        api_url,
        token_from_value_manager,
        {"plots/big.bin": big, "empty.txt": empty},
        project_context=project_context,
    )
    assert storage.batches == [
        [
            {
                "path": "plots/big.bin",
                "size": 1000,
                "sha256_digest": hashlib.sha256(b"x" * 1000).hexdigest(),
            },
            {"path": "empty.txt", "size": 0, "sha256_digest": hashlib.sha256(b"").hexdigest()},
        ]
    ]
    [headers] = storage.post_headers
    for key, value in request_headers.items():
        assert headers[key] == value
    assert storage.stored == {"plots/big.bin": b"x" * 1000, "empty.txt": b""}


def test_add_directory_files_requests_a_batch_after_the_previous_one_is_stored(
    tmp_path, make_storage, api_url, token_from_value_manager
):
    storage = make_storage()
    _add(storage, api_url, token_from_value_manager, _write_files(tmp_path, 5), max_concurrency=2)
    posts = [index for index, event in enumerate(storage.events) if event[0] == "post"]
    assert len(posts) == 3
    for number, (start, end) in enumerate(
        zip(posts, [*posts[1:], len(storage.events)], strict=True)
    ):
        puts = sorted(event[1] for event in storage.events[start + 1 : end])
        assert puts == sorted(storage.batch_paths[number])


def test_add_directory_files_returns_the_directory_from_the_last_batch(
    tmp_path, make_storage, api_url, token_from_value_manager
):
    storage = make_storage()
    asset = _add(
        storage, api_url, token_from_value_manager, _write_files(tmp_path, 3), max_concurrency=1
    )
    assert asset.id == storage.asset_id
    assert asset.is_directory is True
    assert asset.meta == {"batch": 3}


def test_add_directory_files_requires_a_file(
    api_url, token_from_value_manager, make_storage, forbid_requests
):
    with pytest.raises(EntitySDKError, match="At least one file is required"):
        _add(make_storage(), api_url, token_from_value_manager, {})


@pytest.mark.parametrize(
    ("paths", "match"),
    [
        (["figs", "figs/"], "name the same file"),
        (["a", "a/b"], "both a file and a folder"),
        (["../a"], "must not contain"),
        (["/a"], "must be relative"),
    ],
)
def test_add_directory_files_rejects_bad_paths_before_sending(
    tmp_path, api_url, token_from_value_manager, make_storage, forbid_requests, paths, match
):
    local = tmp_path / "f"
    local.write_bytes(b"x")
    with pytest.raises(EntitySDKError, match=match) as exc:
        _add(make_storage(), api_url, token_from_value_manager, dict.fromkeys(paths, local))
    assert not isinstance(exc.value, DirectoryAddFilesError)


def test_add_directory_files_reports_a_failure_in_the_second_batch(
    tmp_path, make_storage, api_url, token_from_value_manager
):
    storage = make_storage()
    storage.put_status["f2.txt"] = 403
    paths = _write_files(tmp_path, 5)
    with pytest.raises(DirectoryAddFilesError) as exc:
        _add(storage, api_url, token_from_value_manager, paths, max_concurrency=2)

    error = exc.value
    assert error.stored == ["f0.txt", "f1.txt", "f3.txt"]
    assert list(error.failed) == ["f2.txt"]
    assert "HTTP 403" in str(error.failed["f2.txt"])
    assert error.not_attempted == ["f4.txt"]
    # The third batch was never requested, and every file of the second batch was tried.
    assert storage.batch_paths == [["f0.txt", "f1.txt"], ["f2.txt", "f3.txt"]]
    assert set(storage.stored) == {"f0.txt", "f1.txt", "f3.txt"}
    message = str(error)
    assert message.startswith(
        f"2 of 5 file(s) were not added to directory asset {storage.asset_id}"
    )
    assert "Stored: f0.txt, f1.txt, f3.txt" in message
    assert "The upload link may have expired" in message
    assert "Not attempted: f4.txt" in message


def test_add_directory_files_reports_every_failure_of_a_concurrent_batch(
    tmp_path, make_storage, api_url, token_from_value_manager
):
    storage = make_storage()
    storage.put_status |= {"f0.txt": 403, "f2.txt": 400, "f3.txt": 412}
    with pytest.raises(DirectoryAddFilesError) as exc:
        _add(
            storage, api_url, token_from_value_manager, _write_files(tmp_path, 4), max_concurrency=4
        )
    error = exc.value
    assert error.stored == ["f1.txt"]
    assert sorted(error.failed) == ["f0.txt", "f2.txt", "f3.txt"]
    assert "HTTP 400" in str(error.failed["f2.txt"])
    assert "HTTP 412" in str(error.failed["f3.txt"])
    assert error.not_attempted == []
    assert sorted(event[1] for event in storage.events if event[0] == "put") == [
        "f0.txt",
        "f1.txt",
        "f2.txt",
        "f3.txt",
    ]


@pytest.mark.parametrize("failing_batch", [1, 2])
@pytest.mark.parametrize(
    ("response", "match"),
    [
        (
            httpx.Response(409, json={"error_code": "ASSET_DIRECTORY_FILE_DUPLICATED"}),
            "HTTP error 409",
        ),
        (httpx.Response(403, json={"error_code": "ENTITY_FORBIDDEN"}), "HTTP error 403"),
        (httpx.Response(200, text="not json"), "Invalid JSON"),
        (httpx.Response(200, json={"asset": None}), "validation error"),
    ],
)
def test_add_directory_files_reports_a_failed_request(
    tmp_path, make_storage, api_url, token_from_value_manager, failing_batch, response, match
):
    storage = make_storage()
    storage.post_responses[failing_batch] = response
    with pytest.raises(DirectoryAddFilesError) as exc:
        _add(
            storage, api_url, token_from_value_manager, _write_files(tmp_path, 5), max_concurrency=2
        )
    error = exc.value
    batches = [["f0.txt", "f1.txt"], ["f2.txt", "f3.txt"], ["f4.txt"]]
    earlier = [path for batch in batches[: failing_batch - 1] for path in batch]
    assert error.stored == earlier
    assert list(error.failed) == batches[failing_batch - 1]
    # Both files of the batch share the request's error, which is also the cause.
    first, second = error.failed.values()
    assert first is second is error.__cause__
    assert re.search(match, str(first))
    assert error.not_attempted == [path for batch in batches[failing_batch:] for path in batch]
    assert set(storage.stored) == set(earlier)
    assert len(storage.batches) == failing_batch


def test_add_directory_files_reports_a_missing_link(
    tmp_path, make_storage, api_url, token_from_value_manager
):
    storage = make_storage()
    storage.drop_links[2] = {"f3.txt"}
    with pytest.raises(DirectoryAddFilesError) as exc:
        _add(
            storage, api_url, token_from_value_manager, _write_files(tmp_path, 5), max_concurrency=2
        )
    error = exc.value
    assert error.stored == ["f0.txt", "f1.txt"]
    assert list(error.failed) == ["f2.txt", "f3.txt"]
    assert "did not return an upload link for f3.txt" in str(error.failed["f2.txt"])
    assert error.not_attempted == ["f4.txt"]
    # Nothing of the second batch is uploaded when one of its links is missing.
    assert set(storage.stored) == {"f0.txt", "f1.txt"}


@pytest.mark.parametrize("max_concurrency", [0, -1])
def test_directory_add_files_transfer_config_requires_a_positive_concurrency(max_concurrency):
    with pytest.raises(ValidationError, match="greater than or equal to 1"):
        DirectoryAddFilesTransferConfig(max_concurrency=max_concurrency)


def test_directory_add_files_transfer_config_defaults_to_ten():
    assert DirectoryAddFilesTransferConfig().max_concurrency == 10


class _Abort(BaseException):
    """An error that is not an ``Exception``, like ``KeyboardInterrupt``."""


@pytest.mark.parametrize("max_concurrency", [1, 2])
def test_add_directory_files_raises_errors_that_are_not_exceptions(
    tmp_path, make_storage, api_url, token_from_value_manager, monkeypatch, max_concurrency
):
    storage = make_storage()

    def _put(upload, _http_client):
        if upload.file.path == "f1.txt":
            raise _Abort

    monkeypatch.setattr("entitysdk.directory_files._put_presigned_file", _put)
    with pytest.raises(_Abort):
        _add(
            storage,
            api_url,
            token_from_value_manager,
            _write_files(tmp_path, 4),
            max_concurrency=max_concurrency,
        )
    # Nothing after the interrupted batch is requested.
    assert len(storage.batches) == (2 if max_concurrency == 1 else 1)


@pytest.mark.parametrize(
    ("make_local", "error"),
    [
        (lambda tmp_path: tmp_path / "missing.bin", FileNotFoundError),
        (lambda tmp_path: tmp_path, IsADirectoryError),
    ],
)
def test_add_directory_files_raises_for_a_bad_local_path_before_sending(
    tmp_path, api_url, token_from_value_manager, make_storage, forbid_requests, make_local, error
):
    with pytest.raises(error):
        _add(make_storage(), api_url, token_from_value_manager, {"a.txt": make_local(tmp_path)})


def test_replace_asset_file_raises_for_a_directory(
    tmp_path, api_url, token_from_value_manager, forbid_requests
):
    with HTTPClient() as http_client, pytest.raises(IsADirectoryError):
        test_module.replace_asset_file(
            api_url=api_url,
            entity_id=uuid4(),
            entity_type=models.ResearchLog,
            asset_id=uuid4(),
            asset_path=tmp_path,
            content_type="text/markdown",
            expected_sha256=REPLACE_DIGEST,
            token_manager=token_from_value_manager,
            http_client=http_client,
        )
