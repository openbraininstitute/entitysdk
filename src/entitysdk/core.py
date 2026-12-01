"""Core SDK operations."""

import logging
import re
from collections.abc import Iterator
from io import SEEK_END, BufferedReader
from pathlib import Path
from typing import Literal, TypeVar

from entitysdk import serdes
from entitysdk.common import ProjectContext
from entitysdk.config import settings
from entitysdk.exception import EntitySDKError
from entitysdk.models.asset import (
    Asset,
    DetailedFileList,
    ExistingAssetMetadata,
    LocalAssetMetadata,
)
from entitysdk.models.core import Identifiable
from entitysdk.models.entity import Entity
from entitysdk.multipart_upload import (
    calculate_part_count,
    multipart_upload_asset_directory,
    multipart_upload_asset_file,
    upload_presigned_files,
)
from entitysdk.result import IteratorResult
from entitysdk.route import (
    directory_add_files_endpoint,
    get_assets_endpoint,
    get_entities_endpoint,
    get_entity_derivations_endpoint,
    get_version_endpoint,
)
from entitysdk.schemas.asset import (
    ASSET_POST_MAX_SIZE,
    DIRECTORY_ADD_FILES_MAX,
    S3_SINGLE_PUT_MAX_SIZE,
    DirectoryAddFile,
    DirectoryAddFilesRequest,
    DirectoryAddFilesResponse,
    MultipartDirectoryFileRequest,
    MultipartDirectoryUploadRequest,
    MultipartDirectoryUploadTransferConfig,
    MultipartUploadTransferConfig,
    overlapping_directory_paths,
    validate_filename_component,
    validate_relative_path_str,
)
from entitysdk.schemas.version import APIVersion
from entitysdk.token_manager import TokenManager
from entitysdk.types import (
    ID,
    AssetLabel,
    BytesOrStream,
    ContentType,
    DerivationType,
    FetchContentStrategy,
    FetchFileStrategy,
)
from entitysdk.utils.asset import resolve_asset_path
from entitysdk.utils.filesystem import (
    create_dir,
    get_filesize,
    validate_filename_extension_consistency,
)
from entitysdk.utils.http import (
    HTTPClient,
    HTTPTimeout,
    RequestError,
    make_db_api_request,
    stream_paginated_request,
    stream_response,
)
from entitysdk.utils.io import calculate_sha256_digest
from entitysdk.utils.store import LocalAssetStore

L = logging.getLogger(__name__)

TIdentifiable = TypeVar("TIdentifiable", bound=Identifiable)


def get_api_version(
    *,
    api_url: str,
    token_manager: TokenManager,
    http_client: HTTPClient,
) -> APIVersion:
    """Return the entitycore version."""
    url = get_version_endpoint(api_url=api_url)
    response = make_db_api_request(
        url=url,
        method="GET",
        token_manager=token_manager,
        http_client=http_client,
    )
    return APIVersion.model_validate_json(response.content)


def search_entities(
    *,
    api_url: str,
    entity_type: type[TIdentifiable],
    query: dict | None = None,
    limit: int | None,
    project_context: ProjectContext | None = None,
    token_manager: TokenManager,
    http_client: HTTPClient,
    admin: bool,
) -> IteratorResult[TIdentifiable]:
    """Search for entities.

    Args:
        api_url: the api url to entitycore service.
        entity_type: Type of the entity.
        query: Query parameters
        limit: Limit of the number of entities to yield or None.
        project_context: Project context.
        token_manager: Token manager to issue tokens.
        http_client: HTTP client.
        admin: Use admin endpoint if True

    Returns:
        List of entities.
    """
    url = get_entities_endpoint(
        api_url=api_url,
        entity_type=entity_type,
        admin=admin,
    )
    iterator: Iterator[dict] = stream_paginated_request(
        url=url,
        method="GET",
        parameters=query,
        limit=limit,
        project_context=project_context,
        token_manager=token_manager,
        http_client=http_client,
    )
    return IteratorResult(
        serdes.deserialize_model(json_data, entity_type) for json_data in iterator
    )


def get_entity(
    *,
    api_url: str,
    entity_id: ID,
    entity_type: type[TIdentifiable],
    project_context: ProjectContext | None = None,
    token_manager: TokenManager,
    options: dict | None = None,
    http_client: HTTPClient,
    admin: bool,
) -> TIdentifiable:
    """Instantiate entity with model ``entity_type`` from resource id."""
    url = get_entities_endpoint(
        api_url=api_url,
        entity_type=entity_type,
        entity_id=entity_id,
        admin=admin,
    )
    response = make_db_api_request(
        url=url,
        method="GET",
        json=None,
        parameters=options,
        project_context=project_context,
        token_manager=token_manager,
        http_client=http_client,
    )
    return serdes.deserialize_model_json(response.content, entity_type)


def get_entity_derivations(
    *,
    api_url: str,
    entity_id: ID,
    entity_type: type[Entity],
    project_context: ProjectContext | None,
    derivation_type: DerivationType,
    token_manager: TokenManager,
    http_client: HTTPClient,
    admin: bool,
) -> IteratorResult[Entity]:
    """Get derivations for entity."""
    url = get_entity_derivations_endpoint(
        api_url=api_url,
        entity_type=entity_type,
        entity_id=entity_id,
        admin=admin,
    )

    params = {"derivation_type": DerivationType(derivation_type)}

    response = make_db_api_request(
        url=url,
        method="GET",
        project_context=project_context,
        token_manager=token_manager,
        http_client=http_client,
        parameters=params,
    )
    return IteratorResult(
        serdes.deserialize_model(json_data, Entity) for json_data in response.json()["data"]
    )


def get_entity_asset(
    *,
    api_url: str,
    entity_id: ID,
    asset_id: ID,
    entity_type: type[Entity],
    project_context: ProjectContext | None,
    token_manager: TokenManager,
    http_client: HTTPClient,
    admin: bool = False,
) -> Asset:
    """Get an entity's asset metadata."""
    url = get_assets_endpoint(
        api_url=api_url,
        entity_type=entity_type,
        entity_id=entity_id,
        asset_id=asset_id,
        admin=admin,
    )
    response = make_db_api_request(
        url=url,
        method="GET",
        project_context=project_context,
        token_manager=token_manager,
        http_client=http_client,
    )
    return serdes.deserialize_model_json(response.content, Asset)


def get_entity_assets(
    *,
    api_url: str,
    entity_id: ID,
    entity_type: type[Entity],
    project_context: ProjectContext | None,
    token_manager: TokenManager,
    http_client: HTTPClient,
    admin: bool = False,
):
    """Get all assets of an entity."""
    url = get_assets_endpoint(
        api_url=api_url,
        entity_type=entity_type,
        entity_id=entity_id,
        asset_id=None,
        admin=admin,
    )
    response = make_db_api_request(
        url=url,
        method="GET",
        project_context=project_context,
        token_manager=token_manager,
        http_client=http_client,
    )
    return IteratorResult(
        serdes.deserialize_model(json_data, Asset) for json_data in response.json()["data"]
    )


def register_entity(
    *,
    api_url: str,
    entity: TIdentifiable,
    project_context: ProjectContext | None,
    token_manager: TokenManager,
    http_client: HTTPClient,
    admin: bool,
) -> TIdentifiable:
    """Register entity."""
    url = get_entities_endpoint(api_url=api_url, entity_type=type(entity), admin=admin)

    json_data = serdes.serialize_model(entity)

    response = make_db_api_request(
        url=url,
        method="POST",
        json=json_data,
        project_context=project_context,
        token_manager=token_manager,
        http_client=http_client,
    )
    return serdes.deserialize_model_json(response.content, type(entity))


def update_entity(
    *,
    api_url: str,
    entity_id: ID,
    entity_type: type[TIdentifiable],
    attrs_or_entity: dict | Identifiable,
    project_context: ProjectContext | None,
    token_manager: TokenManager,
    http_client: HTTPClient,
    admin: bool,
) -> TIdentifiable:
    """Update entity."""
    if isinstance(attrs_or_entity, dict):
        json_data = serdes.serialize_dict(attrs_or_entity)
    else:
        json_data = serdes.serialize_model(attrs_or_entity)

    url = get_entities_endpoint(
        api_url=api_url,
        entity_type=entity_type,
        entity_id=entity_id,
        admin=admin,
    )

    response = make_db_api_request(
        url=url,
        method="PATCH",
        json=json_data,
        project_context=project_context,
        token_manager=token_manager,
        http_client=http_client,
    )

    return serdes.deserialize_model_json(response.content, entity_type)


def delete_entity(
    *,
    api_url: str,
    entity_id: ID,
    entity_type: type[Identifiable],
    token_manager: TokenManager,
    http_client: HTTPClient,
    admin: bool,
) -> None:
    """Delete entity."""
    url = get_entities_endpoint(
        api_url=api_url,
        entity_type=entity_type,
        entity_id=entity_id,
        admin=admin,
    )
    make_db_api_request(
        url=url,
        method="DELETE",
        token_manager=token_manager,
        http_client=http_client,
    )


def upload_asset_file(
    *,
    api_url: str,
    entity_id: ID,
    entity_type: type[Entity],
    asset_path: Path,
    asset_metadata: LocalAssetMetadata,
    project_context: ProjectContext | None,
    token_manager: TokenManager,
    http_client: HTTPClient,
    transfer_config: MultipartUploadTransferConfig | None = None,
    admin: bool,
) -> Asset:
    """Upload asset to an existing entity's endpoint from a file path."""
    transfer_config = transfer_config or MultipartUploadTransferConfig()

    if get_filesize(asset_path) > transfer_config.threshold:
        L.info("File is being uploaded using multipart upload")
        return multipart_upload_asset_file(
            api_url=api_url,
            entity_id=entity_id,
            entity_type=entity_type,
            asset_path=asset_path,
            asset_metadata=asset_metadata,
            project_context=project_context,
            token_manager=token_manager,
            transfer_config=transfer_config,
            http_client=http_client,
            admin=admin,
        )
    with open(asset_path, "rb") as file_content:
        return upload_asset_content(
            api_url=api_url,
            entity_id=entity_id,
            entity_type=entity_type,
            asset_content=file_content,
            asset_metadata=asset_metadata,
            project_context=project_context,
            token_manager=token_manager,
            http_client=http_client,
            admin=admin,
        )


def upload_asset_content(
    *,
    api_url: str,
    entity_id: ID,
    entity_type: type[Entity],
    asset_content: BytesOrStream,
    asset_metadata: LocalAssetMetadata,
    project_context: ProjectContext | None,
    token_manager: TokenManager,
    http_client: HTTPClient,
    admin: bool,
) -> Asset:
    """Upload asset to an existing entity's endpoint from a file-like object."""
    files = {
        "file": (
            asset_metadata.file_name,
            asset_content,
            asset_metadata.content_type,
        )
    }
    url = get_assets_endpoint(
        api_url=api_url,
        entity_type=entity_type,
        entity_id=entity_id,
        asset_id=None,
        admin=admin,
    )
    response = make_db_api_request(
        url=url,
        method="POST",
        files=files,
        data={"label": asset_metadata.label} if asset_metadata.label else None,
        project_context=project_context,
        token_manager=token_manager,
        http_client=http_client,
    )
    return serdes.deserialize_model_json(response.content, Asset)


def upload_asset_directory(
    *,
    api_url: str,
    entity_id: ID,
    entity_type: type[Entity],
    name: str,
    paths: dict[Path, Path],
    metadata: dict | None = None,
    label: AssetLabel,
    project_context: ProjectContext | None,
    token_manager: TokenManager,
    http_client: HTTPClient,
    transfer_config: MultipartDirectoryUploadTransferConfig | None = None,
    admin: bool,
) -> Asset:
    """Upload a group of files to a directory using multipart-upload."""
    transfer_config = transfer_config or MultipartDirectoryUploadTransferConfig()

    files = []
    for relative_path, local_path in paths.items():
        filesize = get_filesize(local_path)
        files.append(
            MultipartDirectoryFileRequest(
                filename=str(relative_path),
                filesize=filesize,
                sha256_digest=calculate_sha256_digest(local_path),
                preferred_part_count=calculate_part_count(filesize),
            )
        )

    upload_request = MultipartDirectoryUploadRequest(
        directory_name=name,
        label=label,
        meta=metadata,
        files=files,
    )

    return multipart_upload_asset_directory(
        api_url=api_url,
        entity_id=entity_id,
        entity_type=entity_type,
        project_context=project_context,
        http_client=http_client,
        token_manager=token_manager,
        transfer_config=transfer_config,
        upload_request=upload_request,
        paths=paths,
        admin=admin,
    )


_SHA256_HEX = re.compile(r"^[a-fA-F0-9]{64}$")


def _quoted_if_match(expected_sha256: str) -> str:
    """Return one SHA-256 digest as a quoted If-Match value."""
    digest = expected_sha256.strip()
    if len(digest) == 66 and digest.startswith('"') and digest.endswith('"'):
        digest = digest[1:-1]
    if _SHA256_HEX.fullmatch(digest) is None:
        raise EntitySDKError(
            "expected_sha256 must be one SHA-256 digest, 64 hexadecimal characters."
        )
    return f'"{digest.lower()}"'


def _filename_component(file_name: str) -> str:
    """Return file_name when it is a single path component."""
    try:
        return validate_filename_component(file_name)
    except ValueError as exc:
        raise EntitySDKError(str(exc)) from exc


def _ensure_replace_size(size: int) -> None:
    """Refuse a replace larger than the backend's small-file upload."""
    if size > ASSET_POST_MAX_SIZE:
        raise EntitySDKError(
            f"File is {size} bytes. A replaced file must be at most {ASSET_POST_MAX_SIZE} bytes."
        )


def _content_size(content: BytesOrStream) -> int | None:
    """Return the size of bytes or a seekable stream."""
    if isinstance(content, bytes):
        return len(content)
    seekable = getattr(content, "seekable", None)
    if not callable(seekable) or not seekable():
        return None
    position = content.tell()
    end = content.seek(0, SEEK_END)
    content.seek(position)
    return end


def replace_asset_file(
    *,
    api_url: str,
    entity_id: ID,
    entity_type: type[Entity],
    asset_id: ID,
    asset_path: Path,
    content_type: ContentType,
    expected_sha256: str,
    token_manager: TokenManager,
    http_client: HTTPClient,
) -> Asset:
    """Replace a file asset from a local path. Its id, path, and label stay the same."""
    path = Path(asset_path)
    _ensure_replace_size(get_filesize(path))
    with path.open("rb") as file_content:
        return replace_asset_content(
            api_url=api_url,
            entity_id=entity_id,
            entity_type=entity_type,
            asset_id=asset_id,
            asset_content=file_content,
            file_name=path.name,
            content_type=content_type,
            expected_sha256=expected_sha256,
            token_manager=token_manager,
            http_client=http_client,
        )


def replace_asset_content(
    *,
    api_url: str,
    entity_id: ID,
    entity_type: type[Entity],
    asset_id: ID,
    asset_content: BytesOrStream,
    file_name: str,
    content_type: ContentType,
    expected_sha256: str,
    token_manager: TokenManager,
    http_client: HTTPClient,
) -> Asset:
    """Replace a file asset from bytes or a stream. Its id, path, and label stay the same.

    The request is ``PUT`` on the admin asset route, with ``If-Match`` set to
    ``expected_sha256``. The backend writes the new bytes only when that digest is still
    current, and it requires the same content type as the asset.
    """
    name = _filename_component(file_name)
    if (size := _content_size(asset_content)) is not None:
        _ensure_replace_size(size)
    url = get_assets_endpoint(
        api_url=api_url,
        entity_type=entity_type,
        entity_id=entity_id,
        asset_id=asset_id,
        admin=True,
    )
    response = make_db_api_request(
        url=url,
        method="PUT",
        files={"file": (name, asset_content, content_type)},
        headers={"If-Match": _quoted_if_match(expected_sha256)},
        token_manager=token_manager,
        http_client=http_client,
    )
    return serdes.deserialize_model_json(response.content, Asset)


def _relative_posix(path: Path) -> str:
    """Return a normalized relative path, or raise EntitySDKError."""
    try:
        return validate_relative_path_str(Path(path).as_posix())
    except ValueError as exc:
        raise EntitySDKError(str(exc)) from exc


def _prepare_directory_files(
    paths: dict[Path, Path],
) -> list[tuple[DirectoryAddFile, Path]]:
    """Hash the local files and build the directory-add payload."""
    if not paths:
        raise EntitySDKError("At least one file is required.")
    prepared: list[tuple[DirectoryAddFile, Path]] = []
    for relative, local in paths.items():
        posix = _relative_posix(relative)
        local_path = Path(local)
        size = get_filesize(local_path)
        if size > S3_SINGLE_PUT_MAX_SIZE:
            raise EntitySDKError(
                f"{posix} is {size} bytes. "
                f"A file added to a directory must be at most {S3_SINGLE_PUT_MAX_SIZE} bytes."
            )
        prepared.append(
            (
                DirectoryAddFile(
                    path=posix,
                    size=size,
                    sha256_digest=calculate_sha256_digest(local_path),
                ),
                local_path,
            )
        )
    if message := overlapping_directory_paths([item.path for item, _local in prepared]):
        raise EntitySDKError(message)
    return prepared


def _presigned_uploads(
    batch: list[tuple[DirectoryAddFile, Path]],
    added: DirectoryAddFilesResponse,
) -> list[tuple[str, Path, str, dict[str, str]]]:
    """Pair each requested file with the link and headers the backend signed."""
    uploads: list[tuple[str, Path, str, dict[str, str]]] = []
    for item, local_path in batch:
        relative = Path(item.path)
        if relative not in added.files or relative not in added.headers:
            raise EntitySDKError(f"The server did not return an upload link for {item.path}.")
        headers = dict(added.headers[relative])
        if headers.get("Content-Length") != str(item.size):
            raise EntitySDKError(
                f"Upload link for {item.path} has Content-Length "
                f"{headers.get('Content-Length')!r}, expected {item.size}."
            )
        uploads.append((item.path, local_path, added.files[relative], headers))
    return uploads


def add_directory_files(
    *,
    api_url: str,
    entity_id: ID,
    entity_type: type[Entity],
    asset_id: ID,
    paths: dict[Path, Path],
    project_context: ProjectContext | None,
    token_manager: TokenManager,
    http_client: HTTPClient,
    max_concurrency: int,
) -> Asset:
    """Add files to an existing directory asset and upload their bytes."""
    if max_concurrency < 1:
        raise EntitySDKError("max_concurrency must be at least 1.")
    prepared = _prepare_directory_files(paths)
    L.info("Adding %d file(s) to directory asset %s", len(prepared), asset_id)
    url = directory_add_files_endpoint(
        api_url=api_url,
        entity_id=entity_id,
        entity_type=entity_type,
        asset_id=asset_id,
    )
    asset: Asset | None = None
    for start in range(0, len(prepared), DIRECTORY_ADD_FILES_MAX):
        batch = prepared[start : start + DIRECTORY_ADD_FILES_MAX]
        request = DirectoryAddFilesRequest(files=[item for item, _local in batch])
        response = make_db_api_request(
            url=url,
            method="POST",
            json=request.model_dump(mode="json"),
            project_context=project_context,
            token_manager=token_manager,
            http_client=http_client,
        )
        added = DirectoryAddFilesResponse.model_validate_json(response.content)
        upload_presigned_files(
            files=_presigned_uploads(batch, added),
            http_client=http_client,
            max_concurrency=max_concurrency,
        )
        asset = added.asset
    if asset is None:
        raise EntitySDKError("At least one file is required.")
    return asset


def list_directory(
    *,
    api_url: str,
    entity_id: ID,
    entity_type: type[Entity],
    asset_id: ID,
    token_manager: TokenManager,
    project_context: ProjectContext | None = None,
    http_client: HTTPClient,
    admin: bool,
) -> DetailedFileList:
    """List all files within an asset directory."""
    url = (
        get_assets_endpoint(
            api_url=api_url,
            entity_type=entity_type,
            entity_id=entity_id,
            asset_id=asset_id,
            admin=admin,
        )
        + "/list"
    )
    response = make_db_api_request(
        url=url,
        method="GET",
        project_context=project_context,
        token_manager=token_manager,
        http_client=http_client,
    )
    return serdes.deserialize_model_json(response.content, DetailedFileList)


def fetch_asset_file(
    *,
    api_url: str,
    entity_id: ID,
    entity_type: type[Entity],
    asset_or_id: ID | Asset,
    output_path: Path,
    asset_path: Path | None = None,
    project_context: ProjectContext | None = None,
    token_manager: TokenManager,
    http_client: HTTPClient,
    local_store: LocalAssetStore | None = None,
    strategy: FetchFileStrategy,
    admin: bool,
) -> Path:
    """Fetch asset file."""
    if isinstance(asset_or_id, ID):
        asset = get_entity_asset(
            api_url=api_url,
            entity_id=entity_id,
            entity_type=entity_type,
            asset_id=asset_or_id,
            project_context=project_context,
            http_client=http_client,
            token_manager=token_manager,
            admin=admin,
        )
    else:
        asset = asset_or_id

    source_path = resolve_asset_path(asset, directory_file=asset_path)
    target_path = Path(output_path)

    if not asset.is_directory:
        target_path = (
            target_path / asset.path
            if target_path.is_dir()
            else validate_filename_extension_consistency(target_path, Path(asset.path).suffix)
        )

    create_dir(target_path.parent)

    def download_file():
        return download_asset_file(
            api_url=api_url,
            entity_id=entity_id,
            entity_type=entity_type,
            asset_id=asset.id,
            target_path=target_path,
            token_manager=token_manager,
            project_context=project_context,
            http_client=http_client,
            asset_path=asset_path,
            admin=admin,
        )

    def try_copy_path() -> Path | None:
        if local_store is None:
            return None

        if local_store.path_exists(source_path):
            return local_store.copy_path(path=source_path, target_path=target_path)

        return None

    def try_link_path() -> Path | None:
        if local_store is None:
            return None

        if local_store.path_exists(source_path):
            return local_store.link_path(path=source_path, target_path=target_path)

        return None

    match strategy:
        case FetchFileStrategy.copy_only:
            if path := try_copy_path():
                return path
            raise EntitySDKError("copy strategy failed: Asset path not found in store")
        case FetchFileStrategy.copy_or_download:
            if path := try_copy_path():
                return path
            return download_file()
        case FetchFileStrategy.link_only:
            if path := try_link_path():
                return path
            raise EntitySDKError("link strategy failed: Asset path not found in store")
        case FetchFileStrategy.link_or_download:
            if path := try_link_path():
                return path
            return download_file()
        case FetchFileStrategy.download_only:
            return download_file()
        case _:
            raise EntitySDKError(f"{strategy} strategy failed: Unsupported strategy")


def _asset_download_request(
    *,
    api_url: str,
    entity_id: ID,
    entity_type: type[Entity],
    asset_id: ID,
    token_manager: TokenManager,
    project_context: ProjectContext | None,
    asset_path: Path | None,
    admin: bool,
) -> tuple[str, dict[str, str], dict[str, str]]:
    """Build the download URL, auth headers, and query params for an asset file.

    Returns:
        ``(download_url, headers, parameters)`` for entitycore's ``/download`` endpoint.
    """
    asset_endpoint = get_assets_endpoint(
        api_url=api_url,
        entity_type=entity_type,
        entity_id=entity_id,
        asset_id=asset_id,
        admin=admin,
    )
    headers = {"Authorization": f"Bearer {token_manager.get_token()}"}
    if project_context:
        headers["project-id"] = str(project_context.project_id)
        if vlab_id := project_context.virtual_lab_id:
            headers["virtual-lab-id"] = str(vlab_id)
    parameters = {"asset_path": str(asset_path)} if asset_path else {}
    return f"{asset_endpoint}/download", headers, parameters


def _asset_storage_redirect_url(
    *,
    api_url: str,
    entity_id: ID,
    entity_type: type[Entity],
    asset_id: ID,
    token_manager: TokenManager,
    project_context: ProjectContext | None,
    http_client: HTTPClient,
    asset_path: Path | None,
    admin: bool,
    method: Literal["GET", "HEAD"],
) -> str:
    """Ask entitycore ``/download`` without following the redirect; return ``Location``."""
    url, headers, parameters = _asset_download_request(
        api_url=api_url,
        entity_id=entity_id,
        entity_type=entity_type,
        asset_id=asset_id,
        token_manager=token_manager,
        project_context=project_context,
        asset_path=asset_path,
        admin=admin,
    )
    try:
        response = http_client.request(
            method,
            url,
            params=parameters,
            headers=headers,
            follow_redirects=False,
            timeout=HTTPTimeout(
                connect=settings.connect_timeout,
                read=settings.read_timeout,
                write=settings.write_timeout,
                pool=settings.pool_timeout,
            ),
        )
    except RequestError as err:
        raise EntitySDKError(f"Request error: {err}") from err
    location = response.headers.get("location")
    if not response.is_redirect or location is None:
        target = f"asset_path={asset_path}" if asset_path is not None else f"asset_id={asset_id}"
        raise EntitySDKError(
            f"Expected a redirect to storage for {target}, got {response.status_code}"
        )
    return location


def get_asset_download_url(
    *,
    api_url: str,
    entity_id: ID,
    entity_type: type[Entity],
    asset_id: ID,
    token_manager: TokenManager,
    project_context: ProjectContext | None = None,
    http_client: HTTPClient,
    asset_path: Path | None = None,
    admin: bool,
) -> str:
    """Return the presigned storage URL for an asset file.

    Asks entitycore's ``/download`` without following the redirect. The URL is signed and
    short-lived: use it at once, never store or log it.

    Args:
        api_url: the api url to entitycore service.
        entity_id: Resource id.
        entity_type: Resource type.
        asset_id: Asset id.
        token_manager: Authorization access token manager.
        project_context: Optional project context for ``project-id`` / ``virtual-lab-id`` headers.
        http_client: HTTP client used for the request.
        asset_path: For directory assets, path within the directory to the file.
        admin: Whether to use admin endpoints.

    Returns:
        The ``Location`` header of the redirect to storage.

    Raises:
        EntitySDKError: No redirect, or the request failed (network error, timeout).
    """
    return _asset_storage_redirect_url(
        api_url=api_url,
        entity_id=entity_id,
        entity_type=entity_type,
        asset_id=asset_id,
        token_manager=token_manager,
        project_context=project_context,
        http_client=http_client,
        asset_path=asset_path,
        admin=admin,
        method="GET",
    )


def get_asset_size(
    *,
    api_url: str,
    entity_id: ID,
    entity_type: type[Entity],
    asset_id: ID,
    token_manager: TokenManager,
    project_context: ProjectContext | None = None,
    http_client: HTTPClient,
    asset_path: Path | None = None,
    admin: bool,
) -> int:
    """Return the asset file size in bytes via ``HEAD`` on entitycore ``/download``.

    Args:
        api_url: the api url to entitycore service.
        entity_id: Resource id.
        entity_type: Resource type.
        asset_id: Asset id.
        token_manager: Authorization access token manager.
        project_context: Optional project context for ``project-id`` / ``virtual-lab-id`` headers.
        http_client: HTTP client used for the request.
        asset_path: For directory assets, path within the directory to the file.
        admin: Whether to use admin endpoints.

    Returns:
        File size from the storage ``Content-Length`` header.

    Raises:
        EntitySDKError: No redirect, missing ``Content-Length``, or the request failed.
    """
    head_url = _asset_storage_redirect_url(
        api_url=api_url,
        entity_id=entity_id,
        entity_type=entity_type,
        asset_id=asset_id,
        token_manager=token_manager,
        project_context=project_context,
        http_client=http_client,
        asset_path=asset_path,
        admin=admin,
        method="HEAD",
    )
    try:
        response = http_client.head(
            head_url,
            follow_redirects=True,
            timeout=HTTPTimeout(
                connect=settings.connect_timeout,
                read=settings.read_timeout,
                write=settings.write_timeout,
                pool=settings.pool_timeout,
            ),
        )
    except RequestError as err:
        raise EntitySDKError(f"Request error: {err}") from err
    content_length = response.headers.get("content-length")
    if content_length is None:
        target = f"asset_path={asset_path}" if asset_path is not None else f"asset_id={asset_id}"
        raise EntitySDKError(f"Expected Content-Length from storage HEAD for {target}")
    return int(content_length)


def download_asset_file(
    *,
    api_url: str,
    entity_id: ID,
    entity_type: type[Entity],
    asset_id: ID,
    target_path: Path,
    token_manager: TokenManager,
    project_context: ProjectContext | None = None,
    http_client: HTTPClient,
    asset_path: Path | None = None,
    admin: bool,
) -> Path:
    """Download an asset from the entitycore download endpoint to a local file.

    Streams the HTTP response body to ``target_path`` without loading the full
    payload into memory.

    Args:
        api_url: the api url to entitycore service.
        entity_id: Resource id
        entity_type: Resource type
        asset_id: Asset id
        target_path: Local path to write the downloaded bytes.
        token_manager: Authorization access token manager.
        project_context: Optional project context for ``project-id`` / ``virtual-lab-id`` headers.
        http_client: HTTP client used for the streaming request.
        asset_path: For directory assets, path within the directory to the file.
        admin: Whether to use admin endpoints.

    Returns:
        ``target_path`` after the download completes.
    """
    url, headers, parameters = _asset_download_request(
        api_url=api_url,
        entity_id=entity_id,
        entity_type=entity_type,
        asset_id=asset_id,
        token_manager=token_manager,
        project_context=project_context,
        asset_path=asset_path,
        admin=admin,
    )
    with target_path.open("wb") as f:
        for chunk in stream_response(
            url=url,
            method="GET",
            headers=headers,
            parameters=parameters,
            http_client=http_client,
        ):
            if chunk:
                f.write(chunk)
    return target_path


def _local_store_path(
    *,
    api_url: str,
    entity_id: ID,
    entity_type: type[Entity],
    asset_or_id: ID | Asset,
    asset_path: Path | None,
    project_context: ProjectContext | None,
    token_manager: TokenManager,
    http_client: HTTPClient,
    local_store: LocalAssetStore | None,
    admin: bool,
) -> Path | None:
    """Return the asset path within the local store if it exists there, else None."""
    if local_store is None:
        return None

    if isinstance(asset_or_id, Asset):
        asset = asset_or_id
    else:
        asset = get_entity_asset(
            api_url=api_url,
            entity_id=entity_id,
            entity_type=entity_type,
            asset_id=asset_or_id,
            project_context=project_context,
            http_client=http_client,
            token_manager=token_manager,
            admin=admin,
        )

    source_path = resolve_asset_path(asset, directory_file=asset_path)
    return source_path if local_store.path_exists(source_path) else None


def open_asset_file(
    *,
    api_url: str,
    entity_id: ID,
    entity_type: type[Entity],
    asset_id: ID,
    asset_path: Path | None = None,
    project_context: ProjectContext | None = None,
    token_manager: TokenManager,
    http_client: HTTPClient,
    local_store: LocalAssetStore | None = None,
    admin: bool,
) -> BufferedReader | None:
    """Open an asset file from the local store, or return None if it is not there."""
    source_path = _local_store_path(
        api_url=api_url,
        entity_id=entity_id,
        entity_type=entity_type,
        asset_or_id=asset_id,
        asset_path=asset_path,
        project_context=project_context,
        token_manager=token_manager,
        http_client=http_client,
        local_store=local_store,
        admin=admin,
    )
    if source_path is None or local_store is None:
        return None
    return local_store.open_path(source_path)


def fetch_asset_content(
    *,
    api_url: str,
    entity_id: ID,
    entity_type: type[Entity],
    asset_or_id: ID | Asset,
    asset_path: Path | None = None,
    project_context: ProjectContext | None = None,
    token_manager: TokenManager,
    http_client: HTTPClient,
    local_store: LocalAssetStore | None = None,
    strategy: FetchContentStrategy,
    admin: bool,
) -> bytes:
    """Fetch asset content.

    Args:
        api_url: the api url to entitycore service.
        entity_id: Resource id
        entity_type: Resource type
        asset_or_id: Asset id
        asset_path: for asset directories, the path within the directory to the file
        project_context: Project context.
        token_manager: Authorization access token manager.
        http_client: HTTP client.
        local_store: LocalAssetStore for using a local store.
        strategy: Output strategy to fetch the asset content.
        admin: Whether to use admin endpoints.

    Returns:
        Asset content in bytes.
    """
    asset_id = asset_or_id.id if isinstance(asset_or_id, Asset) else asset_or_id

    def try_read_from_store() -> bytes | None:
        source_path = _local_store_path(
            api_url=api_url,
            entity_id=entity_id,
            entity_type=entity_type,
            asset_or_id=asset_or_id,
            asset_path=asset_path,
            project_context=project_context,
            token_manager=token_manager,
            http_client=http_client,
            local_store=local_store,
            admin=admin,
        )
        if source_path is None or local_store is None:
            return None
        return local_store.read_bytes(source_path)

    def download_content():
        asset_endpoint = get_assets_endpoint(
            api_url=api_url,
            entity_type=entity_type,
            entity_id=entity_id,
            asset_id=asset_id,
            admin=admin,
        )
        return make_db_api_request(
            url=f"{asset_endpoint}/download",
            method="GET",
            parameters={"asset_path": str(asset_path)} if asset_path else {},
            project_context=project_context,
            token_manager=token_manager,
            http_client=http_client,
        ).content

    match strategy:
        case FetchContentStrategy.local_only:
            if content := try_read_from_store():
                return content
            raise EntitySDKError("copy strategy failed: No asset path found in store.")
        case FetchContentStrategy.local_or_download:
            if content := try_read_from_store():
                return content
            return download_content()
        case FetchContentStrategy.download_only:
            return download_content()
        case _:
            raise EntitySDKError(f"{strategy} failed: Unsupported strategy")


def delete_asset(
    *,
    api_url: str,
    entity_id: ID,
    asset_id: ID,
    entity_type: type[Entity],
    project_context: ProjectContext | None,
    token_manager: TokenManager,
    http_client: HTTPClient,
    admin: bool,
) -> Asset:
    """Delete asset."""
    url = get_assets_endpoint(
        api_url=api_url,
        entity_type=entity_type,
        entity_id=entity_id,
        asset_id=asset_id,
        admin=admin,
    )
    response = make_db_api_request(
        url=url,
        method="DELETE",
        project_context=project_context,
        token_manager=token_manager,
        http_client=http_client,
    )
    return serdes.deserialize_model_json(response.content, Asset)


def register_asset(
    *,
    api_url: str,
    entity_id: ID,
    entity_type: type[Entity],
    asset_metadata: ExistingAssetMetadata,
    project_context: ProjectContext | None,
    token_manager: TokenManager,
    http_client: HTTPClient,
    admin: bool,
) -> Asset:
    """Register a file or directory already existing."""
    url = (
        get_assets_endpoint(
            api_url=api_url,
            entity_type=entity_type,
            entity_id=entity_id,
            asset_id=None,
            admin=admin,
        )
        + "/register"
    )
    response = make_db_api_request(
        url=url,
        method="POST",
        json=asset_metadata.model_dump(),
        project_context=project_context,
        token_manager=token_manager,
        http_client=http_client,
    )
    return serdes.deserialize_model_json(response.content, Asset)
