"""Unofficial, typed Python client for the Aplos Open API."""

from aplos import models
from aplos._client import Aplos, AsyncAplos
from aplos._exceptions import (
    AmbiguousMatchError,
    APIConnectionError,
    APIResponseValidationError,
    APIStatusError,
    APITimeoutError,
    AplosError,
    AuthenticationError,
    ErrorCode,
    FieldError,
    InternalServerError,
    MatchError,
    NoMatchError,
    NotFoundError,
    PermissionDeniedError,
    RateLimitError,
    TokenDecryptionError,
    UnprocessableEntityError,
)
from aplos._pagination import AsyncPaginator, SyncPaginator
from aplos._version import __version__

__all__ = [
    "APIConnectionError",
    "APIResponseValidationError",
    "APIStatusError",
    "APITimeoutError",
    "AmbiguousMatchError",
    "Aplos",
    "AplosError",
    "AsyncAplos",
    "AsyncPaginator",
    "AuthenticationError",
    "ErrorCode",
    "FieldError",
    "InternalServerError",
    "MatchError",
    "NoMatchError",
    "NotFoundError",
    "PermissionDeniedError",
    "RateLimitError",
    "SyncPaginator",
    "TokenDecryptionError",
    "UnprocessableEntityError",
    "__version__",
    "models",
]
