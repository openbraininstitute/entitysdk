from pathlib import Path
from unittest.mock import Mock, call, patch
from uuid import uuid4

import pytest

from entitysdk import ProjectContext, models
from entitysdk import multipart_upload as test_module
from entitysdk.exception import EntitySDKError
from entitysdk.models.asset import LocalAssetMetadata
from entitysdk.schemas.asset import (
    MultipartDirectoryFileRequest,
    MultipartDirectoryUploadRequest,
    MultipartUploadTransferConfig,
    PartUpload,
)
from entitysdk.types import AssetLabel, ContentType
from entitysdk.utils.http import HTTPClient

ENTITY_ID = uuid4()
ASSET_ID = uuid4()
ASSET_CONTENT_TYPE = ContentType.application_json
ASSET_LABEL = AssetLabel.morphology
ENTITY_TYPE = models.CellMorphology
API_URL = "http://my-url"
VIRTUAL_LAB_ID = uuid4()
PROJECT_ID = uuid4()
DUMMY_DIGEST = "a" * 64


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


@pytest.fixture
def asset_metadata(asset_file):
    return LocalAssetMetadata(
        file_name=asset_file.name,
        content_type=ASSET_CONTENT_TYPE,
        label=ASSET_LABEL,
    )


@pytest.fixture
def asset_payload(asset_file, parts):
    return {
        "id": str(ASSET_ID),
        "content_type": ASSET_CONTENT_TYPE,
        "label": ASSET_LABEL,
        "path": asset_file.name,
        "status": "uploading",
        "full_path": (
            f"/private/{VIRTUAL_LAB_ID}/{PROJECT_ID}/assets/"
            f"cell_morphology/{ENTITY_ID}/{asset_file.name}"
        ),
        "size": 200,
        "storage_type": "aws_s3_internal",
        "is_directory": False,
        "upload_meta": {
            "parts": [
                {
                    "part_number": 1,
                    "url": "http://part-1",
                },
                {
                    "part_number": 2,
                    "url": "http://part-2",
                },
            ],
            "part_size": 100,
        },
    }


@pytest.fixture
def project_context():
    return ProjectContext(
        virtual_lab_id=VIRTUAL_LAB_ID,
        project_id=PROJECT_ID,
    )


@pytest.fixture
def parts(asset_file):
    """Return a list of fake PartUpload objects."""
    return [
        PartUpload(
            file_path=asset_file, part_number=1, offset=0, size=50, url="https://example.com/part1"
        ),
        PartUpload(
            file_path=asset_file, part_number=2, offset=50, size=50, url="https://example.com/part2"
        ),
    ]


@pytest.fixture
def transfer_config_sequential():
    return MultipartUploadTransferConfig(preferred_part_count=2, max_concurrency=2)


@pytest.fixture
def transfer_config_threaded():
    return MultipartUploadTransferConfig(preferred_part_count=2, max_concurrency=1)


def test_calculate_part_size_negative_raises():
    with pytest.raises(ValueError, match="file_size must be >= 0"):
        test_module.calculate_part_size(-1)


def test_calculate_part_size_small_file_returns_default():
    assert test_module.calculate_part_size(0) == test_module.S3_DEFAULT_PART_SIZE
    assert test_module.calculate_part_size(1024) == test_module.S3_DEFAULT_PART_SIZE


def test_calculate_part_size_large_file():
    filesize = test_module.S3_DEFAULT_PART_SIZE * test_module.S3_MAX_PARTS * 2
    result = test_module.calculate_part_size(filesize)
    assert result > test_module.S3_DEFAULT_PART_SIZE
    assert result <= test_module.S3_MAX_PART_SIZE


def test_calculate_part_count_zero():
    assert test_module.calculate_part_count(0) == 1


def test_calculate_part_count_small_file():
    assert test_module.calculate_part_count(1024) == 1


def test_calculate_part_count_large_file():
    filesize = test_module.S3_DEFAULT_PART_SIZE * 200
    assert test_module.calculate_part_count(filesize) == 200


def test_multipart_upload_asset_file(
    asset_file, asset_metadata, project_context, token_manager, transfer_config_sequential
):
    asset_id = uuid4()

    with (
        patch("entitysdk.multipart_upload._initiate_upload", autospec=True) as mock_initiate,
        patch("entitysdk.multipart_upload._upload_parts", autospec=True) as mock_parts,
        patch("entitysdk.multipart_upload._complete_upload", autospec=True) as mock_complete,
    ):
        mock_initiate.return_value = (asset_id, [])

        test_module.multipart_upload_asset_file(
            api_url=API_URL,
            entity_id=ENTITY_ID,
            entity_type=ENTITY_TYPE,
            asset_path=asset_file,
            asset_metadata=asset_metadata,
            project_context=project_context,
            token_manager=token_manager,
            transfer_config=transfer_config_sequential,
            http_client=HTTPClient(),
            admin=False,
        )

        mock_initiate.assert_called_once()
        mock_parts.assert_called_once()
        mock_complete.assert_called_once()

    with (
        patch("entitysdk.multipart_upload._initiate_upload", autospec=True) as mock_initiate,
        patch("entitysdk.multipart_upload._upload_parts", autospec=True) as mock_parts,
        patch("entitysdk.multipart_upload._complete_upload", autospec=True) as mock_complete,
    ):
        mock_initiate.return_value = (asset_id, [])

        http_client = HTTPClient()

        test_module.multipart_upload_asset_file(
            api_url=API_URL,
            entity_id=ENTITY_ID,
            entity_type=ENTITY_TYPE,
            asset_path=asset_file,
            asset_metadata=asset_metadata,
            project_context=project_context,
            token_manager=token_manager,
            transfer_config=transfer_config_sequential,
            http_client=http_client,
            admin=False,
        )

        mock_initiate.assert_called_once()
        mock_parts.assert_called_once()
        mock_complete.assert_called_once()


def test_execute_with_retry_retries_on_exception():
    # Mock function that fails first two times, then succeeds
    mock_fn = Mock(
        side_effect=[
            test_module.RETRIABLE_EXCEPTIONS[0]("fail 1"),
            test_module.RETRIABLE_EXCEPTIONS[0]("fail 2"),
            "success",
        ]
    )

    # Patch time.sleep to avoid slowing down the test
    with patch("entitysdk.utils.execution.time.sleep", return_value=None) as mock_sleep:
        result = test_module.execute_with_retry(
            mock_fn, max_attempts=3, backoff_base=0.1, retry_on=test_module.RETRIABLE_EXCEPTIONS
        )

    # The function should eventually return "success"
    assert result == "success"

    # The mock function should have been called 3 times
    assert mock_fn.call_count == 3

    # time.sleep should have been called twice (between retries)
    assert mock_sleep.call_count == 2


def test_execute_with_retry_raises_after_max_attempts():
    # Function that always fails
    mock_fn = Mock(side_effect=test_module.RETRIABLE_EXCEPTIONS[0]("always fail"))

    with patch("entitysdk.utils.execution.time.sleep", return_value=None):
        with pytest.raises(test_module.RETRIABLE_EXCEPTIONS[0], match="always fail"):
            test_module.execute_with_retry(
                mock_fn, max_attempts=3, backoff_base=0.1, retry_on=test_module.RETRIABLE_EXCEPTIONS
            )

    # It should try 3 times
    assert mock_fn.call_count == 3


def test_initiate_upload(
    asset_file, asset_metadata, project_context, httpx_mock, asset_payload, token_from_value_manager
):
    httpx_mock.add_response(
        url=f"http://my-url/cell-morphology/{ENTITY_ID}/assets/multipart-upload/initiate",
        json=asset_payload,
    )

    res_asset_id, res_parts = test_module._initiate_upload(
        api_url=API_URL,
        entity_id=ENTITY_ID,
        entity_type=ENTITY_TYPE,
        asset_path=asset_file,
        asset_metadata=asset_metadata,
        project_context=project_context,
        preferred_part_count=10,
        token_manager=token_from_value_manager,
        http_client=HTTPClient(),
        admin=False,
    )

    assert res_asset_id == ASSET_ID
    assert len(res_parts) == 2
    assert res_parts[0].model_dump() == {
        "file_path": asset_file,
        "part_number": 1,
        "offset": 0,
        "size": 100,
        "url": "http://part-1",
    }
    assert res_parts[1].model_dump() == {
        "file_path": asset_file,
        "part_number": 2,
        "offset": 100,
        "size": 100,
        "url": "http://part-2",
    }


def test_upload_parts():
    with (
        patch("entitysdk.multipart_upload._upload_parts_threaded", autospec=True) as p_thread,
        patch("entitysdk.multipart_upload._upload_parts_sequential", autospec=True) as p_seq,
    ):
        transfer_config = MultipartUploadTransferConfig(max_concurrency=1)
        test_module._upload_parts(parts=[], http_client=None, transfer_config=transfer_config)
        p_seq.assert_called_once()

        transfer_config = MultipartUploadTransferConfig(max_concurrency=2)
        test_module._upload_parts(parts=[], http_client=None, transfer_config=transfer_config)
        p_thread.assert_called_once()


def test_upload_part(httpx_mock, asset_file):
    httpx_mock.add_response(
        method="PUT",
        url="http://my-url",
    )
    client = HTTPClient()
    test_module._upload_part(
        file_path=asset_file,
        offset=0,
        size=10,
        url="http://my-url",
        http_client=client,
    )


def test_complete_upload(httpx_mock, project_context, asset_payload, token_from_value_manager):
    del asset_payload["upload_meta"]

    asset_payload |= {"status": "created"}

    httpx_mock.add_response(
        url=f"http://my-url/cell-morphology/{ENTITY_ID}/assets/{ASSET_ID}/multipart-upload/complete",
        json=asset_payload,
    )

    http_client = HTTPClient()

    res = test_module._complete_upload(
        api_url=API_URL,
        entity_id=ENTITY_ID,
        entity_type=ENTITY_TYPE,
        asset_id=ASSET_ID,
        project_context=project_context,
        token_manager=token_from_value_manager,
        http_client=http_client,
        admin=False,
    )
    assert res.status == "created"


def test_upload_parts_sequential_calls_upload_part_in_order(parts):
    http_client = HTTPClient()
    with patch("entitysdk.multipart_upload._upload_part_with_retry") as mock_upload_part:
        test_module._upload_parts_sequential(
            parts=parts,
            http_client=http_client,
        )

        expected_calls = [call(part=part, http_client=http_client) for part in parts]

        mock_upload_part.assert_has_calls(expected_calls)
        assert mock_upload_part.call_count == len(parts)


def test_upload_parts_threaded_executes_all_parts(parts, httpx_mock):
    http_client = HTTPClient()
    with patch("entitysdk.multipart_upload._upload_part_with_retry") as mock_upload_part:
        test_module._upload_parts_threaded(
            parts=parts,
            http_client=http_client,
            max_concurrency=3,
        )

        assert mock_upload_part.call_count == len(parts)

        for part in parts:
            mock_upload_part.assert_any_call(part, http_client)


@patch("entitysdk.multipart_upload._upload_part")
def test_upload_part_with_retry(asset_file, parts):
    http_client = HTTPClient()
    test_module._upload_part_with_retry(part=parts[0], http_client=http_client)


def test_initiate_directory_upload_file_count_mismatch(httpx_mock, project_context, token_manager):
    """Backend returns different number of files than expected."""
    entity_id = uuid4()
    directory_asset = {
        "id": str(uuid4()),
        "content_type": "application/vnd.directory",
        "full_path": "internal/path",
        "is_directory": True,
        "label": "morphology",
        "path": "test-dir",
        "size": -1,
        "status": "uploading",
        "storage_type": "aws_s3_internal",
    }
    # Backend returns 1 file but we expect 2
    httpx_mock.add_response(
        method="POST",
        json={
            "asset": directory_asset,
            "files": [
                {
                    "id": str(uuid4()),
                    "path": "test-dir/file1.txt",
                    "full_path": "internal/test-dir/file1.txt",
                    "storage_type": "aws_s3_internal",
                    "status": "uploading",
                    "is_directory": False,
                    "content_type": "application/octet-stream",
                    "size": 100,
                    "label": "morphology",
                    "upload_meta": {
                        "part_size": 100,
                        "parts": [{"part_number": 1, "url": "http://url1"}],
                    },
                }
            ],
        },
    )

    upload_request = MultipartDirectoryUploadRequest(
        directory_name="test-dir",
        files=[
            MultipartDirectoryFileRequest(
                filename="file1.txt",
                filesize=100,
                preferred_part_count=1,
                sha256_digest=DUMMY_DIGEST,
            ),
            MultipartDirectoryFileRequest(
                filename="file2.txt",
                filesize=200,
                preferred_part_count=1,
                sha256_digest=DUMMY_DIGEST,
            ),
        ],
        label=ASSET_LABEL,
    )
    paths = {
        Path("file1.txt"): Path("/path/to/file1.txt"),
        Path("file2.txt"): Path("/path/to/file2.txt"),
    }

    with pytest.raises(EntitySDKError, match="Backend returned 1 files, but 2 were expected"):
        test_module._initiate_directory_upload(
            api_url=API_URL,
            entity_id=entity_id,
            entity_type=ENTITY_TYPE,
            project_context=project_context,
            token_manager=token_manager,
            http_client=HTTPClient(),
            upload_request=upload_request,
            paths=paths,
            admin=False,
        )


def test_directory_upload_request_duplicate_filenames():
    """Duplicate filenames in a directory upload request should raise."""
    with pytest.raises(ValueError, match="Filenames must be unique"):
        MultipartDirectoryUploadRequest(
            directory_name="test-dir",
            files=[
                MultipartDirectoryFileRequest(
                    filename="file.txt",
                    filesize=100,
                    preferred_part_count=1,
                    sha256_digest=DUMMY_DIGEST,
                ),
                MultipartDirectoryFileRequest(
                    filename="file.txt",
                    filesize=200,
                    preferred_part_count=1,
                    sha256_digest=DUMMY_DIGEST,
                ),
            ],
            label=ASSET_LABEL,
        )


def test_upload_presigned_files_requires_content_length(tmp_path):
    path = tmp_path / "a.txt"
    path.write_bytes(b"x")
    with pytest.raises(EntitySDKError, match="missing Content-Length"):
        test_module.upload_presigned_files(
            files=[("a.txt", path, "http://s3.test/a.txt", {"Content-Type": "text/plain"})],
            http_client=HTTPClient(),
            max_concurrency=1,
        )


def test_upload_presigned_files_rejects_a_non_integer_content_length(tmp_path):
    path = tmp_path / "a.txt"
    path.write_bytes(b"x")
    with pytest.raises(EntitySDKError, match="Content-Length 'abc'"):
        test_module.upload_presigned_files(
            files=[
                (
                    "a.txt",
                    path,
                    "http://s3.test/a.txt",
                    {"Content-Length": "abc", "Content-Type": "text/plain"},
                )
            ],
            http_client=HTTPClient(),
            max_concurrency=1,
        )


def test_upload_presigned_files_reports_http_412(tmp_path, httpx_mock):
    path = tmp_path / "a.txt"
    path.write_bytes(b"x")
    httpx_mock.add_response(
        method="PUT",
        url="http://s3.test/a.txt",
        status_code=412,
        text="exists",
    )
    with pytest.raises(EntitySDKError, match="were not written"):
        test_module.upload_presigned_files(
            files=[
                (
                    "a.txt",
                    path,
                    "http://s3.test/a.txt",
                    {"Content-Length": "1", "Content-Type": "text/plain"},
                )
            ],
            http_client=HTTPClient(),
            max_concurrency=1,
        )


def test_upload_presigned_files_reports_http_403(tmp_path, httpx_mock):
    path = tmp_path / "a.txt"
    path.write_bytes(b"x")
    httpx_mock.add_response(
        method="PUT",
        url="http://s3.test/a.txt",
        status_code=403,
        text="denied",
    )
    with pytest.raises(EntitySDKError, match="expired"):
        test_module.upload_presigned_files(
            files=[
                (
                    "a.txt",
                    path,
                    "http://s3.test/a.txt",
                    {"Content-Length": "1", "Content-Type": "text/plain"},
                )
            ],
            http_client=HTTPClient(),
            max_concurrency=1,
        )


def test_upload_presigned_files_reports_other_http_errors(tmp_path, httpx_mock):
    path = tmp_path / "a.txt"
    path.write_bytes(b"x")
    httpx_mock.add_response(
        method="PUT",
        url="http://s3.test/a.txt",
        status_code=500,
        text="boom",
    )
    with pytest.raises(EntitySDKError, match=r"HTTP 500"):
        test_module.upload_presigned_files(
            files=[
                (
                    "a.txt",
                    path,
                    "http://s3.test/a.txt",
                    {"Content-Length": "1", "Content-Type": "text/plain"},
                )
            ],
            http_client=HTTPClient(),
            max_concurrency=1,
        )
