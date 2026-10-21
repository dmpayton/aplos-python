"""Pieces shared by the sync and async clients that don't depend on how I/O is done."""

from __future__ import annotations

import json
import logging
import os
import random
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from email.utils import parsedate_to_datetime
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, TypeVar
from urllib.parse import quote

import httpx
import pydantic

from aplos import _auth
from aplos._exceptions import (
    APIConnectionError,
    APIResponseValidationError,
    APITimeoutError,
    ErrorCode,
    NotFoundError,
    error_from_response,
)
from aplos._version import __version__

if TYPE_CHECKING:
    from collections.abc import Mapping

    from cryptography.hazmat.primitives.asymmetric import rsa

log = logging.getLogger("aplos")

DEFAULT_BASE_URL: Final = "https://app.aplos.com/hermes/api/v1/"
DEFAULT_TIMEOUT: Final = httpx.Timeout(30.0, connect=10.0)
DEFAULT_MAX_RETRIES: Final = 2
INITIAL_RETRY_DELAY: Final = 0.5
MAX_RETRY_DELAY: Final = 8.0
MAX_RETRY_AFTER: Final = 60.0
USER_AGENT: Final = f"aplos-sdk-python/{__version__}"

_RETRYABLE_STATUSES: Final = frozenset({429, 500, 502, 503, 504})
# POST is not idempotent: retrying one the server may have processed could duplicate records.
# Action endpoints that are PUTs (e.g. paying a bill) opt out individually.
_IDEMPOTENT_METHODS: Final = frozenset({"GET", "PUT", "DELETE"})
_TOKEN_ERROR_CODES: Final = frozenset(
    {ErrorCode.MISSING_TOKEN, ErrorCode.REVOKED_TOKEN, ErrorCode.EXPIRED_TOKEN}
)

ModelT = TypeVar("ModelT", bound=pydantic.BaseModel)


class NotGiven(Enum):
    """Sentinel type for "argument not passed", where ``None`` is a meaningful value."""

    NOT_GIVEN = "NOT_GIVEN"

    def __repr__(self) -> str:
        return "NOT_GIVEN"


NOT_GIVEN: Final = NotGiven.NOT_GIVEN


@dataclass(frozen=True, slots=True)
class Result:
    """A successful API response and its decoded JSON body."""

    response: httpx.Response
    body: dict[str, Any]

    @property
    def data(self) -> dict[str, Any]:
        data = self.body.get("data")
        if not isinstance(data, dict):
            raise APIResponseValidationError(
                "Response has no 'data' object.", response=self.response
            )
        return data

    @property
    def has_more(self) -> bool:
        links = self.body.get("links")
        return isinstance(links, dict) and bool(links.get("next"))

    def one(self, model: type[ModelT], *, key: str, list_key: str) -> ModelT:
        data = self.data
        raw = data.get(key)
        # Some endpoints (e.g. contacts) return a single resource as a one-item list.
        if raw is None and isinstance(items := data.get(list_key), list) and len(items) == 1:
            raw = items[0]
        if raw is None:
            meta = self.body.get("meta")
            if isinstance(meta, dict) and meta.get("resource_count") == 0:
                # Some endpoints (e.g. accounts, funds) report a missing record as an empty 200.
                raise NotFoundError(
                    f"No {key} found (the API returned no data).",
                    response=self.response,
                    body=self.body,
                    code=None,
                )
            raise APIResponseValidationError(
                f"Response data has no {key!r} object.", response=self.response
            )
        return self.validate(model, raw)

    def many(self, model: type[ModelT], *, list_key: str) -> list[ModelT]:
        # An empty page may omit ``data`` entirely.
        data = self.body.get("data") or {}
        items = data.get(list_key, []) if isinstance(data, dict) else None
        if not isinstance(items, list):
            raise APIResponseValidationError(
                f"Response data has no {list_key!r} list.", response=self.response
            )
        return [self.validate(model, item) for item in items]

    def validate(self, model: type[ModelT], raw: Any) -> ModelT:
        try:
            return model.model_validate(raw)
        except pydantic.ValidationError as exc:
            raise APIResponseValidationError(
                f"Unexpected {model.__name__} data in response: {exc}", response=self.response
            ) from exc


def to_result(response: httpx.Response) -> Result:
    """Raise for error responses; otherwise decode the JSON body, keeping decimals exact."""
    if response.is_error:
        raise error_from_response(response)
    try:
        body = response.json(parse_float=Decimal)
    except ValueError:
        body = None
    if not isinstance(body, dict):
        raise APIResponseValidationError("Expected a JSON object in response.", response=response)
    return Result(response, body)


def is_token_error(response: httpx.Response) -> bool:
    """Whether a response says the access token is missing, expired, or revoked."""
    return response.status_code == 401 and error_from_response(response).code in _TOKEN_ERROR_CODES


def is_idempotent(method: str) -> bool:
    return method in _IDEMPOTENT_METHODS


def should_retry_status(status_code: int, *, idempotent: bool) -> bool:
    if status_code == 429:  # Rate-limited requests were not processed, so any request is safe.
        return True
    return status_code in _RETRYABLE_STATUSES and idempotent


def should_retry_error(error: httpx.TransportError, *, idempotent: bool) -> bool:
    # Connection failures happen before the request is sent, so any request is safe.
    if isinstance(error, httpx.ConnectError | httpx.ConnectTimeout | httpx.PoolTimeout):
        return True
    return idempotent


def retry_delay(attempt: int, response: httpx.Response | None = None) -> float:
    """Seconds to wait before retry number ``attempt`` (0-based)."""
    if response is not None:
        retry_after = parse_retry_after(response.headers.get("retry-after"))
        if retry_after is not None:
            return min(retry_after, MAX_RETRY_AFTER)
    delay = min(INITIAL_RETRY_DELAY * 2.0**attempt, MAX_RETRY_DELAY)
    return delay * random.uniform(0.75, 1.0)  # noqa: S311 - jitter, not cryptography


def parse_retry_after(value: str | None) -> float | None:
    if not value:
        return None
    try:
        return max(float(value), 0.0)
    except ValueError:
        pass
    try:
        retry_at = parsedate_to_datetime(value)
    except (ValueError, TypeError):
        return None
    return max((retry_at - datetime.now(UTC)).total_seconds(), 0.0)


def connection_error(error: httpx.TransportError) -> APIConnectionError:
    if isinstance(error, httpx.TimeoutException):
        return APITimeoutError("Request timed out.")
    return APIConnectionError(f"Connection error: {error}")


def _resolve_private_key(
    private_key: _auth.PrivateKeyInput | None, private_key_path: str | os.PathLike[str] | None
) -> _auth.PrivateKeyInput:
    if private_key is not None and private_key_path is not None:
        msg = "Pass either private_key or private_key_path, not both."
        raise ValueError(msg)
    if private_key is not None:
        return private_key
    if private_key_path is None:
        if env_key := os.environ.get("APLOS_PRIVATE_KEY"):
            return env_key
        private_key_path = os.environ.get("APLOS_PRIVATE_KEY_PATH")
    if private_key_path is None:
        msg = (
            "An Aplos private key is required: pass private_key or private_key_path, or set "
            "APLOS_PRIVATE_KEY or APLOS_PRIVATE_KEY_PATH."
        )
        raise ValueError(msg)
    return Path(private_key_path).expanduser().read_bytes()


class BaseClient:
    """Configuration, request building, and auth parsing shared by both clients."""

    _client_id: str
    _private_key: rsa.RSAPrivateKey
    _account_id: str | None
    _base_url: httpx.URL
    _timeout: httpx.Timeout
    _max_retries: int

    def _configure(
        self,
        *,
        client_id: str | None,
        private_key: _auth.PrivateKeyInput | None,
        private_key_path: str | os.PathLike[str] | None,
        account_id: str | None,
        base_url: str | httpx.URL | None,
        timeout: float | httpx.Timeout,
        max_retries: int,
    ) -> None:
        client_id = client_id or os.environ.get("APLOS_CLIENT_ID")
        if not client_id:
            msg = "An Aplos client ID is required: pass client_id or set APLOS_CLIENT_ID."
            raise ValueError(msg)
        if max_retries < 0:
            msg = f"max_retries must be at least 0, got {max_retries}."
            raise ValueError(msg)
        self._client_id = client_id
        self._private_key = _auth.load_private_key(
            _resolve_private_key(private_key, private_key_path)
        )
        self._account_id = account_id
        url = str(base_url or os.environ.get("APLOS_BASE_URL") or DEFAULT_BASE_URL)
        self._base_url = httpx.URL(url if url.endswith("/") else f"{url}/")
        self._timeout = timeout if isinstance(timeout, httpx.Timeout) else httpx.Timeout(timeout)
        self._max_retries = max_retries

    def _apply_options(
        self,
        account_id: str | NotGiven | None,
        timeout: float | httpx.Timeout | NotGiven,
        max_retries: int | NotGiven,
    ) -> None:
        if account_id is not NOT_GIVEN:
            self._account_id = account_id
        if not isinstance(timeout, NotGiven):
            self._timeout = (
                timeout if isinstance(timeout, httpx.Timeout) else httpx.Timeout(timeout)
            )
        if not isinstance(max_retries, NotGiven):
            if max_retries < 0:
                msg = f"max_retries must be at least 0, got {max_retries}."
                raise ValueError(msg)
            self._max_retries = max_retries

    @property
    def client_id(self) -> str:
        return self._client_id

    @property
    def account_id(self) -> str | None:
        """The Aplos account (organization) requests are sent for, if not the client's own."""
        return self._account_id

    @property
    def base_url(self) -> httpx.URL:
        return self._base_url

    @property
    def timeout(self) -> httpx.Timeout:
        return self._timeout

    @property
    def max_retries(self) -> int:
        return self._max_retries

    @property
    def _auth_path(self) -> str:
        return f"auth/{quote(self._client_id, safe='')}"

    def _build_request(
        self,
        http: httpx.Client | httpx.AsyncClient,
        method: str,
        path: str,
        *,
        params: Mapping[str, str] | None,
        json_body: Any,
        token: str | None,
    ) -> httpx.Request:
        headers = {"Accept": "application/json", "User-Agent": USER_AGENT}
        if token is not None:
            # Aplos's docs and example clients use "Bearer: <token>", colon included.
            headers["Authorization"] = f"Bearer: {token}"
        if self._account_id is not None:
            headers["aplos-account-id"] = self._account_id
        content = None
        if json_body is not None:
            content = json.dumps(json_body).encode()
            headers["Content-Type"] = "application/json"
        return http.build_request(
            method,
            self._base_url.join(path),
            params=params,
            content=content,
            headers=headers,
            timeout=self._timeout,
        )

    def _parse_token(self, result: Result) -> tuple[str, float]:
        """Decrypt the token in an auth response and work out how long to cache it."""
        data = result.data
        encrypted = data.get("token")
        if not isinstance(encrypted, str) or not encrypted:
            raise APIResponseValidationError(
                "Auth response has no token.", response=result.response
            )
        token = _auth.decrypt_token(encrypted, self._private_key)
        expires = data.get("expires")
        ttl = _auth.token_ttl(
            expires if isinstance(expires, str) else None, result.response.headers.get("date")
        )
        return token, ttl

    def __repr__(self) -> str:
        account = f", account_id={self._account_id!r}" if self._account_id else ""
        return f"{type(self).__name__}(client_id={self._client_id!r}{account})"
