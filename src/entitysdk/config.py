"""Configuration for this library."""

from typing import Annotated, Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# S3 limit for one PUT, either a whole object or one part of a multipart upload. Same as
# entitycore's S3_SINGLE_PUT_MAX_SIZE default, and fixed by S3, so it is not a setting.
S3_SINGLE_PUT_MAX_SIZE = 5 * 1024**3


class Settings(BaseSettings):
    """Constants for this library."""

    model_config = SettingsConfigDict(
        env_prefix="ENTITYSDK_",
        case_sensitive=False,
    )
    page_size: Annotated[
        int | None,
        Field(
            description="Default pagination page size, or None to use server default.",
        ),
    ] = None
    local_api_url: Annotated[
        str,
        Field(
            description="Default local entitycore API url.",
        ),
    ] = "http://127.0.0.1:8000"
    staging_api_url: Annotated[
        str,
        Field(
            description="Default staging entitycore API url.",
        ),
    ] = "https://staging.cell-a.openbraininstitute.org/api/entitycore"
    production_api_url: Annotated[
        str,
        Field(
            description="Default production entitycore API url.",
        ),
    ] = "https://cell-a.openbraininstitute.org/api/entitycore"
    connect_timeout: Annotated[
        float,
        Field(
            description="Maximum time to wait until a connection is established, in seconds.",
        ),
    ] = 15
    read_timeout: Annotated[
        float,
        Field(
            description="Maximum time to wait for a chunk of data to be received, in seconds.",
        ),
    ] = 300
    write_timeout: Annotated[
        float,
        Field(
            description="Maximum time to wait for a chunk of data to be sent, in seconds.",
        ),
    ] = 30
    pool_timeout: Annotated[
        float,
        Field(
            description="Maximum time to acquire a connection from the pool, in seconds.",
        ),
    ] = 5
    deserialize_model_extra: Annotated[
        Literal["ignore", "forbid"],
        Field(
            description="How to handle extra fields during the deserialization of models.",
        ),
    ] = "ignore"
    download_stream_data_buffer_size: Annotated[
        int, Field(description="Buffer size in bytes for streaming downloads.")
    ] = 256 * 1024
    # Copies of entitycore settings, checked locally to fail before sending any bytes. Keep
    # them equal to the server values. When those change, override them with the matching
    # environment variables.
    asset_post_max_size: Annotated[
        int,
        Field(
            description=(
                "Maximum size in bytes for a small-file asset upload or replace. "
                "Same as entitycore's API_ASSET_POST_MAX_SIZE."
            ),
        ),
    ] = 150 * 1024**2
    directory_add_files_max: Annotated[
        int,
        Field(
            description=(
                "Maximum number of files accepted in one directory-add request. "
                "Same as entitycore's DIRECTORY_ADD_FILES_MAX."
            ),
        ),
    ] = 10


settings = Settings()
