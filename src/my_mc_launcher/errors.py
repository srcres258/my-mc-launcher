"""Application errors and their CLI exit statuses."""


class LauncherError(Exception):
    """Base error for user-facing failures."""

    exit_code = 1


class ConfigurationError(LauncherError):
    """Invalid CLI input, configuration, or configuration precedence."""

    exit_code = 2


class LocalEnvironmentError(LauncherError):
    """A required local runtime path or tool is unavailable."""

    exit_code = 1


class BackendError(LauncherError):
    """PortableMC could not be executed or failed."""

    exit_code = 1


class ProtocolError(LauncherError):
    """PortableMC machine output did not match the supported v5 contract."""

    exit_code = 1
