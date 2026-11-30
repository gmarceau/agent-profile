class CLIError(Exception):
    """Base for errors reported to the user: printed to stderr, exit code 2."""


class ConfigError(CLIError):
    """A profile definition is missing, empty, or malformed."""


class SyncError(CLIError):
    """Applying or removing a profile would clobber files it does not own."""


class StateError(CLIError):
    """The project's .agent-profile.json is unreadable or malformed."""


class EngineError(CLIError):
    """The skills engine (gh skill install) failed."""

