"""Typed exceptions. Every failure is explicit; nothing fails silently into a verdict."""


class VexproofError(Exception):
    """Base class for all vexproof errors."""


class ConfigError(VexproofError):
    """Invalid or missing configuration."""


class IngestError(VexproofError):
    """A repository, SBOM or profile could not be read."""


class IntelError(VexproofError):
    """A vulnerability-intelligence source returned unusable data."""


class ApprovalError(VexproofError):
    """A VEX draft could not be proposed, read or decided."""


class UnknownDraftError(ApprovalError):
    """There is no draft with this id."""

    def __init__(self, draft_id: str) -> None:
        super().__init__(f"there is no draft {draft_id}")


class InvestigationError(VexproofError):
    """An alert of a finished scan could not be investigated."""
