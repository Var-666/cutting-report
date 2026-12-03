class ReportAnalysisPendingError(RuntimeError):
    """Keep the job queued until a usable model result or matching cache exists."""


class ReportPipelineCancelled(RuntimeError):
    """Raised when the report worker is shutting down between pipeline stages."""
