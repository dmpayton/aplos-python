from __future__ import annotations

import base64
import time
from typing import TYPE_CHECKING, Any, Literal

import anyio
import pytest
import respx
from cryptography.hazmat.primitives.asymmetric import padding, rsa

import aplos

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

BASE_URL = "https://app.aplos.com/hermes/api/v1/"
CLIENT_ID = "a1b2c3d4-e5f6-test-client"
TOKEN = "decrypted-access-token"


@pytest.fixture(scope="session")
def private_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def encrypt_token(key: rsa.RSAPrivateKey, token: str = TOKEN) -> str:
    """Encrypt a token the way the Aplos auth endpoint does."""
    return base64.b64encode(key.public_key().encrypt(token.encode(), padding.PKCS1v15())).decode()


def auth_body(key: rsa.RSAPrivateKey, token: str = TOKEN) -> dict[str, Any]:
    return {
        "version": "v2_0_0",
        "status": 200,
        "data": {"expires": "2030-01-01T00:00:00.000-0700", "token": encrypt_token(key, token)},
    }


def envelope(key: str, value: Any, *, next_page: bool = False) -> dict[str, Any]:
    """Wrap ``value`` the way Aplos wraps response data."""
    body: dict[str, Any] = {"version": "v2_0_0", "status": 200, "data": {key: value}}
    if next_page:
        body["links"] = {"next": "/api/v1/whatever?page_num=2"}
    return body


def error_body(status: int, message: str, code: int) -> dict[str, Any]:
    return {"version": "v2_0_0", "status": status, "exception": {"message": message, "code": code}}


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "APLOS_CLIENT_ID",
        "APLOS_PRIVATE_KEY",
        "APLOS_PRIVATE_KEY_PATH",
        "APLOS_BASE_URL",
        # The live write suite's own variables. Its session-scoped ``sandbox`` fixture reads
        # them before this function-scoped fixture runs; unit tests must not see them.
        "APLOS_TRIAL_CLIENT_ID",
        "APLOS_TRIAL_PRIVATE_KEY_PATH",
        "APLOS_LIVE_WRITE",
    ):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(autouse=True)
def sleeps(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Record retry delays instead of actually sleeping."""
    delays: list[float] = []

    async def fake_async_sleep(delay: float) -> None:
        delays.append(delay)

    monkeypatch.setattr(time, "sleep", delays.append)
    monkeypatch.setattr(anyio, "sleep", fake_async_sleep)
    return delays


@pytest.fixture
def mock_api() -> Iterator[respx.MockRouter]:
    with respx.mock(base_url=BASE_URL, assert_all_called=False) as router:
        yield router


@pytest.fixture
def auth_route(mock_api: respx.MockRouter, private_key: rsa.RSAPrivateKey) -> respx.Route:
    return mock_api.get(f"auth/{CLIENT_ID}", name="auth").respond(json=auth_body(private_key))


@pytest.fixture
def client(private_key: rsa.RSAPrivateKey, auth_route: respx.Route) -> Iterator[aplos.Aplos]:
    with aplos.Aplos(client_id=CLIENT_ID, private_key=private_key) as client:
        yield client


@pytest.fixture
def async_client(
    private_key: rsa.RSAPrivateKey, auth_route: respx.Route
) -> Iterator[aplos.AsyncAplos]:
    client = aplos.AsyncAplos(client_id=CLIENT_ID, private_key=private_key)
    yield client
    anyio.run(client.aclose)


class Api:
    """Runs the same call against the sync or the async client.

    Paginators are collected into lists and coroutines are awaited, so one test body covers
    both clients.
    """

    def __init__(
        self, mode: Literal["sync", "async"], sync: aplos.Aplos, async_: aplos.AsyncAplos
    ) -> None:
        self.mode = mode
        self.sync = sync
        self.async_ = async_

    @property
    def client(self) -> aplos.Aplos | aplos.AsyncAplos:
        return self.sync if self.mode == "sync" else self.async_

    def __call__(self, call: Callable[[Any], Any]) -> Any:
        if self.mode == "sync":
            result = call(self.sync)
            return list(result) if isinstance(result, aplos.SyncPaginator) else result

        async def run() -> Any:
            result = call(self.async_)
            if isinstance(result, aplos.AsyncPaginator):
                return [item async for item in result]
            return await result

        return anyio.run(run)


@pytest.fixture(params=["sync", "async"])
def api(request: pytest.FixtureRequest, client: aplos.Aplos, async_client: aplos.AsyncAplos) -> Api:
    return Api(request.param, client, async_client)
