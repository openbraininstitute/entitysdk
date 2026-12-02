"""Asset related schemas."""

from pathlib import Path
from typing import Annotated, NamedTuple

from pydantic import AfterValidator, Field, model_validator

from entitysdk.models.asset import Asset, AssetWithUploadMeta
from entitysdk.schemas.base import Schema
from entitysdk.types import AssetLabel, ContentType
from entitysdk.utils.filesystem import (
    find_directory_path_conflicts,
    validate_relative_path_str,
)
from entitysdk.utils.io import SHA256_HEX_PATTERN


class DownloadedAssetFile(Schema):
    """Downloaded asset file."""

    asset: Asset
    path: Path


class DownloadedAssetContent(Schema):
    """Downloaded asset content."""

    asset: Asset
    content: bytes


class MultipartUploadTransferConfig(Schema):
    """Configuration for multipart uploads (file)."""

    threshold: Annotated[
        int, Field(description="Minimum size (in bytes) for multipart upload.")
    ] = 20 * 1024**2
    max_concurrency: Annotated[
        int, Field(description="Maximum number of threads for uploading parts.")
    ] = 10
    preferred_part_count: Annotated[
        int, Field(description="Preferred number of parts for the upload.")
    ] = 100


class MultipartDirectoryUploadTransferConfig(Schema):
    """Configuration for multipart uploads (directory)."""

    max_concurrency: Annotated[
        int, Field(description="Maximum number of threads for uploading parts.")
    ] = 10


class PartUpload(Schema):
    """Multipart upload part."""

    file_path: Annotated[Path, Field(description="Path to the source file being uploaded")]
    part_number: Annotated[int, Field(description="Number of the part")]
    offset: Annotated[int, Field(description="Offset in bytes in the file to upload")]
    size: Annotated[int, Field(description="Size in bytes of the part being uploaded")]
    url: Annotated[str, Field(description="Presigned url for uploading")]


class MultipartDirectoryFileRequest(Schema):
    """Multipart upload request for files in a directory."""

    filename: Annotated[
        str,
        Field(description="File name to be uploaded, relative to the base directory."),
    ]
    filesize: Annotated[
        int,
        Field(description="File size to be uploaded in bytes.", ge=0),
    ]
    sha256_digest: str
    content_type: Annotated[
        ContentType | None,
        Field(
            description=(
                "Content type of file. "
                "If not provided it will be deduced from the file's extension."
            )
        ),
    ] = None
    preferred_part_count: Annotated[
        int,
        Field(description="Hint of desired part count."),
    ]


class MultipartDirectoryUploadRequest(Schema):
    """Request schema for initiating a multipart directory upload."""

    directory_name: Annotated[
        str,
        Field(
            description="Name of the directory to be uploaded. Nested directories are not allowed.",
        ),
    ]
    files: Annotated[
        list[MultipartDirectoryFileRequest],
        Field(
            description="List of files to be uploaded inside the directory.",
            min_length=1,
        ),
    ]
    meta: dict | None = None
    label: AssetLabel

    @model_validator(mode="after")
    def verify_children(self):
        """Verify the validity of the children."""
        unique_filenames = {file.filename for file in self.files}
        if len(unique_filenames) != len(self.files):
            msg = "Filenames must be unique within the directory."
            raise ValueError(msg)
        return self


class MultipartDirectoryUploadResponse(Schema):
    """Response schema after initiating a multipart directory upload."""

    asset: Asset
    files: list[AssetWithUploadMeta]


RelativePathStr = Annotated[str, AfterValidator(validate_relative_path_str)]


class DirectoryAddFile(Schema):
    """One file to add to an existing directory asset."""

    path: RelativePathStr
    size: Annotated[
        int,
        Field(
            description="Exact size in bytes. Storage refuses an upload of any other size.",
            ge=0,
        ),
    ]
    sha256_digest: Annotated[
        str,
        Field(
            description="SHA-256 of the content. Storage refuses an upload with other bytes.",
            pattern=SHA256_HEX_PATTERN,
        ),
    ]


class DirectoryAddFilesRequest(Schema):
    """Request body for adding files to an existing directory asset."""

    files: Annotated[
        list[DirectoryAddFile],
        Field(min_length=1),
    ]

    @model_validator(mode="after")
    def verify_paths(self):
        """Refuse a repeated path, or a path that is also a folder of another path."""
        if message := find_directory_path_conflicts([file.path for file in self.files]):
            raise ValueError(message)
        return self


class DirectoryAddFilesResponse(Schema):
    """Presigned upload links for files added to a directory asset."""

    asset: Asset
    files: dict[Path, str]
    headers: dict[Path, dict[str, str]]


class PresignedUpload(NamedTuple):
    """One local file paired with the presigned link and headers the backend signed."""

    relative_path: str
    local_path: Path
    url: str
    headers: dict[str, str]
    size: int
