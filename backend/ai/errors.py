"""Provider failure classifications (api/_lib/ai/errors.js)."""
import re


class AiUnavailableError(Exception):
    def __init__(self, message="AI analysis is not configured for this deployment."):
        super().__init__(message)


class AiUnsupportedInputError(Exception):
    pass


class AiProviderError(Exception):
    def __init__(self, message, *, status=None, retryable=False):
        super().__init__(message)
        self.status, self.retryable = status, retryable


def is_retryable_status(status):
    return status == 429 or status is not None and status >= 500


def classify_failure(error):
    if isinstance(error, TimeoutError) or error.__class__.__name__ in ("TimeoutError", "AbortError"):
        return {"status": 504, "code": "timeout", "message": "The automatic check timed out."}
    if isinstance(error, AiProviderError) and (error.status in (402, 403, 429) or error.status is not None and error.status >= 500 or re.search(r"quota|billing|credit|exhausted|overloaded|unavailable|prepayment", str(error), re.I)):
        return {"status": 503, "code": "provider_unavailable", "message": "Automatic checks are unavailable right now."}
    return {"status": 502, "code": "check_failed", "message": "The automatic check failed."}
