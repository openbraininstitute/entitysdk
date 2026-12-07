"""Identifiable SDK client."""

import concurrent.futures
import os
from functools import partial
from io import BufferedReader
from pathlib import Path
from typing import Annotated, Any

from pydantic import AfterValidator, validate_call

from entitysdk import core
from entitysdk.common import ProjectContext, parse_vlab_url
from entitysdk.compat import Self
from entitysdk.exception import EntitySDKError
from entitysdk.http_file import DEFAULT_BLOCK_SIZE, HttpFile
from entitysdk.models.asset import (
    Asset,
    DetailedFileList,
    ExistingAssetMetadata,
    LocalAssetMetadata,
)
from entitysdk.models.core import Identifiable
from entitysdk.models.entity import Entity
from entitysdk.models.types import (
    RegisteredAssetOrId,
    RegisteredEntity,
    TIdentifiable,
    ensure_id_is_none,
)
from entitysdk.result import IteratorResult
from entitysdk.schemas.asset import (
    DirectoryAddFilesTransferConfig,
    DownloadedAssetFile,
    MultipartDirectoryUploadTransferConfig,
    MultipartUploadTransferConfig,
)
from entitysdk.schemas.version import APIVersion
from entitysdk.token_manager import TokenFromValue, TokenManager
from entitysdk.types import (
    ID,
    AssetLabel,
    AssetStatus,
    BytesOrStream,
    ContentType,
    DeploymentEnvironment,
    DerivationType,
    FetchContentStrategy,
    FetchFileStrategy,
    OpenFileStrategy,
    StorageType,
    StrOrPath,
    Token,
)
from entitysdk.utils.asset import filter_assets
from entitysdk.utils.http import HTTPClient
from entitysdk.utils.store import LocalAssetStore
from entitysdk.utils.url import (
    build_api_url,
)


class Client:
    """Client for entitysdk."""

    def __init__(
        self,
        *,
        api_url: str | None = None,
        project_context: ProjectContext | None = None,
        http_client: HTTPClient | None = None,
        token_manager: TokenManager | Token,
        environment: DeploymentEnvironment | str | None = None,
        local_store: LocalAssetStore | None = None,
    ) -> None:
        """Initialize client.

        Args:
            api_url: The API URL to entitycore service.
            project_context: Project context.
            http_client: Optional HTTP client to use.
            token_manager: Token manager or token to be used for authentication.
            environment: Deployment environent.
            local_store: LocalAssetStore object for using a local store. It needs to be specified
                to be able to access local assets, or they will be always downloaded.
        """
        try:
            environment = DeploymentEnvironment(environment) if environment else None
        except ValueError:
            raise EntitySDKError(
                f"'{environment}' is not a valid DeploymentEnvironment. "
                f"Choose one of: {[str(env) for env in DeploymentEnvironment]}"
            ) from None

        self.api_url = self._handle_api_url(
            api_url=api_url,
            environment=environment,
        )
        self.project_context = project_context
        self._http_client = http_client or HTTPClient()
        self._token_manager = (
            TokenFromValue(token_manager) if isinstance(token_manager, Token) else token_manager
        )
        self._local_store = local_store

    @classmethod
    def from_vlab_url(
        cls,
        vlab_url: str,
        *,
        api_url: str | None = None,
        http_client: HTTPClient | None = None,
        token_manager: TokenManager | Token,
        local_store: LocalAssetStore | None = None,
    ) -> Self:
        """Initialize client from a platform url containing the virtual lab and project."""
        project_context, environment = parse_vlab_url(vlab_url)
        return cls(
            api_url=api_url,
            project_context=project_context,
            http_client=http_client,
            token_manager=token_manager,
            environment=environment,
            local_store=local_store,
        )

    @staticmethod
    def _handle_api_url(api_url: str | None, environment: DeploymentEnvironment | None) -> str:
        """Return or create an API URL."""
        match (api_url, environment):
            case (str(), None):
                return api_url
            case (None, DeploymentEnvironment()):
                return build_api_url(environment=environment)
            case (None, None):
                raise EntitySDKError("Neither api_url nor environment have been defined.")
            case (str(), DeploymentEnvironment()):
                raise EntitySDKError("Either the api_url or environment must be defined, not both.")
            case _:
                raise EntitySDKError("Either api_url or environment is of the wrong type.")

    def _optional_user_context(
        self,
        override_context: ProjectContext | None,
        admin: bool,
    ) -> ProjectContext | None:
        """Return an optional project context."""
        return None if admin else (override_context or self.project_context)

    def _required_user_context(self, override_context: ProjectContext | None) -> ProjectContext:
        """Return a required project context."""
        context = override_context or self.project_context
        if context is None:
            raise EntitySDKError("A project context is mandatory for this operation.")
        return context

    def get_api_version(self) -> APIVersion:
        """Return the entitycore version."""
        return core.get_api_version(
            api_url=self.api_url,
            token_manager=self._token_manager,
            http_client=self._http_client,
        )

    @validate_call
    def get_entity(
        self,
        entity_id: ID,
        *,
        entity_type: type[TIdentifiable],
        project_context: ProjectContext | None = None,
        options: dict | None = None,
        admin: bool = False,
    ) -> TIdentifiable:
        """Get entity from resource id.

        Args:
            entity_id: Resource id of the entity.
            entity_type: Type of the entity.
            project_context: Optional project context.
            options: Optional dict with options to be passed.
            admin: Whether to use the admin endpoint or not.

        Returns:
            entity_type instantiated by deserializing the response, with an assigned id.
        """
        return core.get_entity(
            api_url=self.api_url,
            entity_id=entity_id,
            options=options,
            entity_type=entity_type,
            project_context=self._optional_user_context(project_context, admin),
            http_client=self._http_client,
            token_manager=self._token_manager,
            admin=admin,
        )

    @validate_call
    def search_entity(
        self,
        *,
        entity_type: type[TIdentifiable],
        query: dict | None = None,
        limit: int | None = None,
        project_context: ProjectContext | None = None,
        admin: bool = False,
    ) -> IteratorResult[TIdentifiable]:
        """Search for entities.

        Args:
            entity_type: Type of the entity.
            query: Query parameters.
            limit: Optional limit of the number of entities to yield. Default is None.
            project_context: Optional project context.
            admin: Use admin endpoints if True

        Returns:
            An iterator over matching entities, each with an assigned id.
        """
        return core.search_entities(
            api_url=self.api_url,
            entity_type=entity_type,
            query=query,
            limit=limit,
            project_context=self._optional_user_context(project_context, admin),
            http_client=self._http_client,
            token_manager=self._token_manager,
            admin=admin,
        )

    @validate_call
    def get_entity_derivations(
        self,
        *,
        entity_id: ID,
        entity_type: type[Entity],
        derivation_type: DerivationType,
        project_context: ProjectContext | None = None,
        admin: bool = False,
    ) -> IteratorResult[Entity]:
        """Get all derivations for an entity.

        Args:
            entity_id: Resource id of the entity.
            entity_type: Type of the entity.
            derivation_type: Derivation type to filter by.
            project_context: Optional project context.
            admin: Whether to use the admin endpoints.

        Returns:
            An iterator over derivation entities, each with an assigned id.
        """
        return core.get_entity_derivations(
            api_url=self.api_url,
            entity_id=entity_id,
            entity_type=entity_type,
            derivation_type=derivation_type,
            project_context=self._optional_user_context(
                override_context=project_context, admin=admin
            ),
            token_manager=self._token_manager,
            http_client=self._http_client,
            admin=admin,
        )

    @validate_call
    def register_entity(
        self,
        entity: Annotated[TIdentifiable, AfterValidator(ensure_id_is_none)],
        *,
        project_context: ProjectContext | None = None,
        admin: bool = False,
    ) -> TIdentifiable:
        """Register entity.

        Args:
            entity: Identifiable to register. Its ``id`` must be ``None``.
            project_context: Optional project context, required when ``admin`` is false.
            admin: Whether to use the admin endpoint or not. It requires the service admin role,
                and the project context is ignored. The entities and activities are created in
                the project given by their ``authorized_project_id``, which must be set.

        Returns:
            Registered entity with an assigned id.
        """
        context = None if admin else self._required_user_context(project_context)
        return core.register_entity(
            api_url=self.api_url,
            entity=entity,
            project_context=context,
            http_client=self._http_client,
            token_manager=self._token_manager,
            admin=admin,
        )

    @validate_call
    def get_entity_assets(
        self,
        entity_id: ID,
        *,
        entity_type: type[Entity],
        project_context: ProjectContext | None = None,
        admin: bool = False,
    ) -> IteratorResult[Asset]:
        """Get all assets of an entity.

        Args:
            entity_id: Resource id of the entity.
            entity_type: Type of the entity.
            project_context: Optional project context.
            admin: Whether to use the admin endpoint or not.

        Returns:
            An iterator over assets, each with an assigned id.
        """
        return core.get_entity_assets(
            api_url=self.api_url,
            entity_id=entity_id,
            entity_type=entity_type,
            project_context=self._optional_user_context(project_context, admin),
            http_client=self._http_client,
            token_manager=self._token_manager,
            admin=admin,
        )

    @validate_call
    def update_entity(
        self,
        entity_id: ID,
        entity_type: type[TIdentifiable],
        attrs_or_entity: dict | Identifiable,
        *,
        project_context: ProjectContext | None = None,
        admin: bool = False,
    ) -> TIdentifiable:
        """Update an entity.

        Args:
            entity_id: Id of the entity to update.
            entity_type: Type of the entity.
            attrs_or_entity: Attributes or entity to update.
            project_context: Optional project context.
            admin: whether to use the admin endpoint or not.
        """
        return core.update_entity(
            api_url=self.api_url,
            entity_id=entity_id,
            project_context=self._optional_user_context(project_context, admin),
            entity_type=entity_type,
            attrs_or_entity=attrs_or_entity,
            http_client=self._http_client,
            token_manager=self._token_manager,
            admin=admin,
        )

    @validate_call
    def delete_entity(
        self,
        entity_id: ID,
        entity_type: type[Identifiable],
        *,
        admin: bool = False,
    ) -> None:
        """Delete an entity.

        Args:
            entity_id: Resource id of the entity to delete.
            entity_type: Type of the entity.
            admin: Whether to use the admin endpoint or not.
        """
        core.delete_entity(
            api_url=self.api_url,
            entity_id=entity_id,
            entity_type=entity_type,
            http_client=self._http_client,
            token_manager=self._token_manager,
            admin=admin,
        )

    @validate_call
    def upload_file(
        self,
        *,
        entity_id: ID,
        entity_type: type[Entity],
        file_path: os.PathLike,
        file_content_type: ContentType,
        file_name: str | None = None,
        file_metadata: dict | None = None,
        asset_label: AssetLabel,
        project_context: ProjectContext | None = None,
        transfer_config: MultipartUploadTransferConfig | None = None,
        admin: bool = False,
    ) -> Asset:
        """Upload a file to an entity.

        Args:
            entity_id: Resource id of the entity.
            entity_type: Type of the entity.
            file_path: Path to the local file to upload.
            file_content_type: MIME content type for the uploaded file.
            file_name: Optional override for the uploaded filename.
            file_metadata: Optional extra metadata to attach to the asset.
            asset_label: Label for the asset.
            project_context: Optional project context.
            transfer_config: Optional multipart upload configuration. If not specified,
                uses the defaults specified in ``MultipartUploadTransferConfig``.
            admin: Whether to use admin endpoints.

        Returns:
            The created Asset.
        """
        context = self._optional_user_context(project_context, admin)

        asset_path = Path(file_path)

        asset_metadata = LocalAssetMetadata(
            file_name=file_name or asset_path.name,
            content_type=file_content_type,
            metadata=file_metadata,
            label=asset_label,
        )
        return core.upload_asset_file(
            api_url=self.api_url,
            entity_id=entity_id,
            entity_type=entity_type,
            asset_path=asset_path,
            asset_metadata=asset_metadata,
            http_client=self._http_client,
            project_context=context,
            token_manager=self._token_manager,
            transfer_config=transfer_config,
            admin=admin,
        )

    def upload_content(
        self,
        *,
        entity_id: ID,
        entity_type: type[Entity],
        file_content: BytesOrStream,
        file_name: str,
        file_content_type: ContentType,
        file_metadata: dict | None = None,
        asset_label: AssetLabel,
        project_context: ProjectContext | None = None,
        admin: bool = False,
    ) -> Asset:
        """Upload file-like content to an entity.

        Args:
            entity_id: Resource id of the entity.
            entity_type: Type of the entity.
            file_content: File-like object containing binary content.
            file_name: Filename to report to the backend.
            file_content_type: MIME content type for the uploaded content.
            file_metadata: Optional extra metadata to attach to the asset.
            asset_label: Label for the asset.
            project_context: Optional project context.
            admin: Whether to use the admin endpoints.

        Returns:
            The created Asset.
        """
        asset_metadata = LocalAssetMetadata(
            file_name=file_name,
            content_type=file_content_type,
            metadata=file_metadata or {},
            label=asset_label,
        )
        context = self._optional_user_context(override_context=project_context, admin=admin)
        return core.upload_asset_content(
            api_url=self.api_url,
            entity_id=entity_id,
            entity_type=entity_type,
            project_context=context,
            asset_content=file_content,
            asset_metadata=asset_metadata,
            http_client=self._http_client,
            token_manager=self._token_manager,
            admin=admin,
        )

    @validate_call
    def replace_file(
        self,
        *,
        entity_id: ID,
        entity_type: type[Entity],
        asset_id: ID,
        file_path: os.PathLike,
        file_content_type: ContentType,
        expected_sha256: str,
    ) -> Asset:
        """Replace the content of a file asset.

        The asset id, path, and label stay the same. ``expected_sha256`` is the digest of the
        content last read. The backend writes the new bytes only when that digest is still
        current. The content type must be the asset's content type. An empty file clears the
        content.

        The call uses the admin route. The caller must be a service admin, and the asset's
        label must allow replacing that content type. A file larger than
        ``settings.asset_post_max_size`` bytes is refused before it is sent.

        Args:
            entity_id: Resource id of the entity.
            entity_type: Type of the entity.
            asset_id: Id of the file asset to replace.
            file_path: Path to the local file to upload.
            file_content_type: MIME content type of the asset.
            expected_sha256: SHA-256 hex digest of the content last read.

        Returns:
            The asset with its new size and sha256 digest.

        Raises:
            AssetVersionMismatchError: If the content changed since ``expected_sha256`` was
                read. Its ``current_sha256`` is the digest now stored. It is a subclass of
                ``EntitySDKError``, so catch it first.
            EntitySDKError: If the input is invalid or the request fails.
            FileNotFoundError: If ``file_path`` doesn't exist. Nothing was sent.
            IsADirectoryError: If ``file_path`` is a directory. Nothing was sent.
        """
        return core.replace_asset_file(
            api_url=self.api_url,
            entity_id=entity_id,
            entity_type=entity_type,
            asset_id=asset_id,
            asset_path=Path(file_path),
            content_type=file_content_type,
            expected_sha256=expected_sha256,
            http_client=self._http_client,
            token_manager=self._token_manager,
        )

    def replace_content(
        self,
        *,
        entity_id: ID,
        entity_type: type[Entity],
        asset_id: ID,
        file_content: BytesOrStream,
        file_name: str,
        file_content_type: ContentType,
        expected_sha256: str,
    ) -> Asset:
        """Replace the content of a file asset from bytes or a stream.

        The asset id, path, and label stay the same. ``expected_sha256`` is the digest of the
        content last read. The backend writes the new bytes only when that digest is still
        current. The content type must be the asset's content type. An empty body clears the
        content.

        The call uses the admin route. The caller must be a service admin, and the asset's
        label must allow replacing that content type. Bytes or a seekable stream larger than
        ``settings.asset_post_max_size`` bytes are refused before they are sent. The size of a
        non-seekable stream can't be checked locally: it is sent in full, and entitycore refuses
        it with HTTP 422 when it is too large.

        Args:
            entity_id: Resource id of the entity.
            entity_type: Type of the entity.
            asset_id: Id of the file asset to replace.
            file_content: File-like object or bytes containing the new content.
            file_name: File name reported to the backend. The stored path does not change.
            file_content_type: MIME content type of the asset.
            expected_sha256: SHA-256 hex digest of the content last read.

        Returns:
            The asset with its new size and sha256 digest.

        Raises:
            AssetVersionMismatchError: If the content changed since ``expected_sha256`` was
                read. Its ``current_sha256`` is the digest now stored. It is a subclass of
                ``EntitySDKError``, so catch it first.
            EntitySDKError: If the input is invalid or the request fails.
        """
        return core.replace_asset_content(
            api_url=self.api_url,
            entity_id=entity_id,
            entity_type=entity_type,
            asset_id=asset_id,
            asset_content=file_content,
            file_name=file_name,
            content_type=file_content_type,
            expected_sha256=expected_sha256,
            http_client=self._http_client,
            token_manager=self._token_manager,
        )

    @validate_call
    def upload_directory(
        self,
        *,
        entity_id: ID,
        entity_type: type[Entity],
        name: str,
        paths: dict[os.PathLike, os.PathLike],
        metadata: dict | None = None,
        label: AssetLabel,
        project_context: ProjectContext | None = None,
        transfer_config: MultipartDirectoryUploadTransferConfig | None = None,
        admin: bool = False,
    ) -> Asset:
        """Attach a local directory to an entity.

        Args:
            entity_id: Resource id of the entity.
            entity_type: Type of the entity.
            name: Directory name to attach.
            paths: Mapping of relative paths to local paths.
            metadata: Optional extra metadata to attach to the directory asset.
            label: Label for the asset.
            project_context: Optional project context.
            transfer_config: Optional multipart upload configuration. If not specified,
                uses the defaults from ``MultipartDirectoryUploadTransferConfig``.
            admin: Whether to use the admin endpoints.

        Returns:
            The created directory Asset.
        """
        context = self._optional_user_context(override_context=project_context, admin=admin)

        paths_dict = {Path(k): Path(v) for k, v in paths.items()}

        return core.upload_asset_directory(
            api_url=self.api_url,
            entity_id=entity_id,
            entity_type=entity_type,
            name=name,
            paths=paths_dict,
            metadata=metadata,
            label=label,
            project_context=context,
            http_client=self._http_client,
            token_manager=self._token_manager,
            transfer_config=transfer_config,
            admin=admin,
        )

    @validate_call
    def add_directory_files(
        self,
        *,
        entity_id: ID,
        entity_type: type[Entity],
        asset_id: ID,
        paths: dict[str | os.PathLike, os.PathLike],
        project_context: ProjectContext | None = None,
        transfer_config: DirectoryAddFilesTransferConfig | None = None,
    ) -> Asset:
        """Add files to an existing directory asset.

        ``paths`` maps each path inside the directory to a local file. Paths are normalized, so
        ``"figs/"`` and ``"figs"`` name the same file and can't both be given. A path that
        already exists in the directory is refused. The directory label must allow new files,
        and the entity must be private.

        Unlike ``upload_directory``, this doesn't use multipart uploads: entitycore has no
        multipart endpoint for adding files, so each file is one PUT to storage. That's why
        each file must be at most ``entitysdk.config.S3_SINGLE_PUT_MAX_SIZE`` bytes (5 GiB),
        and why a failed transfer restarts from the beginning of the file.

        Files are sent in batches of at most ``transfer_config.max_concurrency`` files, and at
        most ``settings.directory_add_files_max``.

        When something fails, ``DirectoryAddFilesError`` lists the ``stored``, ``failed`` and
        ``not_attempted`` paths. Files of earlier batches stay stored. To finish, call this again
        with the failed and not attempted paths only.

        Args:
            entity_id: Resource id of the entity.
            entity_type: Type of the entity.
            asset_id: Id of the directory asset.
            paths: Mapping of paths relative to the directory to local file paths.
            project_context: Optional project context.
            transfer_config: Optional upload configuration. If not specified, uses the defaults
                from ``DirectoryAddFilesTransferConfig``.

        Returns:
            The directory asset.

        Raises:
            DirectoryAddFilesError: If a request or an upload fails. It is a subclass of
                ``EntitySDKError``, so catch it first.
            EntitySDKError: If the input is invalid. Nothing was sent.
            FileNotFoundError: If a local file doesn't exist. Nothing was sent.
            IsADirectoryError: If a local path is not a file. Nothing was sent.
        """
        context = self._optional_user_context(override_context=project_context, admin=False)
        return core.add_directory_files(
            api_url=self.api_url,
            entity_id=entity_id,
            entity_type=entity_type,
            asset_id=asset_id,
            paths=dict(paths),
            project_context=context,
            http_client=self._http_client,
            token_manager=self._token_manager,
            transfer_config=transfer_config or DirectoryAddFilesTransferConfig(),
        )

    @validate_call
    def list_directory(
        self,
        *,
        entity_id: ID,
        entity_type: type[Entity],
        asset_id: ID,
        project_context: ProjectContext | None = None,
        admin: bool = False,
    ) -> DetailedFileList:
        """List files in a directory asset.

        Args:
            entity_id: Resource id of the entity.
            entity_type: Type of the entity.
            asset_id: Directory asset id.
            project_context: Optional project context.
            admin: Whether to use the admin endpoints.

        Returns:
            A `DetailedFileList` describing the directory contents.
        """
        context = self._optional_user_context(override_context=project_context, admin=admin)
        return core.list_directory(
            api_url=self.api_url,
            entity_id=entity_id,
            entity_type=entity_type,
            asset_id=asset_id,
            project_context=context,
            http_client=self._http_client,
            token_manager=self._token_manager,
            admin=admin,
        )

    @validate_call
    def fetch_directory(
        self,
        *,
        entity_id: ID,
        entity_type: type[Entity],
        asset_id: RegisteredAssetOrId,  # pyright: ignore[reportRedeclaration]
        output_path: Path,
        project_context: ProjectContext | None = None,
        ignore_directory_name: bool = False,
        max_concurrent: int = 1,
        strategy: FetchFileStrategy = FetchFileStrategy.link_or_download,
        admin: bool = False,
    ) -> list[Path]:
        """Fetch a directory asset to a local output directory.

        Args:
            entity_id: Resource id of the entity owning the directory.
            entity_type: Entity type.
            asset_id: Directory asset id, or an `Asset` object.
            output_path: Local output base path to write files to.
            project_context: Optional project context.
            ignore_directory_name: If `True`, do not create an extra nested
                folder for the directory name.
            max_concurrent: Maximum number of concurrent downloads.
            strategy: Strategy controlling how files are materialized.
            admin: Whether to use the admin endpoints.

        Returns:
            List of output file paths that were created.

        Raises:
            EntitySDKError: If `output_path` exists and is a file.
        """
        if output_path.is_file():
            raise EntitySDKError(f"{output_path} exists and is a file")

        output_path.mkdir(parents=True, exist_ok=True)

        context = self._optional_user_context(override_context=project_context, admin=admin)

        if isinstance(asset_id, Asset):
            asset = asset_id
            asset_id: ID = asset.id  # pyright: ignore[reportRedeclaration, reportAssignmentType]
        else:
            asset = None

        if not ignore_directory_name:
            if asset is None:
                asset = core.get_entity_asset(
                    api_url=self.api_url,
                    entity_id=entity_id,
                    asset_id=asset_id,
                    entity_type=entity_type,
                    project_context=context,
                    http_client=self._http_client,
                    token_manager=self._token_manager,
                    admin=admin,
                )

            output_path /= asset.path

        contents = self.list_directory(
            entity_id=entity_id,
            entity_type=entity_type,
            asset_id=asset_id,
            project_context=project_context,
            admin=admin,
        )

        if max_concurrent == 1:
            paths = [
                self.fetch_file(
                    entity_id=entity_id,
                    entity_type=entity_type,
                    asset_id=asset or asset_id,
                    output_path=output_path / path,
                    asset_path=path,
                    project_context=context,
                    strategy=strategy,
                    admin=admin,
                )
                for path in contents.files
            ]
        else:
            with concurrent.futures.ThreadPoolExecutor(max_workers=max_concurrent) as executor:
                futures = [
                    executor.submit(
                        self.fetch_file,
                        entity_id=entity_id,
                        entity_type=entity_type,
                        asset_id=asset or asset_id,
                        output_path=output_path / path,
                        asset_path=path,
                        project_context=context,
                        strategy=strategy,
                        admin=admin,
                    )
                    for path in contents.files
                ]
                result = concurrent.futures.wait(futures)
                paths = [res.result() for res in result.done]

        return paths

    @validate_call
    def download_directory(
        self,
        *,
        entity_id: ID,
        entity_type: type[Entity],
        asset_id: RegisteredAssetOrId,
        output_path: os.PathLike,
        project_context: ProjectContext | None = None,
        ignore_directory_name: bool = False,
        max_concurrent: int = 1,
        admin: bool = False,
    ) -> list[Path]:
        """Download a directory asset to local disk.

        Args:
            entity_id: Resource id of the entity owning the directory.
            entity_type: Entity type.
            asset_id: Directory asset id, or an `Asset` object.
            output_path: Local output base path to write files to.
            project_context: Optional project context.
            ignore_directory_name: If `True`, do not create an extra nested
                folder for the directory name.
            max_concurrent: Maximum number of concurrent downloads.
            admin: Whether to use the admin endpoints.

        Returns:
            List of output file paths that were created.
        """
        return self.fetch_directory(
            entity_id=entity_id,
            entity_type=entity_type,
            asset_id=asset_id,
            output_path=Path(output_path),
            project_context=project_context,
            ignore_directory_name=ignore_directory_name,
            max_concurrent=max_concurrent,
            strategy=FetchFileStrategy.download_only,
            admin=admin,
        )

    @validate_call
    def fetch_content(
        self,
        *,
        entity_id: ID,
        entity_type: type[Entity],
        asset_or_id: RegisteredAssetOrId,
        asset_path: Path | None = None,
        project_context: ProjectContext | None = None,
        strategy: FetchContentStrategy = FetchContentStrategy.local_or_download,
        admin: bool = False,
    ) -> bytes:
        """Retrieve the binary content of an asset associated with an entity.

        Args:
            entity_id: Identifier of the entity that owns the asset.
            entity_type: The entity class/type implementing ``Identifiable``.
            asset_or_id: Identifier of the asset to retrieve.
            asset_path: For asset directories, the path within the directory for the file.
            project_context: Optional project context
            strategy: Strategy controlling how the asset file content is materialized
                (for example copying from a local store or downloading from the
                remote service).
            admin: Whether to use the admin endpoints.

        Returns:
            The asset content as raw bytes.
        """
        return core.fetch_asset_content(
            api_url=self.api_url,
            entity_id=entity_id,
            entity_type=entity_type,
            asset_or_id=asset_or_id,
            asset_path=asset_path,
            project_context=self._optional_user_context(project_context, admin),
            http_client=self._http_client,
            token_manager=self._token_manager,
            local_store=self._local_store,
            strategy=strategy,
            admin=admin,
        )

    @validate_call
    def download_content(
        self,
        *,
        entity_id: ID,
        entity_type: type[Entity],
        asset_id: ID,
        asset_path: StrOrPath | None = None,
        project_context: ProjectContext | None = None,
        admin: bool = False,
    ) -> bytes:
        """Download asset content.

        Args:
            entity_id: Id of the entity.
            entity_type: Type of the entity.
            asset_id: Id of the asset.
            asset_path: for asset directories, the path within the directory to the file.
            project_context: Optional project context.
            admin: Whether to use admin endpoints.

        Returns:
            Asset content in bytes.
        """
        return self.fetch_content(
            entity_id=entity_id,
            entity_type=entity_type,
            asset_or_id=asset_id,
            asset_path=Path(asset_path) if asset_path else None,
            project_context=project_context,
            strategy=FetchContentStrategy.download_only,
            admin=admin,
        )

    @validate_call
    def fetch_file(
        self,
        *,
        entity_id: ID,
        entity_type: type[Entity],
        asset_id: RegisteredAssetOrId,
        output_path: Path,
        asset_path: Path | None = None,
        project_context: ProjectContext | None = None,
        strategy: FetchFileStrategy = FetchFileStrategy.link_or_download,
        admin: bool = False,
    ) -> Path:
        """Fetch a file asset to a local output path.

        Args:
            entity_id: Resource id of the entity owning the asset.
            entity_type: Entity type.
            asset_id: File asset id, or an `Asset` object.
            output_path: Local output path (file or directory) to write to.
            asset_path: For directory assets, path within the directory to the file.
            project_context: Optional project context.
            strategy: Strategy controlling how the asset file is materialized.
            admin: Whether to use admin endpoints.

        Returns:
            The path of the created local file.
        """
        return core.fetch_asset_file(
            api_url=self.api_url,
            entity_id=entity_id,
            entity_type=entity_type,
            asset_or_id=asset_id,
            project_context=self._optional_user_context(project_context, admin),
            asset_path=asset_path,
            output_path=output_path,
            http_client=self._http_client,
            token_manager=self._token_manager,
            local_store=self._local_store,
            strategy=strategy,
            admin=admin,
        )

    @validate_call
    def download_file(
        self,
        *,
        entity_id: ID,
        entity_type: type[Entity],
        asset_id: RegisteredAssetOrId,
        output_path: os.PathLike,
        asset_path: os.PathLike | None = None,
        project_context: ProjectContext | None = None,
        admin: bool = False,
    ) -> Path:
        """Download asset file to a file path.

        Args:
            entity_id: Id of the entity.
            entity_type: Type of the entity.
            asset_id: Id of the asset.
            output_path: Either be a file path to write the file to or an output directory.
            asset_path: for asset directories, the path within the directory to the file.
            project_context: Optional project context.
            admin: Whether to use admin endpoints.

        Returns:
            Output file path.
        """
        return self.fetch_file(
            entity_id=entity_id,
            entity_type=entity_type,
            asset_id=asset_id,
            output_path=Path(output_path),
            project_context=project_context,
            asset_path=Path(asset_path) if asset_path else None,
            strategy=FetchFileStrategy.download_only,
            admin=admin,
        )

    @validate_call
    def get_download_url(
        self,
        *,
        entity_id: ID,
        entity_type: type[Entity],
        asset_id: ID,
        asset_path: StrOrPath | None = None,
        project_context: ProjectContext | None = None,
        admin: bool = False,
    ) -> str:
        """Return the presigned storage URL for an asset file.

        Does not download the file. The URL is signed and short-lived: use it at once,
        never store or log it.

        Args:
            entity_id: Id of the entity.
            entity_type: Type of the entity.
            asset_id: Id of the asset.
            asset_path: For directory assets, path within the directory to the file.
            project_context: Optional project context.
            admin: Whether to use admin endpoints.

        Returns:
            The redirect ``Location`` pointing at storage.
        """
        return core.get_asset_download_url(
            api_url=self.api_url,
            entity_id=entity_id,
            entity_type=entity_type,
            asset_id=asset_id,
            asset_path=Path(asset_path) if asset_path else None,
            project_context=self._optional_user_context(project_context, admin),
            http_client=self._http_client,
            token_manager=self._token_manager,
            admin=admin,
        )

    @validate_call
    def open_remote_file(
        self,
        *,
        entity_id: ID,
        entity_type: type[Entity],
        asset_id: ID,
        asset_path: StrOrPath | None = None,
        size: int | None = None,
        block_size: int = DEFAULT_BLOCK_SIZE,
        project_context: ProjectContext | None = None,
        admin: bool = False,
    ) -> HttpFile:
        """Open an asset file as a seekable remote file that fetches bytes on demand.

        For directory assets, ``asset_path`` is the relative path from ``list_directory``.
        See ``open_file`` to use the local store when available.

        Args:
            entity_id: Id of the entity.
            entity_type: Type of the entity.
            asset_id: Id of the asset.
            asset_path: For directory assets, path within the directory to the file.
            size: Size of the file in bytes, if known beforehand (e.g. from
                ``list_directory``). If omitted, it is resolved with extra HEAD requests.
                A size too small silently makes the file look shorter; one too large
                fails reads near the end with "wrong file size?".
            block_size: Bytes per cached block; see ``HttpFile``.
            project_context: Optional project context.
            admin: Whether to use admin endpoints.

        Returns:
            An ``HttpFile``. Nothing is fetched before the first read; close it after use.
            An expired download URL is refreshed once on 403.
        """
        if size is None:
            size = core.get_asset_size(
                api_url=self.api_url,
                entity_id=entity_id,
                entity_type=entity_type,
                asset_id=asset_id,
                asset_path=Path(asset_path) if asset_path else None,
                project_context=self._optional_user_context(project_context, admin),
                http_client=self._http_client,
                token_manager=self._token_manager,
                admin=admin,
            )
        get_url = partial(
            self.get_download_url,
            entity_id=entity_id,
            entity_type=entity_type,
            asset_id=asset_id,
            asset_path=asset_path,
            project_context=project_context,
            admin=admin,
        )
        return HttpFile(get_url(), self._http_client, size, block_size=block_size, get_url=get_url)

    @validate_call
    def open_file(
        self,
        *,
        entity_id: ID,
        entity_type: type[Entity],
        asset_id: ID,
        asset_path: StrOrPath | None = None,
        strategy: OpenFileStrategy = OpenFileStrategy.local_or_remote,
        size: int | None = None,
        block_size: int = DEFAULT_BLOCK_SIZE,
        project_context: ProjectContext | None = None,
        admin: bool = False,
    ) -> BufferedReader:
        """Open an asset file as a seekable binary file, locally or remotely.

        Args:
            entity_id: Id of the entity.
            entity_type: Type of the entity.
            asset_id: Id of the asset.
            asset_path: For directory assets, path within the directory to the file.
            strategy: How to open the file:

                - ``local_only``: open from the local store, or raise.
                - ``local_or_remote``: open from the local store if present, else
                  fetch bytes on demand with range requests.
                - ``remote_only``: always fetch bytes on demand, as ``open_remote_file``.
            size: Size in bytes, used only for remote reads. See ``open_remote_file``.
            block_size: Bytes per cached block for remote reads.
            project_context: Optional project context.
            admin: Whether to use admin endpoints.

        Returns:
            A ``BufferedReader`` over the local file or over an ``HttpFile``, so both
            behave alike. Close it after use.
        """
        if strategy != OpenFileStrategy.remote_only:
            local_file = core.open_asset_file(
                api_url=self.api_url,
                entity_id=entity_id,
                entity_type=entity_type,
                asset_id=asset_id,
                asset_path=Path(asset_path) if asset_path else None,
                project_context=self._optional_user_context(project_context, admin),
                token_manager=self._token_manager,
                http_client=self._http_client,
                local_store=self._local_store,
                admin=admin,
            )
            if local_file is not None:
                return local_file
            if strategy == OpenFileStrategy.local_only:
                raise EntitySDKError("open strategy failed: No asset path found in store.")

        # Default buffer size: a block-sized buffer would make every refill skip the cache.
        return BufferedReader(
            self.open_remote_file(
                entity_id=entity_id,
                entity_type=entity_type,
                asset_id=asset_id,
                asset_path=asset_path,
                size=size,
                block_size=block_size,
                project_context=project_context,
                admin=admin,
            )
        )

    @staticmethod
    @validate_call
    def select_assets(entity: RegisteredEntity, selection: dict) -> IteratorResult[Asset]:
        """Select assets from an entity based on a selection dict.

        Args:
            entity: Entity whose assets should be filtered. Must have an assigned id.
            selection: Selection/filter criteria.

        Returns:
            An iterator over matching assets, each with an assigned id.
        """
        return IteratorResult(filter_assets(entity.assets, selection))

    @validate_call
    def fetch_assets(
        self,
        entity_or_id: RegisteredEntity | tuple[ID, type[Entity]],
        *,
        selection: dict[str, Any] | None = None,
        output_path: Path,
        project_context: ProjectContext | None = None,
        strategy: FetchFileStrategy = FetchFileStrategy.link_or_download,
        admin: bool = False,
    ) -> IteratorResult[DownloadedAssetFile]:
        """Fetch assets belonging to an entity.

        Args:
            entity_or_id: Either an `Entity` object or a tuple of
                (`entity_id`, `entity_type`).
            selection: Optional selection/filter dict.
            output_path: Local output directory base path.
            project_context: Optional project context.
            strategy: Strategy controlling how each file is materialized.
            admin: Whether to use admin endpoints.

        Returns:
            An iterator yielding `DownloadedAssetFile` objects.
        """

        def _fetch_entity_asset(
            asset: Asset,
        ) -> DownloadedAssetFile:
            if asset.is_directory:
                raise NotImplementedError("Downloading asset directories is not supported yet.")
            else:
                path = self.fetch_file(
                    entity_id=entity.id,
                    entity_type=type(entity),
                    asset_id=asset.id,
                    output_path=output_path,
                    project_context=context,
                    strategy=strategy,
                    admin=admin,
                )

            return DownloadedAssetFile(
                asset=asset,
                path=path,
            )

        context = self._optional_user_context(project_context, admin)
        if isinstance(entity_or_id, tuple):
            entity_id, entity_type = entity_or_id
            entity = self.get_entity(
                entity_id=entity_id,
                entity_type=entity_type,
                project_context=context,
                admin=admin,
            )
        else:
            entity = entity_or_id

        if not issubclass(type(entity), Entity):
            raise EntitySDKError(f"Type {type(entity)} has no assets.")

        if not entity.assets:
            raise EntitySDKError(f"Entity {entity.id} has no assets.")

        assets = filter_assets(entity.assets, selection) if selection else entity.assets

        if not all(asset.status == AssetStatus.created for asset in assets):
            raise EntitySDKError(
                f"Entity {entity.id} has assets that are uploading and cannot be downloaded."
            )
        return IteratorResult(map(_fetch_entity_asset, assets))

    @validate_call
    def download_assets(
        self,
        entity_or_id: RegisteredEntity | tuple[ID, type[Entity]],
        *,
        selection: dict[str, Any] | None = None,
        output_path: Path,
        project_context: ProjectContext | None = None,
        admin: bool = False,
    ) -> IteratorResult[DownloadedAssetFile]:
        """Download assets belonging to an entity.

        Args:
            entity_or_id: Either an `Entity` object or a tuple of (`entity_id`, `entity_type`).
            selection: Optional selection/filter dict.
            output_path: Local output directory base path.
            project_context: Optional project context.
            admin: Whether to use admin endpoints.

        Returns:
            An iterator yielding `DownloadedAssetFile` objects.
        """
        return self.fetch_assets(
            entity_or_id=entity_or_id,
            selection=selection,
            output_path=output_path,
            project_context=project_context,
            strategy=FetchFileStrategy.download_only,
            admin=admin,
        )

    @validate_call
    def delete_asset(
        self,
        *,
        entity_id: ID,
        entity_type: type[Entity],
        asset_id: ID,
        project_context: ProjectContext | None = None,
        admin: bool = False,
    ) -> Asset:
        """Delete an entity's asset.

        Args:
            entity_id: Resource id of the entity owning the asset.
            entity_type: Entity type.
            asset_id: Asset id to delete.
            project_context: Optional project context.
            admin: Whether to use the admin endpoint or not.

        Returns:
            The deleted Asset (as returned by the backend).
        """
        return core.delete_asset(
            api_url=self.api_url,
            entity_id=entity_id,
            entity_type=entity_type,
            asset_id=asset_id,
            project_context=self._optional_user_context(project_context, admin),
            http_client=self._http_client,
            token_manager=self._token_manager,
            admin=admin,
        )

    @validate_call
    def update_asset_file(
        self,
        *,
        entity_id: ID,
        entity_type: type[Entity],
        asset_id: ID,
        file_path: os.PathLike,
        file_content_type: ContentType,
        file_name: str | None = None,
        file_metadata: dict | None = None,
        project_context: ProjectContext | None = None,
        admin: bool = False,
    ) -> Asset:
        """Update an entity's asset file.

        Note: This operation is not atomic. Deletion can succeed and upload can fail.

        Args:
            entity_id: Resource id of the entity owning the asset.
            entity_type: Entity type.
            asset_id: Asset id to update.
            file_path: Path to the local file to upload.
            file_content_type: MIME content type for the uploaded file.
            file_name: Optional override for the uploaded filename.
            file_metadata: Optional extra metadata to attach to the asset.
            project_context: Optional project context.
            admin: Whether to use admin endpoints.

        Returns:
            The updated Asset (as created by re-uploading).
        """
        deleted_asset = self.delete_asset(
            entity_id=entity_id,
            entity_type=entity_type,
            asset_id=asset_id,
            project_context=project_context,
            admin=admin,
        )
        return self.upload_file(
            entity_id=entity_id,
            entity_type=entity_type,
            file_path=file_path,
            file_content_type=file_content_type,
            file_name=file_name,
            file_metadata=file_metadata,
            project_context=project_context,
            asset_label=deleted_asset.label,
            admin=admin,
        )

    @validate_call
    def register_asset(
        self,
        *,
        entity_id: ID,
        entity_type: type[Entity],
        name: str,
        storage_path: str,
        storage_type: StorageType,
        is_directory: bool,
        content_type: ContentType,
        asset_label: AssetLabel,
        project_context: ProjectContext | None = None,
        admin: bool = False,
    ) -> Asset:
        """Register a file or directory already existing.

        Args:
            entity_id: Resource id of the entity owning the asset.
            entity_type: Entity type.
            name: Asset name/path relative to the entity.
            storage_path: Full storage path (backend-specific).
            storage_type: Backend storage type.
            is_directory: Whether the asset represents a directory.
            content_type: MIME content type.
            asset_label: Label for the asset.
            project_context: Optional project context.
            admin: Whether to use admin endpoints.

        Returns:
            The registered Asset.
        """
        asset_metadata = ExistingAssetMetadata(
            path=name,
            full_path=storage_path,
            storage_type=storage_type,
            is_directory=is_directory,
            content_type=content_type,
            label=asset_label,
        )
        context = self._optional_user_context(project_context, admin)
        return core.register_asset(
            api_url=self.api_url,
            entity_id=entity_id,
            entity_type=entity_type,
            project_context=context,
            asset_metadata=asset_metadata,
            http_client=self._http_client,
            token_manager=self._token_manager,
            admin=admin,
        )
