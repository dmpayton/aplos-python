"""The synchronous :class:`Aplos` and asynchronous :class:`AsyncAplos` clients."""

from __future__ import annotations

import copy
import time
from typing import TYPE_CHECKING, Any, Self

import anyio
import httpx

from aplos import _resources
from aplos._auth import AsyncTokenCache, SyncTokenCache
from aplos._base_client import (
    DEFAULT_MAX_RETRIES,
    DEFAULT_TIMEOUT,
    NOT_GIVEN,
    BaseClient,
    NotGiven,
    Result,
    connection_error,
    is_idempotent,
    is_token_error,
    log,
    retry_delay,
    should_retry_error,
    should_retry_status,
    to_result,
)

if TYPE_CHECKING:
    import os
    from collections.abc import Mapping
    from types import TracebackType

    from aplos._auth import PrivateKeyInput


class Aplos(BaseClient):
    """Synchronous client for the Aplos API.

    Credentials default to the ``APLOS_CLIENT_ID`` and ``APLOS_PRIVATE_KEY`` (or
    ``APLOS_PRIVATE_KEY_PATH``) environment variables. The private key may be PEM, or the
    base64 key file downloaded from Aplos's API settings page, as is.

    Use the client as a context manager, or call :meth:`close`, to release connections::

        with aplos.Aplos(client_id="...", private_key_path="aplos.key") as client:
            for contact in client.contacts.list(name="smith"):
                print(contact.id, contact.lastname)

    Args:
        client_id: The API client ID from Aplos.
        private_key: The private key's contents, or a loaded RSA key.
        private_key_path: Path to the private key file (instead of ``private_key``).
        account_id: Send requests for this Aplos account (``aplos-account-id`` header). Only
            needed by partners whose client accesses more than one organization.
        base_url: Override the API base URL (``APLOS_BASE_URL``).
        timeout: Request timeout in seconds, or an ``httpx.Timeout``.
        max_retries: How many times to retry rate-limited requests, server errors, and
            connection failures. POST requests are only retried when it's known to be safe.
        http_client: An ``httpx.Client`` to send requests with, e.g. to configure proxies.
            The caller remains responsible for closing it.
    """

    def __init__(
        self,
        *,
        client_id: str | None = None,
        private_key: PrivateKeyInput | None = None,
        private_key_path: str | os.PathLike[str] | None = None,
        account_id: str | None = None,
        base_url: str | httpx.URL | None = None,
        timeout: float | httpx.Timeout = DEFAULT_TIMEOUT,
        max_retries: int = DEFAULT_MAX_RETRIES,
        http_client: httpx.Client | None = None,
    ) -> None:
        self._configure(
            client_id=client_id,
            private_key=private_key,
            private_key_path=private_key_path,
            account_id=account_id,
            base_url=base_url,
            timeout=timeout,
            max_retries=max_retries,
        )
        self._owns_http = http_client is None
        self._http = http_client or httpx.Client(timeout=self._timeout)
        self._tokens = SyncTokenCache()
        self._init_resources()

    def _init_resources(self) -> None:
        self.accounts = _resources.Accounts(self)
        self.contacts = _resources.Contacts(self)
        self.contributions = _resources.Contributions(self)
        self.funds = _resources.Funds(self)
        self.individual_contributions = _resources.IndividualContributions(self)
        self.partners = _resources.Partners(self)
        self.payables = _resources.Payables(self)
        self.purposes = _resources.Purposes(self)
        self.receivables = _resources.Receivables(self)
        self.tags = _resources.Tags(self)
        self.tax_tags = _resources.TaxTags(self)
        self.transactions = _resources.Transactions(self)

    def with_options(
        self,
        *,
        account_id: str | NotGiven | None = NOT_GIVEN,
        timeout: float | httpx.Timeout | NotGiven = NOT_GIVEN,
        max_retries: int | NotGiven = NOT_GIVEN,
    ) -> Self:
        """Return a copy of this client with some options changed.

        The copy shares this client's connection pool and access token, so it's cheap to make.
        Close the original client, not the copy, when you're done.
        """
        clone = copy.copy(self)
        clone._apply_options(account_id, timeout, max_retries)
        clone._owns_http = False
        clone._init_resources()
        return clone

    def close(self) -> None:
        """Close the underlying HTTP client, unless it was passed in by the caller."""
        if self._owns_http:
            self._http.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, str] | None = None,
        json_body: Any = None,
        idempotent: bool | None = None,
    ) -> Result:
        """Send an authenticated request.

        ``idempotent`` says whether it's safe to retry after the server may have processed the
        request. It defaults to true for GET, PUT, and DELETE.
        """
        response = self._send(
            method,
            path,
            params=params,
            json_body=json_body,
            authenticated=True,
            idempotent=is_idempotent(method) if idempotent is None else idempotent,
        )
        return to_result(response)

    def _access_token(self) -> str:
        if (token := self._tokens.get()) is not None:
            return token
        with self._tokens.lock:
            # Another thread may have fetched a token while this one waited for the lock.
            if (token := self._tokens.get()) is not None:
                return token
            log.debug("Requesting a new access token")
            response = self._send(
                "GET",
                self._auth_path,
                params=None,
                json_body=None,
                authenticated=False,
                idempotent=True,
            )
            token, ttl = self._parse_token(to_result(response))
            self._tokens.set(token, ttl)
            return token

    def _send(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, str] | None,
        json_body: Any,
        authenticated: bool,
        idempotent: bool,
    ) -> httpx.Response:
        attempt = 0
        refreshed_token = False
        while True:
            token = self._access_token() if authenticated else None
            request = self._build_request(
                self._http, method, path, params=params, json_body=json_body, token=token
            )
            try:
                response = self._http.send(request)
            except httpx.TransportError as error:
                if attempt < self._max_retries and should_retry_error(error, idempotent=idempotent):
                    delay = retry_delay(attempt)
                    log.info("%s %s failed (%r); retrying in %.2fs", method, path, error, delay)
                    attempt += 1
                    time.sleep(delay)
                    continue
                raise connection_error(error) from error

            log.debug("%s %s -> %s", method, path, response.status_code)
            if token is not None and not refreshed_token and is_token_error(response):
                log.debug("Access token rejected; requesting a new one")
                self._tokens.invalidate(token)
                refreshed_token = True
                continue
            if attempt < self._max_retries and should_retry_status(
                response.status_code, idempotent=idempotent
            ):
                delay = retry_delay(attempt, response)
                log.info(
                    "%s %s returned %s; retrying in %.2fs",
                    method,
                    path,
                    response.status_code,
                    delay,
                )
                attempt += 1
                time.sleep(delay)
                continue
            return response


class AsyncAplos(BaseClient):
    """Asynchronous client for the Aplos API.

    Takes the same arguments as :class:`Aplos`, except that ``http_client`` is an
    ``httpx.AsyncClient``. Use it as an async context manager, or call :meth:`aclose`::

        async with aplos.AsyncAplos() as client:
            async for contact in client.contacts.list(name="smith"):
                print(contact.id, contact.lastname)
    """

    def __init__(
        self,
        *,
        client_id: str | None = None,
        private_key: PrivateKeyInput | None = None,
        private_key_path: str | os.PathLike[str] | None = None,
        account_id: str | None = None,
        base_url: str | httpx.URL | None = None,
        timeout: float | httpx.Timeout = DEFAULT_TIMEOUT,
        max_retries: int = DEFAULT_MAX_RETRIES,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._configure(
            client_id=client_id,
            private_key=private_key,
            private_key_path=private_key_path,
            account_id=account_id,
            base_url=base_url,
            timeout=timeout,
            max_retries=max_retries,
        )
        self._owns_http = http_client is None
        self._http = http_client or httpx.AsyncClient(timeout=self._timeout)
        self._tokens = AsyncTokenCache()
        self._init_resources()

    def _init_resources(self) -> None:
        self.accounts = _resources.AsyncAccounts(self)
        self.contacts = _resources.AsyncContacts(self)
        self.contributions = _resources.AsyncContributions(self)
        self.funds = _resources.AsyncFunds(self)
        self.individual_contributions = _resources.AsyncIndividualContributions(self)
        self.partners = _resources.AsyncPartners(self)
        self.payables = _resources.AsyncPayables(self)
        self.purposes = _resources.AsyncPurposes(self)
        self.receivables = _resources.AsyncReceivables(self)
        self.tags = _resources.AsyncTags(self)
        self.tax_tags = _resources.AsyncTaxTags(self)
        self.transactions = _resources.AsyncTransactions(self)

    def with_options(
        self,
        *,
        account_id: str | NotGiven | None = NOT_GIVEN,
        timeout: float | httpx.Timeout | NotGiven = NOT_GIVEN,
        max_retries: int | NotGiven = NOT_GIVEN,
    ) -> Self:
        """Return a copy of this client with some options changed.

        The copy shares this client's connection pool and access token, so it's cheap to make.
        Close the original client, not the copy, when you're done.
        """
        clone = copy.copy(self)
        clone._apply_options(account_id, timeout, max_retries)
        clone._owns_http = False
        clone._init_resources()
        return clone

    async def aclose(self) -> None:
        """Close the underlying HTTP client, unless it was passed in by the caller."""
        if self._owns_http:
            await self._http.aclose()

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.aclose()

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, str] | None = None,
        json_body: Any = None,
        idempotent: bool | None = None,
    ) -> Result:
        """Send an authenticated request.

        ``idempotent`` says whether it's safe to retry after the server may have processed the
        request. It defaults to true for GET, PUT, and DELETE.
        """
        response = await self._send(
            method,
            path,
            params=params,
            json_body=json_body,
            authenticated=True,
            idempotent=is_idempotent(method) if idempotent is None else idempotent,
        )
        return to_result(response)

    async def _access_token(self) -> str:
        if (token := self._tokens.get()) is not None:
            return token
        async with self._tokens.lock:
            # Another task may have fetched a token while this one waited for the lock.
            if (token := self._tokens.get()) is not None:
                return token
            log.debug("Requesting a new access token")
            response = await self._send(
                "GET",
                self._auth_path,
                params=None,
                json_body=None,
                authenticated=False,
                idempotent=True,
            )
            token, ttl = self._parse_token(to_result(response))
            self._tokens.set(token, ttl)
            return token

    async def _send(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, str] | None,
        json_body: Any,
        authenticated: bool,
        idempotent: bool,
    ) -> httpx.Response:
        attempt = 0
        refreshed_token = False
        while True:
            token = await self._access_token() if authenticated else None
            request = self._build_request(
                self._http, method, path, params=params, json_body=json_body, token=token
            )
            try:
                response = await self._http.send(request)
            except httpx.TransportError as error:
                if attempt < self._max_retries and should_retry_error(error, idempotent=idempotent):
                    delay = retry_delay(attempt)
                    log.info("%s %s failed (%r); retrying in %.2fs", method, path, error, delay)
                    attempt += 1
                    await anyio.sleep(delay)
                    continue
                raise connection_error(error) from error

            log.debug("%s %s -> %s", method, path, response.status_code)
            if token is not None and not refreshed_token and is_token_error(response):
                log.debug("Access token rejected; requesting a new one")
                self._tokens.invalidate(token)
                refreshed_token = True
                continue
            if attempt < self._max_retries and should_retry_status(
                response.status_code, idempotent=idempotent
            ):
                delay = retry_delay(attempt, response)
                log.info(
                    "%s %s returned %s; retrying in %.2fs",
                    method,
                    path,
                    response.status_code,
                    delay,
                )
                attempt += 1
                await anyio.sleep(delay)
                continue
            return response
