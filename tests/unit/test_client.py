import hashlib
import io
import json
import re
import threading
import uuid
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest
from pydantic import ValidationError

from entitysdk.client import Client
from entitysdk.common import ProjectContext
from entitysdk.config import settings
from entitysdk.exception import (
    AssetVersionMismatchError,
    DirectoryAddFilesError,
    EntitySDKError,
)
from entitysdk.http_file import HttpFile
from entitysdk.models import Asset, Circuit, MTypeClass, ResearchLog
from entitysdk.models.asset import DetailedFile, DetailedFileList
from entitysdk.models.core import Identifiable
from entitysdk.models.entity import Entity
from entitysdk.schemas.asset import (
    DirectoryAddFilesTransferConfig,
    MultipartDirectoryUploadTransferConfig,
)
from entitysdk.types import (
    AssetLabel,
    AssetStatus,
    ContentType,
    DeploymentEnvironment,
    DerivationType,
    FetchFileStrategy,
    OpenFileStrategy,
    StorageType,
)
from entitysdk.utils.http import ReadTimeout, RequestError
from tests.unit.util import MOCK_UUID, PROJECT_ID, VIRTUAL_LAB_ID


def test_client_api_url():
    client = Client(api_url="foo", token_manager="foo")
    assert client.api_url == "foo"

    client = Client(api_url=None, environment="staging", token_manager="foo")
    assert client.api_url == settings.staging_api_url

    client = Client(api_url=None, environment="production", token_manager="foo")
    assert client.api_url == settings.production_api_url

    with pytest.raises(
        EntitySDKError, match="Either the api_url or environment must be defined, not both."
    ):
        Client(api_url="foo", environment="staging", token_manager="foo")

    with pytest.raises(EntitySDKError, match="Neither api_url nor environment have been defined."):
        Client(token_manager="foo")

    with pytest.raises(EntitySDKError, match="Either api_url or environment is of the wrong type."):
        Client(api_url=int, token_manager="foo")

    str_envs = [str(env) for env in DeploymentEnvironment]
    expected = f"'foo' is not a valid DeploymentEnvironment. Choose one of: {str_envs}"
    with pytest.raises(EntitySDKError, match=re.escape(expected)):
        Client(environment="foo", token_manager="foo")


def test_client_from_vlab_url():
    url = f"https://staging.openbraininstitute.org/app/virtual-lab/{VIRTUAL_LAB_ID}/{PROJECT_ID}"
    client = Client.from_vlab_url(url, token_manager="foo")
    assert client.project_context == ProjectContext(
        project_id=PROJECT_ID,
        virtual_lab_id=VIRTUAL_LAB_ID,
    )
    assert client.api_url == settings.staging_api_url


def test_client_project_context__raises():
    client = Client(api_url="foo", project_context=None, token_manager="foo")

    with pytest.raises(EntitySDKError, match="A project context is mandatory for this operation."):
        client._required_user_context(override_context=None)


def test_client_get_api_version(client, httpx_mock, api_url, request_headers_no_context):
    httpx_mock.add_response(
        method="GET",
        url=f"{api_url}/version",
        match_headers=request_headers_no_context,
        json={"app_name": "entitycore", "app_version": "1.2.3", "commit_sha": "abc123"},
    )

    result = client.get_api_version()

    assert result.app_name == "entitycore"
    assert result.app_version == "1.2.3"
    assert result.commit_sha == "abc123"


def test_client_search(client, httpx_mock):
    id1 = uuid.uuid4()
    id2 = uuid.uuid4()

    httpx_mock.add_response(
        method="GET",
        json={
            "data": [
                {"id": str(id1), "type": "circuit"},
                {"id": str(id2), "type": "circuit"},
            ],
            "pagination": {"page": 1, "page_size": 10, "total_items": 2},
        },
    )
    res = list(
        client.search_entity(
            entity_type=Entity,
            query={"name": "foo"},
            limit=2,
        )
    )
    assert len(res) == 2
    assert res[0].id == id1
    assert res[1].id == id2


@patch("entitysdk.route.get_route_name")
def test_client_update(mocked_route, client, httpx_mock):
    class Foo(Identifiable):
        name: str
        description: str = "empty"

    id1 = uuid.uuid4()

    new_name = "bar"

    httpx_mock.add_response(
        method="PATCH", json={"id": str(id1), "name": new_name, "description": "bar"}
    )

    res = client.update_entity(
        entity_id=id1,
        entity_type=Foo,
        attrs_or_entity={"name": new_name},
    )

    assert res.id == id1
    assert res.name == new_name

    httpx_mock.add_response(method="PATCH", json={"id": str(id1), "name": new_name})

    res = client.update_entity(
        entity_id=id1,
        entity_type=Foo,
        attrs_or_entity=Foo(name=new_name),
    )

    assert res.id == id1
    assert res.name == new_name


def _mock_entity_response(entity_id, assets=None):
    data = {
        "id": str(entity_id),
        "type": "cell_morphology",
        "authorized_project_id": str(MOCK_UUID),
    }
    if assets:
        data["assets"] = assets

    return data


def _mock_asset_response(
    *,
    asset_id,
    path: str = "path_to_asset",
    content_type: ContentType = ContentType.text_plain,
    status: AssetStatus = AssetStatus.created,
    label: AssetLabel = AssetLabel.morphology,
):
    return {
        "id": str(asset_id),
        "path": path,
        "full_path": "full/path_to_asset",
        "is_directory": False,
        "content_type": content_type,
        "size": 100,
        "status": status,
        "meta": {},
        "sha256_digest": "sha256_digest",
        "label": label,
        "storage_type": "aws_s3_internal",
    }


def test_client_upload_file(
    tmp_path,
    client,
    httpx_mock,
    api_url,
    request_headers,
):
    entity_id = uuid.uuid4()
    asset_id = uuid.uuid4()

    httpx_mock.add_response(
        method="POST",
        url=f"{api_url}/entity/{entity_id}/assets",
        match_headers=request_headers,
        match_files={"file": ("foo", b"foo", "application/swc")},
        match_data={"label": "morphology"},
        json=_mock_asset_response(asset_id=asset_id),
    )

    path = tmp_path / "foo.h5"
    path.write_bytes(b"foo")

    res = client.upload_file(
        entity_id=entity_id,
        entity_type=Entity,
        file_name="foo",
        file_path=path,
        file_content_type="application/swc",
        file_metadata={"key": "value"},
        asset_label=AssetLabel.morphology,
    )

    assert res.id == asset_id


def test_client_upload_content(client, httpx_mock, api_url, request_headers):
    entity_id = uuid.uuid4()
    asset_id = uuid.uuid4()

    buffer = io.BytesIO(b"foo")
    httpx_mock.add_response(
        method="POST",
        url=f"{api_url}/entity/{entity_id}/assets",
        match_headers=request_headers,
        match_files={"file": ("foo.swc", buffer, "application/swc")},
        match_data={"label": "morphology"},
        json=_mock_asset_response(asset_id=asset_id),
    )
    res = client.upload_content(
        entity_id=entity_id,
        entity_type=Entity,
        file_name="foo.swc",
        file_content=buffer,
        file_content_type=ContentType.application_swc,
        file_metadata={"key": "value"},
        asset_label=AssetLabel.morphology,
    )

    assert res.id == asset_id


def test_client_download_content(client, httpx_mock, api_url, request_headers):
    entity_id = uuid.uuid4()
    asset_id = uuid.uuid4()

    httpx_mock.add_response(
        method="GET",
        url=f"{api_url}/entity/{entity_id}/assets/{asset_id}/download",
        match_headers=request_headers,
        content=b"foo",
    )

    res = client.download_content(
        entity_id=entity_id,
        entity_type=Entity,
        asset_id=asset_id,
    )
    assert res == b"foo"


def test_client_download_content__asset_path(
    client,
    httpx_mock,
    api_url,
    request_headers,
):
    entity_id = uuid.uuid4()
    asset_id = uuid.uuid4()

    # for downloading the asset
    httpx_mock.add_response(
        method="GET",
        url=f"{api_url}/entity/{entity_id}/assets/{asset_id}/download?asset_path=foo.txt",
        match_headers=request_headers,
        content=b"foo",
    )

    res = client.download_content(
        entity_id=entity_id,
        entity_type=Entity,
        asset_id=asset_id,
        asset_path="foo.txt",
    )
    assert res == b"foo"


def test_client_download_file__output_file(
    tmp_path,
    client,
    httpx_mock,
    api_url,
    request_headers,
):
    entity_id = uuid.uuid4()
    asset_id = uuid.uuid4()

    httpx_mock.add_response(
        method="GET",
        url=f"{api_url}/entity/{entity_id}/assets/{asset_id}",
        match_headers=request_headers,
        json=_mock_asset_response(asset_id=asset_id, path="foo.h5"),
    )
    httpx_mock.add_response(
        method="GET",
        url=f"{api_url}/entity/{entity_id}/assets/{asset_id}/download",
        match_headers=request_headers,
        content=b"foo",
    )

    output_path = tmp_path / "foo.h5"

    client.download_file(
        entity_id=entity_id,
        entity_type=Entity,
        asset_id=asset_id,
        output_path=output_path,
    )
    assert output_path.read_bytes() == b"foo"


def test_client_download_file__output_file__inconsistent_ext(
    tmp_path,
    client,
    httpx_mock,
    api_url,
    request_headers,
):
    """User must provide a path extension that is consitent with the asset path."""

    entity_id = uuid.uuid4()
    asset_id = uuid.uuid4()

    httpx_mock.add_response(
        method="GET",
        url=f"{api_url}/entity/{entity_id}/assets/{asset_id}",
        match_headers=request_headers,
        json=_mock_asset_response(asset_id=asset_id, path="foo.swc"),
    )
    output_path = tmp_path / "foo.h5"

    with pytest.raises(
        EntitySDKError, match=f"File path {output_path} does not have expected extension .swc."
    ):
        client.download_file(
            entity_id=entity_id,
            entity_type=Entity,
            asset_id=asset_id,
            output_path=output_path,
        )


def test_client_download_file__output_file__user_subdirectory_path(
    tmp_path,
    client,
    httpx_mock,
    api_url,
    request_headers,
):
    """User provides a nested output path that overrides the asset path."""

    entity_id = uuid.uuid4()
    asset_id = uuid.uuid4()

    httpx_mock.add_response(
        method="GET",
        url=f"{api_url}/entity/{entity_id}/assets/{asset_id}",
        match_headers=request_headers,
        json=_mock_asset_response(asset_id=asset_id, path="foo.h5"),
    )

    httpx_mock.add_response(
        method="GET",
        url=f"{api_url}/entity/{entity_id}/assets/{asset_id}/download",
        match_headers=request_headers,
        content=b"foo",
    )

    output_path = tmp_path / "foo" / "bar" / "bar.h5"

    client.download_file(
        entity_id=entity_id,
        entity_type=Entity,
        asset_id=asset_id,
        output_path=output_path,
    )
    assert output_path.read_bytes() == b"foo"


def test_client_download_file__asset_path(
    tmp_path,
    client,
    httpx_mock,
    api_url,
    request_headers,
):
    entity_id = uuid.uuid4()
    asset_id = uuid.uuid4()

    httpx_mock.add_response(
        method="GET",
        url=f"{api_url}/entity/{entity_id}/assets/{asset_id}",
        match_headers=request_headers,
        json=_mock_asset_response(asset_id=asset_id) | {"is_directory": True},
    )

    with pytest.raises(EntitySDKError, match="requires an `asset_path`"):
        client.download_file(
            entity_id=entity_id,
            entity_type=Entity,
            asset_id=asset_id,
            output_path=tmp_path,
            asset_path=None,
        )

    httpx_mock.add_response(
        method="GET",
        url=f"{api_url}/entity/{entity_id}/assets/{asset_id}",
        match_headers=request_headers,
        json=_mock_asset_response(asset_id=asset_id),
    )

    with pytest.raises(EntitySDKError, match="Cannot pass `asset_path`"):
        client.download_file(
            entity_id=entity_id,
            entity_type=Entity,
            asset_id=asset_id,
            output_path=tmp_path,
            asset_path="wrong/to/have/asset_path",
        )


def test_client_download_file__asset_subdirectory_paths(
    tmp_path,
    client,
    httpx_mock,
    api_url,
    request_headers,
):
    """User provides directory, relative file paths from assets are written to it."""

    entity_id = uuid.uuid4()
    asset1_id = uuid.uuid4()
    asset2_id = uuid.uuid4()

    httpx_mock.add_response(
        method="GET",
        url=f"{api_url}/entity/{entity_id}/assets/{asset1_id}",
        match_headers=request_headers,
        json=_mock_asset_response(asset_id=asset1_id) | {"path": "foo/bar/foo.h5"},
    )
    httpx_mock.add_response(
        method="GET",
        url=f"{api_url}/entity/{entity_id}/assets/{asset1_id}/download",
        match_headers=request_headers,
        content=b"foo",
    )
    httpx_mock.add_response(
        method="GET",
        url=f"{api_url}/entity/{entity_id}/assets/{asset2_id}",
        match_headers=request_headers,
        json=_mock_asset_response(asset_id=asset2_id) | {"path": "foo/bar/bar.swc"},
    )
    httpx_mock.add_response(
        method="GET",
        url=f"{api_url}/entity/{entity_id}/assets/{asset2_id}/download",
        match_headers=request_headers,
        content=b"bar",
    )
    output_path = tmp_path

    client.download_file(
        entity_id=entity_id,
        entity_type=Entity,
        asset_id=asset1_id,
        output_path=output_path,
    )
    client.download_file(
        entity_id=entity_id,
        entity_type=Entity,
        asset_id=asset2_id,
        output_path=output_path,
    )

    assert Path(output_path, "foo/bar/foo.h5").read_bytes() == b"foo"
    assert Path(output_path, "foo/bar/bar.swc").read_bytes() == b"bar"


@patch("entitysdk.route.get_route_name")
def test_client_get(
    mock_route,
    client,
    httpx_mock,
    api_url,
    request_headers,
):
    entity_id = uuid.uuid4()
    asset_id1 = uuid.uuid4()
    asset_id2 = uuid.uuid4()

    mock_route.return_value = "entity"

    httpx_mock.add_response(
        method="GET",
        url=f"{api_url}/entity/{entity_id}",
        match_headers=request_headers,
        json=_mock_entity_response(
            entity_id=str(entity_id),
            assets=[
                _mock_asset_response(asset_id=asset_id1),
                _mock_asset_response(asset_id=asset_id2),
            ],
        ),
    )

    res = client.get_entity(
        entity_id=str(entity_id),
        entity_type=Entity,
    )
    assert res.id == entity_id
    assert len(res.assets) == 2
    assert res.assets[0].id == asset_id1
    assert res.assets[1].id == asset_id2

    httpx_mock.add_response(
        method="GET",
        url=f"{api_url}/entity/{entity_id}?foo=bar",
        match_headers=request_headers,
        json=_mock_entity_response(
            entity_id=str(entity_id),
            assets=[
                _mock_asset_response(asset_id=asset_id1),
                _mock_asset_response(asset_id=asset_id2),
            ],
        ),
    )

    res = client.get_entity(
        entity_id=str(entity_id),
        entity_type=Entity,
        options={"foo": "bar"},
    )
    assert res.id == entity_id
    assert len(res.assets) == 2
    assert res.assets[0].id == asset_id1
    assert res.assets[1].id == asset_id2


@patch("entitysdk.route.get_route_name")
def test_client_admin_get(
    mock_route,
    client,
    httpx_mock,
    api_url,
    request_headers_no_context,
):
    entity_id = uuid.uuid4()
    asset_id1 = uuid.uuid4()
    asset_id2 = uuid.uuid4()

    mock_route.return_value = "entity"

    httpx_mock.add_response(
        method="GET",
        url=f"{api_url}/admin/entity/{entity_id}",
        match_headers=request_headers_no_context,
        json={
            "id": str(entity_id),
            "type": "circuit",
            "assets": [
                _mock_asset_response(asset_id=asset_id1),
                _mock_asset_response(asset_id=asset_id2),
            ],
        },
    )

    res = client.get_entity(
        entity_id=str(entity_id),
        entity_type=Entity,
        admin=True,
    )
    assert res.id == entity_id
    assert len(res.assets) == 2
    assert res.assets[0].id == asset_id1
    assert res.assets[1].id == asset_id2


def _mock_asset_delete_response(asset_id):
    # status is `created` even in case of deletion because it's the record before the deletion
    return {
        "path": "buffer.h5",
        "full_path": "private/103d7868/103d7868/assets/cell_morphology/8703/buffer.swc",
        "is_directory": False,
        "content_type": "application/swc",
        "label": "morphology",
        "size": 18,
        "sha256_digest": "47ddc1b6e05dcbfbd2db9dcec4a49d83c6f9f10ad595649bacdcb629671fd954",
        "meta": {},
        "id": str(asset_id),
        "status": "created",
        "storage_type": "aws_s3_internal",
    }


@patch("entitysdk.route.get_route_name")
def test_client_delete_asset(
    mock_route,
    client,
    httpx_mock,
    api_url,
    request_headers,
):
    mock_route.return_value = "cell-morphology"

    entity_id = uuid.uuid4()
    asset_id = uuid.uuid4()

    httpx_mock.add_response(
        method="DELETE",
        url=f"{api_url}/cell-morphology/{entity_id}/assets/{asset_id}",
        match_headers=request_headers,
        json=_mock_asset_delete_response(asset_id),
    )

    res = client.delete_asset(
        entity_id=entity_id,
        entity_type=Entity,
        asset_id=asset_id,
    )

    assert res.id == asset_id
    assert res.status == "created"


@patch("entitysdk.route.get_route_name")
def test_client_update_asset(
    mock_route,
    tmp_path,
    client,
    httpx_mock,
    api_url,
    request_headers,
):
    mock_route.return_value = "cell-morphology"

    entity_id = uuid.uuid4()
    asset_id = uuid.uuid4()

    httpx_mock.add_response(
        method="DELETE",
        url=f"{api_url}/cell-morphology/{entity_id}/assets/{asset_id}",
        match_headers=request_headers,
        json=_mock_asset_response(asset_id=asset_id),
    )
    httpx_mock.add_response(
        method="POST",
        url=f"{api_url}/cell-morphology/{entity_id}/assets",
        match_headers=request_headers,
        json=_mock_asset_response(asset_id=asset_id),
    )

    path = tmp_path / "file.txt"
    path.touch()

    res = client.update_asset_file(
        entity_id=entity_id,
        entity_type=Entity,
        file_path=path,
        file_name="foo.txt",
        file_content_type=ContentType.application_swc,
        asset_id=asset_id,
    )

    assert res.id == asset_id
    assert res.status == "created"


def test_client_download_assets(
    tmp_path, api_url, client, project_context, request_headers, httpx_mock
):
    entity_id = uuid.uuid4()
    asset1_id = uuid.uuid4()
    asset2_id = uuid.uuid4()

    httpx_mock.add_response(
        method="GET",
        url=f"{api_url}/entity/{entity_id}",
        match_headers=request_headers,
        json=_mock_entity_response(
            entity_id=entity_id,
            assets=[
                _mock_asset_response(
                    asset_id=asset1_id,
                    path="foo/bar/bar.h5",
                    content_type="application/x-hdf5",
                ),
                _mock_asset_response(
                    asset_id=asset2_id,
                    path="foo/bar/bar.swc",
                    content_type="application/swc",
                ),
            ],
        ),
    )
    httpx_mock.add_response(
        method="GET",
        url=f"{api_url}/entity/{entity_id}/assets/{asset2_id}",
        match_headers=request_headers,
        json=_mock_asset_response(
            asset_id=asset2_id,
            path="foo/bar/bar.swc",
            content_type="application/swc",
        ),
    )
    httpx_mock.add_response(
        method="GET",
        url=f"{api_url}/entity/{entity_id}/assets/{asset2_id}/download",
        match_headers=request_headers,
        content=b"bar",
    )

    res = client.download_assets(
        (entity_id, Entity),
        selection={"content_type": "application/swc"},
        output_path=tmp_path,
        project_context=project_context,
    ).one()

    assert res.asset.path == "foo/bar/bar.swc"
    assert res.path == tmp_path / "foo/bar/bar.swc"
    assert res.path.read_bytes() == b"bar"


def test_client_download_assets__uploading(
    tmp_path, api_url, client, project_context, request_headers, httpx_mock
):
    entity_id = uuid.uuid4()
    asset1_id = uuid.uuid4()
    asset2_id = uuid.uuid4()

    httpx_mock.add_response(
        method="GET",
        url=f"{api_url}/entity/{entity_id}",
        match_headers=request_headers,
        json=_mock_entity_response(
            entity_id=entity_id,
            assets=[
                _mock_asset_response(
                    asset_id=asset1_id,
                    path="foo/bar/bar.h5",
                    content_type="application/x-hdf5",
                ),
                _mock_asset_response(
                    asset_id=asset2_id,
                    path="foo/bar/bar.swc",
                    content_type="application/swc",
                    status="uploading",
                ),
            ],
        ),
    )

    with pytest.raises(EntitySDKError, match="uploading and cannot be downloaded"):
        client.download_assets(
            (entity_id, Entity),
            selection={"content_type": "application/swc"},
            output_path=tmp_path,
            project_context=project_context,
        ).one()


def test_client_download_assets__no_assets_raise(
    tmp_path, api_url, client, project_context, request_headers, httpx_mock
):
    entity_id = uuid.uuid4()

    httpx_mock.add_response(
        method="GET",
        url=f"{api_url}/entity/{entity_id}",
        match_headers=request_headers,
        json=_mock_entity_response(entity_id, assets=[]),
    )

    with pytest.raises(EntitySDKError, match="has no assets"):
        client.download_assets(
            (entity_id, Entity),
            selection={"content_type": "application/swc"},
            output_path=tmp_path,
            project_context=project_context,
        ).one()


def test_client_download_assets__non_entity(
    tmp_path, api_url, client, project_context, request_headers, httpx_mock
):
    entity_id = uuid.uuid4()

    with pytest.raises(ValidationError):
        client.download_assets(
            (entity_id, MTypeClass),
            selection={"content_type": "application/swc"},
            output_path=tmp_path,
            project_context=project_context,
        ).one()


def test_client_fetch_assets_raw__non_entity_raises(client, tmp_path):
    class NotEntity(Identifiable):
        name: str

    obj = NotEntity(id=uuid.uuid4(), name="not-entity")

    with pytest.raises(EntitySDKError, match="has no assets"):
        # Use the undecorated function to exercise the internal runtime check.
        Client.fetch_assets.__wrapped__(
            client,
            entity_or_id=obj,
            selection=None,
            output_path=tmp_path,
            project_context=None,
            strategy=FetchFileStrategy.link_or_download,
        )


def test_client_download_assets__directory_not_supported(
    tmp_path, api_url, client, project_context, request_headers, httpx_mock
):
    entity_id = uuid.uuid4()
    asset_id = uuid.uuid4()

    httpx_mock.add_response(
        method="GET",
        url=f"{api_url}/entity/{entity_id}",
        match_headers=request_headers,
        json=_mock_entity_response(entity_id)
        | {"assets": [_mock_asset_response(asset_id=asset_id) | {"is_directory": True}]},
    )

    with pytest.raises(
        NotImplementedError, match="Downloading asset directories is not supported yet."
    ):
        client.download_assets(
            (entity_id, Entity),
            output_path=tmp_path,
            project_context=project_context,
        ).one()


def test_client_download_assets__entity(
    tmp_path, api_url, client, project_context, request_headers, httpx_mock
):
    entity_id = uuid.uuid4()
    asset_id = uuid.uuid4()

    entity = Entity(
        id=entity_id,
        assets=[
            Asset(
                id=asset_id,
                path="foo.json",
                full_path="/foo/asset1",
                storage_type=StorageType.aws_s3_internal,
                is_directory=False,
                content_type="application/json",
                label="cell_composition_summary",
                size=1,
                status="created",
            ),
        ],
    )
    httpx_mock.add_response(
        method="GET",
        url=f"{api_url}/entity/{entity_id}/assets/{asset_id}",
        match_headers=request_headers,
        json=_mock_asset_response(asset_id=asset_id)
        | {"path": "foo.json", "content_type": "application/json"},
    )
    httpx_mock.add_response(
        method="GET",
        url=f"{api_url}/entity/{entity_id}/assets/{asset_id}/download",
        match_headers=request_headers,
        content=b"bar",
    )

    res = client.download_assets(
        entity,
        selection={"content_type": "application/json"},
        output_path=tmp_path,
        project_context=project_context,
    ).all()

    assert len(res) == 1


def test_upload_directory_by_paths(
    tmp_path,
    client,
    httpx_mock,
    api_url,
    project_context,
    request_headers,
    monkeypatch,
):
    # avoid real exponential backoff sleeps (~31s) when retrying failed part uploads
    monkeypatch.setattr("entitysdk.multipart_upload.BACKOFF_BASE", 0)

    def _mock_file_asset_payload(relative_path, urls):
        return {
            "id": str(uuid.uuid4()),
            "path": f"{directory_name}/{relative_path}",
            "full_path": f"internal/path/to/{directory_name}/{relative_path}",
            "storage_type": "aws_s3_internal",
            "status": "uploading",
            "is_directory": False,
            "content_type": "application/octet-stream",
            "size": 12345,
            "label": "directory_child",
            "upload_meta": {
                "part_size": 5242880,
                "parts": [{"part_number": i, "url": url} for i, url in enumerate(urls, start=1)],
            },
        }

    entity_id = uuid.uuid4()

    paths = {
        Path("foo/bar/baz/subdir0/file1.txt"): tmp_path / "subdir0/file1.txt",
        Path("foo/bar/baz/file0.txt"): tmp_path / "file0.txt",
        Path("subdir0/subdir1/file2.txt"): tmp_path / "subdir0/subdir1/file2.txt",
    }
    directory_name = "test-directory"
    with pytest.raises(Exception, match="does not exist"):
        client.upload_directory(
            entity_id=entity_id,
            entity_type=Entity,
            name=directory_name,
            paths=paths,
            label=AssetLabel.sonata_circuit,
            metadata=None,
        )

    for p in paths.values():
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(p.name)

    directory_asset_id = str(uuid.uuid4())
    directory_asset = {
        "id": directory_asset_id,
        "content_type": ContentType.application_vnd_directory,
        "full_path": f"internal/path/to/{directory_name}",
        "is_directory": True,
        "label": AssetLabel.sonata_circuit,
        "meta": {},
        "path": directory_name,
        "sha256_digest": None,
        "size": -1,
        "status": AssetStatus.uploading,
        "storage_type": StorageType.aws_s3_internal,
    }
    json_response = {
        "asset": directory_asset,
        "files": [
            _mock_file_asset_payload(
                relative_path="foo/bar/baz/subdir0/file1.txt",
                urls=["http://upload_url0_0", "http://upload_url0_1"],
            ),
            _mock_file_asset_payload(
                relative_path="foo/bar/baz/file0.txt",
                urls=["http://upload_url1_0"],
            ),
            _mock_file_asset_payload(
                relative_path="subdir0/subdir1/file2.txt",
                urls=["http://upload_url2_0"],
            ),
        ],
    }
    httpx_mock.add_response(
        method="POST",
        url=f"{api_url}/entity/{entity_id}/assets/directory/multipart-upload/initiate",
        match_headers=request_headers,
        json=json_response,
    )

    httpx_mock.add_response(method="PUT", url="http://upload_url0_0")
    httpx_mock.add_response(method="PUT", url="http://upload_url0_1")
    httpx_mock.add_response(method="PUT", url="http://upload_url1_0")
    httpx_mock.add_response(method="PUT", url="http://upload_url2_0")

    httpx_mock.add_response(
        method="POST",
        url=f"{api_url}/entity/{entity_id}/assets/{directory_asset_id}/directory/multipart-upload/complete",
        match_headers=request_headers,
        json=directory_asset | {"status": "created"},
    )

    res = client.upload_directory(
        entity_id=entity_id,
        entity_type=Entity,
        name=directory_name,
        paths=paths,
        label=AssetLabel.sonata_circuit,
        metadata=None,
    )
    assert res == Asset.model_validate(directory_asset | {"status": "created"})

    httpx_mock.add_response(
        method="POST",
        url=f"{api_url}/entity/{entity_id}/assets/directory/multipart-upload/initiate",
        match_headers=request_headers,
        json=json_response,
    )

    # have read error / exception
    httpx_mock.add_exception(
        ReadTimeout("Unable to read within timeout"),
        method="PUT",
        url="http://upload_url0_0",
    )
    httpx_mock.add_exception(
        ReadTimeout("Unable to read within timeout"),
        method="PUT",
        url="http://upload_url0_0",
    )
    httpx_mock.add_exception(
        ReadTimeout("Unable to read within timeout"),
        method="PUT",
        url="http://upload_url0_0",
    )

    with pytest.raises(
        EntitySDKError,
        match=(
            r"Failed to upload part 1 of file .*\n"
            r"Request exception: ReadTimeout\('Unable to read within timeout'\)"
        ),
    ):
        client.upload_directory(
            entity_id=entity_id,
            entity_type=Entity,
            name=directory_name,
            paths=paths,
            label=AssetLabel.sonata_circuit,
            metadata=None,
            transfer_config=MultipartDirectoryUploadTransferConfig(max_concurrency=1),
        )

    # have s3 upload fail:
    httpx_mock.add_response(
        method="POST",
        url=f"{api_url}/entity/{entity_id}/assets/directory/multipart-upload/initiate",
        match_headers=request_headers,
        json=json_response,
    )

    # mock PUT response only once, because 404 errors aren't retried
    httpx_mock.add_response(method="PUT", url="http://upload_url0_0", status_code=404)

    with pytest.raises(
        EntitySDKError,
        match=(
            r"Failed to upload part 1 of file .*\n"
            r"HTTP error 404 for PUT http://upload_url0_0"
        ),
    ):
        client.upload_directory(
            entity_id=entity_id,
            entity_type=Entity,
            name=directory_name,
            paths=paths,
            label=AssetLabel.sonata_circuit,
            metadata=None,
            transfer_config=MultipartDirectoryUploadTransferConfig(max_concurrency=1),
        )


def test_client_list_directory(
    client,
    httpx_mock,
    api_url,
    request_headers,
):
    entity_id = uuid.uuid4()
    asset_id = uuid.uuid4()

    date = "2025-01-01T00:00:00Z"
    httpx_mock.add_response(
        method="GET",
        url=f"{api_url}/entity/{entity_id}/assets/{asset_id}/list",
        match_headers=request_headers,
        json={
            "files": {
                "a/b/foo.txt": {"name": "a/b/foo.txt", "size": 1, "last_modified": date},
                "a/foo.txt": {"name": "a/foo.txt", "size": 2, "last_modified": date},
                "foo.txt": {"name": "foo.txt", "size": 3, "last_modified": date},
            }
        },
    )

    res = client.list_directory(
        entity_id=entity_id,
        entity_type=Entity,
        asset_id=asset_id,
    )
    assert isinstance(res, DetailedFileList)
    assert len(res.files) == 3
    assert isinstance(res.files[Path("a/b/foo.txt")], DetailedFile)
    assert res.files[Path("a/b/foo.txt")].name == "a/b/foo.txt"


@pytest.mark.parametrize("max_concurrent", [1, 4])
def test_client_download_directory_ignore_directory(
    tmp_path,
    client,
    httpx_mock,
    api_url,
    request_headers,
    max_concurrent,
):
    entity_id = uuid.uuid4()
    asset_id = uuid.uuid4()

    date = "2025-01-01T00:00:00Z"
    # for listing dirs
    httpx_mock.add_response(
        method="GET",
        url=f"{api_url}/entity/{entity_id}/assets/{asset_id}/list",
        match_headers=request_headers,
        json={
            "files": {
                "foo.txt": {"name": "foo.txt", "size": 3, "last_modified": date},
            }
        },
    )
    # for getting the asset
    httpx_mock.add_response(
        method="GET",
        url=f"{api_url}/entity/{entity_id}/assets/{asset_id}",
        match_headers=request_headers,
        json=_mock_asset_response(asset_id=asset_id) | {"is_directory": True},
    )

    # for downloading the asset
    httpx_mock.add_response(
        method="GET",
        url=f"{api_url}/entity/{entity_id}/assets/{asset_id}/download?asset_path=foo.txt",
        match_headers=request_headers,
        text="file contents",
    )

    res = client.download_directory(
        entity_id=entity_id,
        entity_type=Entity,
        asset_id=asset_id,
        output_path=tmp_path,
        ignore_directory_name=True,
        max_concurrent=max_concurrent,
    )
    assert len(res) == 1
    assert res[0] == (tmp_path / "foo.txt").absolute()


@pytest.mark.parametrize("max_concurrent", [1, 4])
def test_client_download_directory(
    tmp_path,
    client,
    httpx_mock,
    api_url,
    request_headers,
    max_concurrent,
):
    entity_id = uuid.uuid4()
    asset_id = uuid.uuid4()

    date = "2025-01-01T00:00:00Z"
    # for listing dirs
    httpx_mock.add_response(
        method="GET",
        url=f"{api_url}/entity/{entity_id}/assets/{asset_id}/list",
        match_headers=request_headers,
        json={
            "files": {
                "foo.txt": {"name": "foo.txt", "size": 3, "last_modified": date},
            }
        },
    )
    # for getting the asset
    httpx_mock.add_response(
        method="GET",
        url=f"{api_url}/entity/{entity_id}/assets/{asset_id}",
        match_headers=request_headers,
        json=_mock_asset_response(asset_id=asset_id) | {"is_directory": True},
    )

    # for downloading the asset
    httpx_mock.add_response(
        method="GET",
        url=f"{api_url}/entity/{entity_id}/assets/{asset_id}/download?asset_path=foo.txt",
        match_headers=request_headers,
        text="file contents",
    )

    res = client.download_directory(
        entity_id=entity_id,
        entity_type=Entity,
        asset_id=asset_id,
        output_path=tmp_path,
        ignore_directory_name=False,
    )
    assert len(res) == 1
    assert res[0] == (tmp_path / "path_to_asset/foo.txt").absolute()

    # fail if file already exists
    target = tmp_path / "foo"
    target.open("w").close()
    with pytest.raises(EntitySDKError):
        res = client.download_directory(
            entity_id=entity_id,
            entity_type=Entity,
            asset_id=asset_id,
            output_path=target,
            ignore_directory_name=False,
            max_concurrent=max_concurrent,
        )


@pytest.mark.parametrize("max_concurrent", [1, 4])
def test_client_download_directory__asset(
    tmp_path,
    client,
    httpx_mock,
    api_url,
    request_headers,
    max_concurrent,
):
    entity_id = uuid.uuid4()
    asset_id = uuid.uuid4()

    date = "2025-01-01T00:00:00Z"

    asset = Asset(
        id=asset_id,
        path="path_to_asset",
        full_path="/circuit",
        storage_type=StorageType.aws_s3_internal,
        is_directory=True,
        size=0,
        content_type="application/vnd.directory",
        label="sonata_circuit",
    )

    # for listing dirs
    httpx_mock.add_response(
        method="GET",
        url=f"{api_url}/entity/{entity_id}/assets/{asset_id}/list",
        match_headers=request_headers,
        json={
            "files": {
                "foo.txt": {"name": "foo.txt", "size": 3, "last_modified": date},
            }
        },
    )

    # for downloading the asset
    httpx_mock.add_response(
        method="GET",
        url=f"{api_url}/entity/{entity_id}/assets/{asset_id}/download?asset_path=foo.txt",
        match_headers=request_headers,
        text="file contents",
    )

    res = client.download_directory(
        entity_id=entity_id,
        entity_type=Entity,
        asset_id=asset,
        output_path=tmp_path,
        ignore_directory_name=False,
        max_concurrent=max_concurrent,
    )
    assert len(res) == 1
    assert res[0] == (tmp_path / "path_to_asset/foo.txt").absolute()


@patch("entitysdk.route.get_route_name")
def test_client_register_asset(
    mock_route,
    client,
    httpx_mock,
    api_url,
    request_headers,
):
    mock_route.return_value = "cell-morphology"

    entity_id = uuid.uuid4()
    asset_id = uuid.uuid4()

    httpx_mock.add_response(
        method="POST",
        url=f"{api_url}/cell-morphology/{entity_id}/assets/register",
        match_headers=request_headers,
        json=_mock_asset_response(asset_id=asset_id),
    )

    res = client.register_asset(
        entity_id=entity_id,
        entity_type=Entity,
        name="foo.swc",
        storage_path="path/to/foo.swc",
        storage_type=StorageType.aws_s3_open,
        is_directory=False,
        content_type=ContentType.application_swc,
        asset_label=AssetLabel.morphology,
    )

    assert res.id == asset_id
    assert res.status == "created"


@patch("entitysdk.route.get_route_name")
def test_client_get_entity_derivations(mock_route, client, httpx_mock, api_url, request_headers):
    mock_route.return_value = "circuit"
    entity_id = uuid.uuid4()

    used_id_1 = uuid.uuid4()
    used_id_2 = uuid.uuid4()

    def add_response(derivation_type: DerivationType):
        httpx_mock.add_response(
            method="GET",
            url=f"{api_url}/circuit/{entity_id}/derived-from?derivation_type={derivation_type}",
            match_headers=request_headers,
            json={
                "data": [
                    {"type": "circuit", "id": str(used_id_1)},
                    {"type": "circuit", "id": str(used_id_2)},
                ]
            },
        )

    add_response(DerivationType.circuit_extraction)
    res = client.get_entity_derivations(
        entity_id=entity_id, entity_type=Circuit, derivation_type=DerivationType.circuit_extraction
    ).all()
    assert len(res) == 2
    assert res[0].id == used_id_1
    assert res[1].id == used_id_2

    add_response(DerivationType.circuit_rewiring)
    res = client.get_entity_derivations(
        entity_id=entity_id, entity_type=Circuit, derivation_type=DerivationType.circuit_rewiring
    ).all()
    assert len(res) == 2
    assert res[0].id == used_id_1
    assert res[1].id == used_id_2

    add_response(DerivationType.unspecified)
    res = client.get_entity_derivations(
        entity_id=entity_id, entity_type=Circuit, derivation_type=DerivationType.unspecified
    ).all()
    assert len(res) == 2
    assert res[0].id == used_id_1
    assert res[1].id == used_id_2


def _mock_list_response(list_data):
    return {
        "data": list_data,
        "pagination": {"page": 1, "page_size": 10, "total_items": 2},
    }


@patch("entitysdk.route.get_route_name")
def test_client_get_entity_assets(
    mock_route, client, httpx_mock, api_url, request_headers, request_headers_no_context
):
    entity_id = uuid.uuid4()
    entity_type = "circuit"
    asset_id1 = uuid.uuid4()
    asset_id2 = uuid.uuid4()

    mock_route.return_value = entity_type

    httpx_mock.add_response(
        method="GET",
        url=f"{api_url}/circuit/{entity_id}/assets",
        match_headers=request_headers,
        json=_mock_list_response(
            [
                _mock_asset_response(asset_id=asset_id1),
                _mock_asset_response(asset_id=asset_id2),
            ],
        ),
    )

    assets = client.get_entity_assets(
        entity_id=entity_id,
        entity_type=Circuit,
    ).all()
    assert len(assets) == 2

    httpx_mock.add_response(
        method="GET",
        url=f"{api_url}/admin/circuit/{entity_id}/assets",
        match_headers=request_headers_no_context,
        json=_mock_list_response(
            [
                _mock_asset_response(asset_id=asset_id1),
            ],
        ),
    )

    assets = client.get_entity_assets(
        entity_id=entity_id,
        entity_type=Circuit,
        admin=True,
    ).all()
    assert len(assets) == 1


@patch("entitysdk.route.get_route_name")
def test_client_delete_entity(mock_route, clients, httpx_mock, api_url, request_headers_no_context):
    mock_route.return_value = "entity"

    entity_id = uuid.uuid4()

    httpx_mock.add_response(
        method="DELETE",
        url=f"{api_url}/entity/{entity_id}",
        match_headers=request_headers_no_context,
        json={"id": str(entity_id)},
    )

    clients.wout_context.delete_entity(entity_id=entity_id, entity_type=Entity)

    httpx_mock.add_response(
        method="DELETE",
        url=f"{api_url}/admin/entity/{entity_id}",
        match_headers=request_headers_no_context,
        json={"id": str(entity_id)},
    )

    clients.wout_context.delete_entity(entity_id=entity_id, entity_type=Entity, admin=True)


@pytest.mark.parametrize("client_fixture", ["client", "client_no_context"])
def test_client_admin_register_entity(client_fixture, request, httpx_mock, api_url, auth_token):
    client = request.getfixturevalue(client_fixture)
    entity_id = uuid.uuid4()
    project_id = uuid.uuid4()

    sent: list[httpx.Request] = []

    def callback(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(
            200, json={"id": str(entity_id), "authorized_project_id": str(project_id)}
        )

    httpx_mock.add_callback(callback, method="POST", url=f"{api_url}/admin/entity")

    registered = client.register_entity(
        entity=Entity(authorized_project_id=project_id),
        admin=True,
    )

    assert registered.id == entity_id
    assert registered.authorized_project_id == project_id

    assert len(sent) == 1
    headers = sent[0].headers
    assert headers["Authorization"] == f"Bearer {auth_token}"
    # the admin routes ignore the project headers, and the project is taken from the body
    assert "project-id" not in headers
    assert "virtual-lab-id" not in headers
    assert json.loads(sent[0].content)["authorized_project_id"] == str(project_id)


def test_client_register_entity_without_context__raises(client_no_context):
    with pytest.raises(EntitySDKError, match="A project context is mandatory for this operation."):
        client_no_context.register_entity(entity=Entity())


@patch("entitysdk.route.get_route_name")
def test_client_admin_get_entity_derivations(
    mock_route, client, httpx_mock, api_url, request_headers_no_context
):
    mock_route.return_value = "circuit"
    entity_id = uuid.uuid4()
    used_id = uuid.uuid4()

    httpx_mock.add_response(
        method="GET",
        url=f"{api_url}/admin/circuit/{entity_id}/derived-from?derivation_type=circuit_extraction",
        match_headers=request_headers_no_context,
        json={"data": [{"type": "circuit", "id": str(used_id)}]},
    )

    res = client.get_entity_derivations(
        entity_id=entity_id,
        entity_type=Circuit,
        derivation_type=DerivationType.circuit_extraction,
        admin=True,
    ).all()
    assert len(res) == 1
    assert res[0].id == used_id


@patch("entitysdk.route.get_route_name")
def test_client_admin_upload_content(
    mock_route, client, httpx_mock, api_url, request_headers_no_context
):
    mock_route.return_value = "entity"
    entity_id = uuid.uuid4()
    asset_id = uuid.uuid4()

    httpx_mock.add_response(
        method="POST",
        url=f"{api_url}/admin/entity/{entity_id}/assets",
        match_headers=request_headers_no_context,
        json=_mock_asset_response(asset_id=asset_id),
    )

    res = client.upload_content(
        entity_id=entity_id,
        entity_type=Entity,
        file_name="foo.swc",
        file_content=b"foo",
        file_content_type=ContentType.application_swc,
        asset_label=AssetLabel.morphology,
        admin=True,
    )
    assert res.id == asset_id


@patch("entitysdk.route.get_route_name")
def test_client_admin_list_directory(
    mock_route, client, httpx_mock, api_url, request_headers_no_context
):
    mock_route.return_value = "entity"
    entity_id = uuid.uuid4()
    asset_id = uuid.uuid4()
    date = "2025-01-01T00:00:00Z"

    httpx_mock.add_response(
        method="GET",
        url=f"{api_url}/admin/entity/{entity_id}/assets/{asset_id}/list",
        match_headers=request_headers_no_context,
        json={"files": {"foo.txt": {"name": "foo.txt", "size": 1, "last_modified": date}}},
    )

    res = client.list_directory(
        entity_id=entity_id,
        entity_type=Entity,
        asset_id=asset_id,
        admin=True,
    )
    assert isinstance(res, DetailedFileList)
    assert len(res.files) == 1


@patch("entitysdk.route.get_route_name")
def test_client_admin_upload_directory(
    mock_route, client, httpx_mock, api_url, request_headers_no_context, tmp_path
):
    mock_route.return_value = "entity"
    entity_id = uuid.uuid4()

    file_path = tmp_path / "file.txt"
    file_path.write_text("hello")

    with patch("entitysdk.core.upload_asset_directory") as mock_upload:
        mock_upload.return_value = _mock_asset_response(asset_id=uuid.uuid4())
        client.upload_directory(
            entity_id=entity_id,
            entity_type=Entity,
            name="my-dir",
            paths={Path("file.txt"): file_path},
            label=AssetLabel.morphology,
            admin=True,
        )
        _, kwargs = mock_upload.call_args
        assert kwargs["admin"] is True
        assert kwargs["project_context"] is None


def test_client_get_download_url(client, httpx_mock, api_url, request_headers):
    entity_id = uuid.uuid4()
    asset_id = uuid.uuid4()
    storage_url = "https://storage.example/file.bin?X-Amz-Signature=secret"
    httpx_mock.add_response(
        method="GET",
        url=f"{api_url}/entity/{entity_id}/assets/{asset_id}/download?asset_path=dir%2Ffile.bin",
        match_headers=request_headers,
        status_code=307,
        headers={"location": storage_url},
    )

    url = client.get_download_url(
        entity_id=entity_id,
        entity_type=Entity,
        asset_id=asset_id,
        asset_path="dir/file.bin",
    )
    assert url == storage_url


def test_client_get_download_url_without_asset_path(client, httpx_mock, api_url, request_headers):
    entity_id = uuid.uuid4()
    asset_id = uuid.uuid4()
    storage_url = "https://storage.example/single.bin"
    httpx_mock.add_response(
        method="GET",
        url=f"{api_url}/entity/{entity_id}/assets/{asset_id}/download",
        match_headers=request_headers,
        status_code=307,
        headers={"location": storage_url},
    )

    url = client.get_download_url(
        entity_id=entity_id,
        entity_type=Entity,
        asset_id=asset_id,
    )
    assert url == storage_url


def test_client_get_download_url_requires_redirect(client, httpx_mock, api_url, request_headers):
    entity_id = uuid.uuid4()
    asset_id = uuid.uuid4()
    httpx_mock.add_response(
        method="GET",
        url=f"{api_url}/entity/{entity_id}/assets/{asset_id}/download",
        match_headers=request_headers,
        status_code=200,
        content=b"not a redirect",
    )

    with pytest.raises(EntitySDKError, match="Expected a redirect"):
        client.get_download_url(
            entity_id=entity_id,
            entity_type=Entity,
            asset_id=asset_id,
        )


def test_client_get_download_url_request_error(client, httpx_mock, api_url, request_headers):
    entity_id = uuid.uuid4()
    asset_id = uuid.uuid4()
    httpx_mock.add_exception(RequestError("connection failed"))

    with pytest.raises(EntitySDKError, match="Request error: connection failed"):
        client.get_download_url(
            entity_id=entity_id,
            entity_type=Entity,
            asset_id=asset_id,
        )


def test_client_open_remote_file(client, httpx_mock, api_url, request_headers):
    entity_id = uuid.uuid4()
    asset_id = uuid.uuid4()
    blob = b"abcdefghij"
    get_url = "https://storage.example/file.bin?X-Amz-Signature=get"
    head_url = "https://storage.example/file.bin?X-Amz-Signature=head"
    download = f"{api_url}/entity/{entity_id}/assets/{asset_id}/download"
    httpx_mock.add_response(
        method="HEAD",
        url=download,
        match_headers=request_headers,
        status_code=307,
        headers={"location": head_url},
    )
    httpx_mock.add_response(
        method="HEAD",
        url=head_url,
        status_code=200,
        headers={"content-length": str(len(blob))},
    )
    httpx_mock.add_response(
        method="GET",
        url=download,
        match_headers=request_headers,
        status_code=307,
        headers={"location": get_url},
    )
    httpx_mock.add_response(
        method="GET",
        url=get_url,
        status_code=206,
        content=blob,
        match_headers={"Range": "bytes=0-9"},
    )

    remote = client.open_remote_file(
        entity_id=entity_id,
        entity_type=Entity,
        asset_id=asset_id,
        block_size=4,
    )
    with remote:
        assert remote.size == len(blob)
        assert remote._block_size == 4
        assert remote.read() == blob
        assert "storage.example" not in repr(remote)


def test_client_open_remote_file_requires_content_length(
    client, httpx_mock, api_url, request_headers
):
    entity_id = uuid.uuid4()
    asset_id = uuid.uuid4()
    head_url = "https://storage.example/file.bin?X-Amz-Signature=head"
    httpx_mock.add_response(
        method="HEAD",
        url=f"{api_url}/entity/{entity_id}/assets/{asset_id}/download",
        match_headers=request_headers,
        status_code=307,
        headers={"location": head_url},
    )
    httpx_mock.add_response(method="HEAD", url=head_url, status_code=200)

    with pytest.raises(EntitySDKError, match="Expected Content-Length"):
        client.open_remote_file(
            entity_id=entity_id,
            entity_type=Entity,
            asset_id=asset_id,
        )


def test_client_open_remote_file_storage_head_request_error(
    client, httpx_mock, api_url, request_headers
):
    entity_id = uuid.uuid4()
    asset_id = uuid.uuid4()
    head_url = "https://storage.example/file.bin?X-Amz-Signature=head"
    httpx_mock.add_response(
        method="HEAD",
        url=f"{api_url}/entity/{entity_id}/assets/{asset_id}/download",
        match_headers=request_headers,
        status_code=307,
        headers={"location": head_url},
    )
    httpx_mock.add_exception(RequestError("storage unreachable"), url=head_url, method="HEAD")

    with pytest.raises(EntitySDKError, match="Request error: storage unreachable"):
        client.open_remote_file(
            entity_id=entity_id,
            entity_type=Entity,
            asset_id=asset_id,
        )


@pytest.mark.parametrize(
    "strategy", [OpenFileStrategy.local_or_remote, OpenFileStrategy.remote_only]
)
def test_client_open_file__remote(client, httpx_mock, api_url, request_headers, strategy):
    entity_id = uuid.uuid4()
    asset_id = uuid.uuid4()
    blob = b"abcdefghij"
    get_url = "https://storage.example/file.bin?X-Amz-Signature=get"
    head_url = "https://storage.example/file.bin?X-Amz-Signature=head"
    download = f"{api_url}/entity/{entity_id}/assets/{asset_id}/download"
    httpx_mock.add_response(
        method="HEAD",
        url=download,
        match_headers=request_headers,
        status_code=307,
        headers={"location": head_url},
    )
    httpx_mock.add_response(
        method="HEAD", url=head_url, status_code=200, headers={"content-length": str(len(blob))}
    )
    httpx_mock.add_response(
        method="GET",
        url=download,
        match_headers=request_headers,
        status_code=307,
        headers={"location": get_url},
    )
    httpx_mock.add_response(
        method="GET",
        url=get_url,
        status_code=206,
        content=blob,
        match_headers={"Range": "bytes=0-9"},
    )

    with client.open_file(
        entity_id=entity_id, entity_type=Entity, asset_id=asset_id, strategy=strategy
    ) as f:
        assert type(f) is io.BufferedReader
        assert isinstance(f.raw, HttpFile)
        assert f.read() == blob


def test_client_open_remote_file__with_size_skips_head(
    client, httpx_mock, api_url, request_headers
):
    entity_id = uuid.uuid4()
    asset_id = uuid.uuid4()
    blob = b"abcdefghij"
    get_url = "https://storage.example/file.bin?X-Amz-Signature=get"
    download = f"{api_url}/entity/{entity_id}/assets/{asset_id}/download"
    httpx_mock.add_response(
        method="GET",
        url=download,
        match_headers=request_headers,
        status_code=307,
        headers={"location": get_url},
    )
    httpx_mock.add_response(
        method="GET",
        url=get_url,
        status_code=206,
        content=blob,
        match_headers={"Range": "bytes=0-9"},
    )

    with client.open_remote_file(
        entity_id=entity_id, entity_type=Entity, asset_id=asset_id, size=len(blob)
    ) as remote:
        assert remote.size == len(blob)
        assert remote.read() == blob


def test_client_open_remote_file__refreshes_an_expired_url(
    client, httpx_mock, api_url, request_headers
):
    entity_id = uuid.uuid4()
    asset_id = uuid.uuid4()
    blob = b"abcdefghij"
    old_url = "https://storage.example/file.bin?X-Amz-Signature=old"
    new_url = "https://storage.example/file.bin?X-Amz-Signature=new"
    download = f"{api_url}/entity/{entity_id}/assets/{asset_id}/download"
    locations = iter([old_url, new_url])
    httpx_mock.add_callback(
        lambda _: httpx.Response(307, headers={"location": next(locations)}),
        method="GET",
        url=download,
        match_headers=request_headers,
        is_reusable=True,
    )
    httpx_mock.add_response(method="GET", url=old_url, status_code=403)
    httpx_mock.add_response(method="GET", url=new_url, status_code=206, content=blob)

    with client.open_remote_file(
        entity_id=entity_id, entity_type=Entity, asset_id=asset_id, size=len(blob)
    ) as remote:
        assert remote.read(4) == blob[:4]
        assert remote.requests == 2


# ---------------------------------------------------------------- replace_file / replace_content

REPLACE_DIGEST = "ab" * 32


def _replaced_asset_json(asset_id, content: bytes):
    return {
        "id": str(asset_id),
        "path": "log.md",
        "full_path": "internal/log.md",
        "is_directory": False,
        "content_type": "text/markdown",
        "size": len(content),
        "status": "created",
        "meta": {},
        "sha256_digest": hashlib.sha256(content).hexdigest(),
        "label": "research_log_document",
        "storage_type": "aws_s3_internal",
    }


@pytest.mark.parametrize("as_str", [True, False])
def test_replace_file(tmp_path, client, httpx_mock, api_url, request_headers_no_context, as_str):
    entity_id, asset_id = uuid.uuid4(), uuid.uuid4()
    path = tmp_path / "log.md"
    path.write_bytes(b"# new")
    httpx_mock.add_response(
        method="PUT",
        url=f"{api_url}/admin/research-log/{entity_id}/assets/{asset_id}",
        match_headers=request_headers_no_context | {"If-Match": f'"{REPLACE_DIGEST}"'},
        match_files={"file": ("log.md", b"# new", "text/markdown")},
        json=_replaced_asset_json(asset_id, b"# new"),
    )
    result = client.replace_file(
        entity_id=entity_id,
        entity_type=ResearchLog,
        asset_id=asset_id,
        file_path=str(path) if as_str else path,
        file_content_type=ContentType.text_markdown,
        expected_sha256=REPLACE_DIGEST,
    )
    assert result.sha256_digest == hashlib.sha256(b"# new").hexdigest()
    assert result.size == 5


@pytest.mark.parametrize(
    "content",
    [b"# new", io.BytesIO(b"# new")],
    ids=["bytes", "stream"],
)
def test_replace_content(client, httpx_mock, api_url, request_headers_no_context, content):
    entity_id, asset_id = uuid.uuid4(), uuid.uuid4()
    httpx_mock.add_response(
        method="PUT",
        url=f"{api_url}/admin/research-log/{entity_id}/assets/{asset_id}",
        match_headers=request_headers_no_context | {"If-Match": f'"{REPLACE_DIGEST}"'},
        match_files={"file": ("upload.md", b"# new", "text/markdown")},
        json=_replaced_asset_json(asset_id, b"# new"),
    )
    result = client.replace_content(
        entity_id=entity_id,
        entity_type=ResearchLog,
        asset_id=asset_id,
        file_content=content,
        file_name="upload.md",
        file_content_type=ContentType.text_markdown,
        expected_sha256=REPLACE_DIGEST,
    )
    assert result.id == asset_id


@pytest.mark.parametrize("method", ["replace_file", "replace_content"])
def test_replace_raises_a_version_mismatch(tmp_path, client, httpx_mock, method):
    current = "cd" * 32
    httpx_mock.add_response(
        method="PUT",
        url=re.compile(r".*/admin/research-log/.*"),
        status_code=412,
        json={"error_code": "ASSET_VERSION_MISMATCH", "details": {"sha256_digest": current}},
    )
    path = tmp_path / "log.md"
    path.write_bytes(b"x")
    common = {
        "entity_id": uuid.uuid4(),
        "entity_type": ResearchLog,
        "asset_id": uuid.uuid4(),
        "file_content_type": ContentType.text_markdown,
        "expected_sha256": REPLACE_DIGEST,
    }
    extra = (
        {"file_path": path}
        if method == "replace_file"
        else {"file_content": b"x", "file_name": "log.md"}
    )
    with pytest.raises(AssetVersionMismatchError) as exc:
        getattr(client, method)(**common, **extra)
    assert exc.value.current_sha256 == current


# ---------------------------------------------------------------- add_directory_files


class _AddFilesServer:
    """Fake add endpoint and storage for one directory asset."""

    def __init__(self, httpx_mock, api_url):
        self.entity_id = uuid.uuid4()
        self.asset_id = uuid.uuid4()
        self.batches: list[list[str]] = []
        self.headers: list[httpx.Headers] = []
        self.stored: dict[str, bytes] = {}
        self._lock = threading.Lock()
        httpx_mock.add_callback(
            self._post,
            method="POST",
            url=f"{api_url}/research-log/{self.entity_id}/assets/{self.asset_id}/directory/add",
        )
        httpx_mock.add_callback(self._put, method="PUT", url=re.compile(r"http://s3\.test/.*"))

    def _post(self, request):
        files = json.loads(request.content)["files"]
        self.batches.append([f["path"] for f in files])
        self.headers.append(request.headers)
        return httpx.Response(
            200,
            json={
                "asset": {
                    "id": str(self.asset_id),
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
                },
                "files": {f["path"]: f"http://s3.test/{f['path']}" for f in files},
                "headers": {f["path"]: {"Content-Length": str(f["size"])} for f in files},
            },
        )

    def _put(self, request):
        with self._lock:
            self.stored[request.url.path.removeprefix("/")] = request.read()
        return httpx.Response(200)

    def add(self, client, paths, **kwargs):
        return client.add_directory_files(
            entity_id=self.entity_id,
            entity_type=ResearchLog,
            asset_id=self.asset_id,
            paths=paths,
            **kwargs,
        )


@pytest.fixture
def add_files_server(httpx_mock, api_url):
    return _AddFilesServer(httpx_mock, api_url)


def _local_files(tmp_path, count):
    files = []
    for index in range(count):
        local = tmp_path / f"local{index}.bin"
        local.write_bytes(f"data {index}".encode())
        files.append(local)
    return files


def test_add_directory_files_accepts_str_and_path_keys_and_values(
    tmp_path, client, add_files_server, request_headers
):
    one, two, three = _local_files(tmp_path, 3)
    asset = add_files_server.add(
        client, {"a.txt": one, Path("plots/b.txt"): str(two), "plots//c.txt/": three}
    )
    assert asset.id == add_files_server.asset_id
    assert add_files_server.batches == [["a.txt", "plots/b.txt", "plots/c.txt"]]
    assert add_files_server.stored == {
        "a.txt": b"data 0",
        "plots/b.txt": b"data 1",
        "plots/c.txt": b"data 2",
    }
    [headers] = add_files_server.headers
    for key, value in request_headers.items():
        assert headers[key] == value


@pytest.mark.parametrize(
    ("first", "second"),
    [("figs", "figs/"), ("a/b", "a/./b"), ("a/b", "a//b"), ("a.txt", Path("a.txt"))],
)
def test_add_directory_files_refuses_keys_that_name_the_same_file(
    tmp_path, client, add_files_server, first, second
):
    one, two = _local_files(tmp_path, 2)
    with pytest.raises(EntitySDKError, match="These paths name the same file"):
        add_files_server.add(client, {first: one, second: two})
    assert add_files_server.batches == []


def test_add_directory_files_default_transfer_config(tmp_path, client, add_files_server):
    locals_ = _local_files(tmp_path, 11)
    add_files_server.add(client, {f"f{i:02d}": local for i, local in enumerate(locals_)})
    assert [len(batch) for batch in add_files_server.batches] == [10, 1]


@pytest.mark.parametrize(
    "transfer_config",
    [DirectoryAddFilesTransferConfig(max_concurrency=3), {"max_concurrency": 3}],
    ids=["model", "dict"],
)
def test_add_directory_files_transfer_config(tmp_path, client, add_files_server, transfer_config):
    locals_ = _local_files(tmp_path, 7)
    add_files_server.add(
        client,
        {f"f{i}": local for i, local in enumerate(locals_)},
        transfer_config=transfer_config,
    )
    assert [len(batch) for batch in add_files_server.batches] == [3, 3, 1]
    assert len(add_files_server.stored) == 7


@pytest.mark.parametrize("max_concurrency", [0, -2])
def test_add_directory_files_refuses_a_concurrency_below_one(
    tmp_path, client, add_files_server, max_concurrency
):
    [local] = _local_files(tmp_path, 1)
    with pytest.raises(ValidationError):
        add_files_server.add(
            client, {"a": local}, transfer_config={"max_concurrency": max_concurrency}
        )
    assert add_files_server.batches == []


def test_add_directory_files_refuses_a_non_path_key(tmp_path, client, add_files_server):
    [local] = _local_files(tmp_path, 1)
    with pytest.raises(ValidationError):
        add_files_server.add(client, {1: local})


def test_add_directory_files_uses_the_given_project_context(
    tmp_path, client_no_context, add_files_server, auth_token
):
    [local] = _local_files(tmp_path, 1)
    other = ProjectContext(project_id=uuid.uuid4(), virtual_lab_id=uuid.uuid4())
    add_files_server.add(client_no_context, {"a": local}, project_context=other)
    [headers] = add_files_server.headers
    assert headers["project-id"] == str(other.project_id)
    assert headers["virtual-lab-id"] == str(other.virtual_lab_id)
    assert headers["authorization"] == f"Bearer {auth_token}"


def test_add_directory_files_without_a_project_context(
    tmp_path, client_no_context, add_files_server
):
    [local] = _local_files(tmp_path, 1)
    add_files_server.add(client_no_context, {"a": local})
    [headers] = add_files_server.headers
    assert "project-id" not in headers


def test_add_directory_files_raises_directory_add_files_error(
    tmp_path, client, httpx_mock, api_url
):
    entity_id, asset_id = uuid.uuid4(), uuid.uuid4()
    httpx_mock.add_response(
        method="POST",
        url=f"{api_url}/research-log/{entity_id}/assets/{asset_id}/directory/add",
        status_code=409,
        json={"error_code": "ASSET_DIRECTORY_FILE_DUPLICATED", "details": {"existing": ["a"]}},
    )
    [local] = _local_files(tmp_path, 1)
    with pytest.raises(DirectoryAddFilesError) as exc:
        client.add_directory_files(
            entity_id=entity_id,
            entity_type=ResearchLog,
            asset_id=asset_id,
            paths={"a": local},
        )
    assert exc.value.stored == []
    assert list(exc.value.failed) == ["a"]
    assert exc.value.not_attempted == []
    assert "ASSET_DIRECTORY_FILE_DUPLICATED" in str(exc.value)


@pytest.mark.parametrize(
    ("make_local", "error"),
    [
        (lambda tmp_path: tmp_path / "missing.bin", FileNotFoundError),
        (lambda tmp_path: tmp_path, IsADirectoryError),
    ],
)
def test_add_directory_files_raises_for_a_bad_local_path(
    tmp_path, client, add_files_server, make_local, error
):
    with pytest.raises(error):
        add_files_server.add(client, {"a.txt": make_local(tmp_path)})
    assert add_files_server.batches == []


@pytest.mark.parametrize(
    ("make_path", "error"),
    [
        (lambda tmp_path: tmp_path / "missing.md", FileNotFoundError),
        (lambda tmp_path: tmp_path, IsADirectoryError),
    ],
)
def test_replace_file_raises_for_a_bad_local_path(tmp_path, client, httpx_mock, make_path, error):
    sent = []
    httpx_mock.add_callback(lambda request: sent.append(request), url=re.compile(r".*"))
    with pytest.raises(error):
        client.replace_file(
            entity_id=uuid.uuid4(),
            entity_type=ResearchLog,
            asset_id=uuid.uuid4(),
            file_path=make_path(tmp_path),
            file_content_type=ContentType.text_markdown,
            expected_sha256=REPLACE_DIGEST,
        )
    assert sent == []
