"""Configuration for this library."""

from typing import Annotated, Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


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
    # Limits enforced by entitycore. A replace goes through the small-file upload path.
    # A file added to a directory is one storage PUT, which cannot exceed 5 GiB, and each
    # request accepts at most directory_add_files_max files.
    asset_post_max_size: Annotated[
        int,
        Field(description="Maximum size in bytes for a small-file asset upload or replace."),
    ] = 150 * 1024**2
    s3_single_put_max_size: Annotated[
        int,
        Field(description="Maximum size in bytes for one storage PUT when adding directory files."),
    ] = 5 * 1024**3
    directory_add_files_max: Annotated[
        int,
        Field(description="Maximum number of files accepted in one directory-add request."),
    ] = 10


settings = Settings()
