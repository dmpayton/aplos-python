"""Exception hierarchy for the Aplos API client.

Every exception raised by this library derives from :class:`AplosError`. Errors returned
by the API derive from :class:`APIStatusError` and carry the HTTP status, the Aplos
application error code (see :class:`ErrorCode`), and the raw response.
"""

from __future__ import annotations

from enum import IntEnum
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import httpx

__all__ = [
    "APIConnectionError",
    "APIResponseValidationError",
    "APIStatusError",
    "APITimeoutError",
    "AmbiguousMatchError",
    "AplosError",
    "AuthenticationError",
    "ErrorCode",
    "InternalServerError",
    "MatchError",
    "NoMatchError",
    "NotFoundError",
    "PermissionDeniedError",
    "RateLimitError",
    "TokenDecryptionError",
    "UnprocessableEntityError",
    "error_from_response",
]


class ErrorCode(IntEnum):
    """Aplos application error codes, returned in the ``exception.code`` response field."""

    # Authorization: 1000-1999
    CLIENT_DISABLED = 1001
    MISSING_TOKEN = 1002
    REVOKED_TOKEN = 1003
    EXPIRED_TOKEN = 1004
    CLIENT_INVALID = 1005
    CLIENT_UNAUTHORIZED = 1006
    # Access: 3000-3999
    UNAUTHORIZED = 3000
    NOT_AVAILABLE = 3001
    MISSING_INPUT = 3002
    # Data: 4000-4999
    INVALID_DATA = 4000
    REQUIRED_DATA = 4001
    INVALID_DATA_FORMAT = 4002
    INVALID_DATA_LENGTH_MINIMUM = 4003
    INVALID_DATA_LENGTH_MAXIMUM = 4004
    LINES_OUT_OF_BALANCE = 4005
    LINES_DO_NOT_SUM = 4006
    INVALID_ACCOUNT_TYPE = 4007
    CLOSED_PERIOD = 4008
    # Service
    SERVICE_ERROR = 5000


class AplosError(Exception):
    """Base class for every exception raised by this library."""


class MatchError(AplosError, LookupError):
    """A lookup by name did not find exactly one record."""


class NoMatchError(MatchError):
    """No record has the given name."""


class AmbiguousMatchError(MatchError):
    """More than one record has the given name."""

    def __init__(self, message: str, *, matches: list[Any] | None = None) -> None:
        super().__init__(message)
        self.matches = matches if matches is not None else []

    def __reduce__(self) -> tuple[Any, ...]:
        # Exception pickling replays ``args`` positionally, which can't carry keyword-only args.
        return (_rebuild_ambiguous, (str(self), self.matches))


def _rebuild_ambiguous(message: str, matches: list[Any]) -> AmbiguousMatchError:
    return AmbiguousMatchError(message, matches=matches)


class APIConnectionError(AplosError):
    """The request did not get a response, e.g. DNS failure or a refused connection."""


class APITimeoutError(APIConnectionError):
    """The request timed out."""


class TokenDecryptionError(AplosError):
    """The access token could not be decrypted, usually because the private key is wrong."""


class APIResponseValidationError(AplosError):
    """The API returned a success status, but the body was not in the expected shape."""

    def __init__(self, message: str, *, response: httpx.Response) -> None:
        super().__init__(message)
        self.message = message
        self.response = response


class APIStatusError(AplosError):
    """The API responded with a non-success HTTP status."""

    def __init__(
        self,
        message: str,
        *,
        response: httpx.Response,
        body: Any,
        code: ErrorCode | int | None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.response = response
        self.status_code = response.status_code
        self.body = body
        #: An :class:`ErrorCode` when the code is documented, otherwise the raw integer.
        self.code = code

    def __str__(self) -> str:
        suffix = f" (code {int(self.code)})" if self.code is not None else ""
        return f"{self.status_code}: {self.message}{suffix}"


class AuthenticationError(APIStatusError):
    """401: missing, invalid, expired, or revoked token, or a disabled client."""


class PermissionDeniedError(APIStatusError):
    """403: the requested data is not available to this client."""


class NotFoundError(APIStatusError):
    """404: the requested resource does not exist."""


class UnprocessableEntityError(APIStatusError):
    """422: the request was missing required input or contained invalid data."""


class RateLimitError(APIStatusError):
    """429: too many requests."""


class InternalServerError(APIStatusError):
    """5xx: the service failed to process the request."""


_STATUS_ERRORS: dict[int, type[APIStatusError]] = {
    401: AuthenticationError,
    403: PermissionDeniedError,
    404: NotFoundError,
    422: UnprocessableEntityError,
    429: RateLimitError,
}


def error_from_response(response: httpx.Response) -> APIStatusError:
    """Build the most specific :class:`APIStatusError` for an error response.

    Aplos error bodies look like ``{"status": 401, "exception": {"message": ..., "code": ...}}``,
    but this tolerates bodies that are missing, not JSON, or shaped differently.
    """
    message = response.reason_phrase or f"HTTP {response.status_code}"
    code: ErrorCode | int | None = None
    try:
        body: Any = response.json()
    except ValueError:
        body = response.text or None

    if isinstance(body, dict) and isinstance(exception := body.get("exception"), dict):
        message = str(exception.get("message") or message)
        raw_code = exception.get("code")
        if isinstance(raw_code, int) and not isinstance(raw_code, bool):
            try:
                code = ErrorCode(raw_code)
            except ValueError:
                code = raw_code

    if response.status_code in _STATUS_ERRORS:
        error_class = _STATUS_ERRORS[response.status_code]
    elif response.status_code >= 500:
        error_class = InternalServerError
    else:
        error_class = APIStatusError
    return error_class(message, response=response, body=body, code=code)
