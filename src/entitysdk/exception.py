"""Exception classes."""


class EntitySDKError(Exception):
    """Base exception class for EntitySDK."""


class RouteNotFoundError(EntitySDKError):
    """Raised when a route is not found."""


class IteratorResultError(EntitySDKError):
    """Raised when the result of an iterator is not as expected."""


class DependencyError(EntitySDKError):
    """Raised when a dependency check fails."""


class StagingError(EntitySDKError):
    """Raised when a staging operation has failed."""


class AssetVersionMismatchError(EntitySDKError):
    """Raised when an asset changed since it was read, so a replace wrote nothing.

    Attributes:
        current_sha256: SHA-256 digest of the content now stored, when the server reports it.
    """

    def __init__(self, message: str, *, current_sha256: str | None) -> None:
        """Store the digest of the current content."""
        super().__init__(message)
        self.current_sha256 = current_sha256


class DirectoryAddFilesError(EntitySDKError):
    """Raised when some files could not be added to a directory asset.

    Attributes:
        stored: Paths whose bytes are stored in the directory.
        failed: Paths that were tried and failed, with the error of each.
        not_attempted: Paths that were not tried because an earlier step failed.
    """

    def __init__(
        self,
        message: str,
        *,
        stored: list[str],
        failed: dict[str, Exception],
        not_attempted: list[str],
    ) -> None:
        """Store the outcome of each path."""
        super().__init__(message)
        self.stored = stored
        self.failed = failed
        self.not_attempted = not_attempted
