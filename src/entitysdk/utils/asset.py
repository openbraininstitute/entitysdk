"""Asset related utitilies."""

from pathlib import Path
from typing import Any

from entitysdk.config import settings
from entitysdk.exception import EntitySDKError
from entitysdk.models.asset import Asset
from entitysdk.schemas.asset import (
    DirectoryAddFile,
    DirectoryAddFilesResponse,
    PresignedUpload,
)
from entitysdk.utils.filesystem import (
    find_directory_path_conflicts,
    get_filesize,
    relative_posix,
)
from entitysdk.utils.io import calculate_sha256_digest


def filter_assets(assets: list[Asset], selection: dict[str, Any]) -> list[Asset]:
    """Filter assets according to selection dictionary."""
    if not assets:
        return []

    if not selection:
        return assets

    if not selection.keys() <= Asset.model_fields.keys():
        raise EntitySDKError(
            "Selection keys are not matching asset metadata keys.\n"
            f"Selection: {sorted(selection.keys())}\n"
            f"Available: {sorted(Asset.model_fields.keys())}"
        )

    def _selection_predicate(asset: Asset) -> bool:
        attributes = vars(asset)
        for key, value in selection.items():
            if attributes[key] != value:
                return False
        return True

    return [asset for asset in assets if _selection_predicate(asset)]


def resolve_asset_path(asset: Asset, directory_file: Path | None = None) -> Path:
    """Resolve asset path."""
    file_path = Path(asset.storage_type, asset.full_path)

    if asset.is_directory:
        if directory_file is None:
            raise EntitySDKError("Fetching a directory file requires an `asset_path`")
        return file_path / directory_file

    if directory_file is not None:
        raise EntitySDKError("Cannot pass `asset_path` to non-directories")

    return file_path


def ensure_asset_post_size(size: int) -> None:
    """Refuse a replace larger than the backend's small-file upload."""
    if size > settings.asset_post_max_size:
        raise EntitySDKError(
            f"File is {size} bytes. "
            f"A replaced file must be at most {settings.asset_post_max_size} bytes."
        )


def prepare_directory_add_files(
    paths: dict[Path, Path],
) -> list[tuple[DirectoryAddFile, Path]]:
    """Hash the local files and build the directory-add payload."""
    if not paths:
        raise EntitySDKError("At least one file is required.")
    prepared: list[tuple[DirectoryAddFile, Path]] = []
    for relative, local in paths.items():
        posix = relative_posix(relative)
        local_path = Path(local)
        size = get_filesize(local_path)
        if size > settings.s3_single_put_max_size:
            raise EntitySDKError(
                f"{posix} is {size} bytes. "
                f"A file added to a directory must be at most "
                f"{settings.s3_single_put_max_size} bytes."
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
    if message := find_directory_path_conflicts([item.path for item, _local in prepared]):
        raise EntitySDKError(message)
    return prepared


def pair_presigned_uploads(
    batch: list[tuple[DirectoryAddFile, Path]],
    added: DirectoryAddFilesResponse,
) -> list[PresignedUpload]:
    """Pair each requested file with the link and headers the backend signed."""
    uploads: list[PresignedUpload] = []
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
        uploads.append(
            PresignedUpload(
                relative_path=item.path,
                local_path=local_path,
                url=added.files[relative],
                headers=headers,
                size=item.size,
            )
        )
    return uploads
