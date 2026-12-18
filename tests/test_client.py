from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from typing import TYPE_CHECKING, Any

import anyio
import httpx
import pytest
from cryptography.hazmat.primitives import serialization

import aplos
from aplos._base_client import USER_AGENT
from tests.conftest import (
    BASE_URL,
    CLIENT_ID,
    TOKEN,
    Api,
    auth_body,
    encrypt_token,
    envelope,
    error_body,
)

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    import respx
    from cryptography.hazmat.primitives.asymmetric import rsa

FUND = {"id": 1, "name": "General Fund"}
TRANSACTION_INPUT = {
    "date": "2015-06-01",
    "lines": [
        {"amount": 1, "account": {"account_number": 1000}, "fund": {"id": 1}},
        {"amount": -1, "account": {"account_number": 4000}, "fund": {"id": 1}},
    ],
}


# --- Requests and authentication ----------------------------------------------------------


def test_sends_documented_headers(api: Api, mock_api: respx.MockRouter) -> None:
    route = mock_api.get("funds/1").respond(json=envelope("fund", FUND))

    fund = api(lambda c: c.funds.get(1))

    assert fund == aplos.models.Fund(**FUND)
    headers = route.calls.last.request.headers
    assert headers["authorization"] == f"Bearer: {TOKEN}"
    assert headers["accept"] == "application/json"
    assert headers["user-agent"] == USER_AGENT
    assert "aplos-account-id" not in headers


def test_token_is_fetched_once_and_reused(
    api: Api, mock_api: respx.MockRouter, auth_route: respx.Route
) -> None:
    mock_api.get("funds/1").respond(json=envelope("fund", FUND))

    for _ in range(3):
        api(lambda c: c.funds.get(1))

    assert auth_route.call_count == 1


def test_token_is_refreshed_when_it_expires(
    api: Api, mock_api: respx.MockRouter, auth_route: respx.Route
) -> None:
    now = [0.0]
    api.client._tokens._clock = lambda: now[0]
    mock_api.get("funds/1").respond(json=envelope("fund", FUND))

    api(lambda c: c.funds.get(1))
    now[0] = 29 * 60 - 1  # just inside the refresh margin
    api(lambda c: c.funds.get(1))
    assert auth_route.call_count == 1
    now[0] = 29 * 60
    api(lambda c: c.funds.get(1))
    assert auth_route.call_count == 2


@pytest.mark.parametrize("code", [1002, 1003, 1004])
def test_rejected_token_is_refreshed_once(
    api: Api,
    mock_api: respx.MockRouter,
    auth_route: respx.Route,
    private_key: rsa.RSAPrivateKey,
    code: int,
) -> None:
    auth_route.side_effect = [
        httpx.Response(200, json=auth_body(private_key, "old-token")),
        httpx.Response(200, json=auth_body(private_key, "new-token")),
    ]
    route = mock_api.get("funds/1")
    route.side_effect = [
        httpx.Response(401, json=error_body(401, "Token expired.", code)),
        httpx.Response(200, json=envelope("fund", FUND)),
    ]

    api(lambda c: c.funds.get(1))

    assert [call.request.headers["authorization"] for call in route.calls] == [
        "Bearer: old-token",
        "Bearer: new-token",
    ]


def test_token_is_not_refreshed_twice_for_one_request(
    api: Api, mock_api: respx.MockRouter, auth_route: respx.Route
) -> None:
    route = mock_api.get("funds/1").respond(401, json=error_body(401, "Token expired.", 1004))

    with pytest.raises(aplos.AuthenticationError) as excinfo:
        api(lambda c: c.funds.get(1))

    assert excinfo.value.code is aplos.ErrorCode.EXPIRED_TOKEN
    assert route.call_count == 2
    assert auth_route.call_count == 2


def test_other_401s_do_not_refresh(
    api: Api, mock_api: respx.MockRouter, auth_route: respx.Route
) -> None:
    mock_api.get("funds/1").respond(401, json=error_body(401, "Client disabled.", 1001))

    with pytest.raises(aplos.AuthenticationError):
        api(lambda c: c.funds.get(1))

    assert auth_route.call_count == 1


def test_auth_endpoint_error_is_raised(api: Api, auth_route: respx.Route) -> None:
    auth_route.respond(401, json=error_body(401, "Client invalid.", 1005))

    with pytest.raises(aplos.AuthenticationError) as excinfo:
        api(lambda c: c.funds.get(1))

    assert excinfo.value.code is aplos.ErrorCode.CLIENT_INVALID


@pytest.mark.parametrize("data", [{}, {"token": ""}, {"token": 123}])
def test_auth_response_without_token(api: Api, auth_route: respx.Route, data: object) -> None:
    auth_route.respond(json={"status": 200, "data": data})

    with pytest.raises(aplos.APIResponseValidationError, match="no token"):
        api(lambda c: c.funds.get(1))


def test_token_that_cannot_be_decrypted(api: Api, auth_route: respx.Route) -> None:
    auth_route.respond(json={"status": 200, "data": {"token": "bm90IGVuY3J5cHRlZA=="}})

    with pytest.raises(aplos.TokenDecryptionError):
        api(lambda c: c.funds.get(1))


def test_account_id_header_and_with_options(
    api: Api, mock_api: respx.MockRouter, auth_route: respx.Route
) -> None:
    route = mock_api.get("funds/1").respond(json=envelope("fund", FUND))

    api(lambda c: c.with_options(account_id="org-42").funds.get(1))
    api(lambda c: c.funds.get(1))

    first, second = route.calls
    assert first.request.headers["aplos-account-id"] == "org-42"
    assert "aplos-account-id" not in second.request.headers
    assert auth_route.call_count == 1  # copies share the access token


def test_with_options_returns_independent_copy(client: aplos.Aplos) -> None:
    scoped = client.with_options(account_id="org-42", timeout=5, max_retries=0)

    assert (scoped.account_id, scoped.timeout, scoped.max_retries) == (
        "org-42",
        httpx.Timeout(5),
        0,
    )
    assert (client.account_id, client.max_retries) == (None, 2)
    assert scoped.funds._client is scoped
    assert scoped.with_options(account_id=None).account_id is None
    assert scoped.with_options(timeout=httpx.Timeout(1)).timeout == httpx.Timeout(1)

    with pytest.raises(ValueError, match="max_retries"):
        client.with_options(max_retries=-1)


def test_concurrent_async_requests_share_one_token_fetch(
    async_client: aplos.AsyncAplos, mock_api: respx.MockRouter, auth_route: respx.Route
) -> None:
    mock_api.get("funds/1").respond(json=envelope("fund", FUND))

    async def main() -> None:
        async with anyio.create_task_group() as tg:
            for _ in range(5):
                tg.start_soon(async_client.funds.get, 1)

    anyio.run(main)

    assert auth_route.call_count == 1


def test_concurrent_threads_share_one_token_fetch(
    client: aplos.Aplos, mock_api: respx.MockRouter, auth_route: respx.Route
) -> None:
    mock_api.get("funds/1").respond(json=envelope("fund", FUND))

    with ThreadPoolExecutor(max_workers=5) as pool:
        list(pool.map(lambda _: client.funds.get(1), range(10)))

    assert auth_route.call_count == 1


# --- Retries ------------------------------------------------------------------------------


@pytest.mark.parametrize("status", [429, 500, 502, 503, 504])
def test_get_is_retried_on_transient_errors(
    api: Api, mock_api: respx.MockRouter, sleeps: list[float], status: int
) -> None:
    route = mock_api.get("funds/1")
    route.side_effect = [httpx.Response(status), httpx.Response(200, json=envelope("fund", FUND))]

    api(lambda c: c.funds.get(1))

    assert route.call_count == 2
    assert len(sleeps) == 1


def test_retries_give_up_after_max_retries(
    api: Api, mock_api: respx.MockRouter, sleeps: list[float]
) -> None:
    route = mock_api.get("funds/1").respond(503)

    with pytest.raises(aplos.InternalServerError):
        api(lambda c: c.funds.get(1))

    assert route.call_count == 3
    assert len(sleeps) == 2
    assert sleeps[0] < sleeps[1]


def test_max_retries_zero_disables_retries(api: Api, mock_api: respx.MockRouter) -> None:
    route = mock_api.get("funds/1").respond(503)

    with pytest.raises(aplos.InternalServerError):
        api(lambda c: c.with_options(max_retries=0).funds.get(1))

    assert route.call_count == 1


def test_post_is_not_retried_on_server_error(api: Api, mock_api: respx.MockRouter) -> None:
    route = mock_api.post("transactions").respond(503)

    with pytest.raises(aplos.InternalServerError):
        api(lambda c: c.transactions.create(TRANSACTION_INPUT))

    assert route.call_count == 1


def test_post_is_retried_when_rate_limited_honoring_retry_after(
    api: Api, mock_api: respx.MockRouter, sleeps: list[float]
) -> None:
    route = mock_api.post("transactions")
    route.side_effect = [
        httpx.Response(429, headers={"Retry-After": "3"}),
        httpx.Response(200, json=envelope("transaction", {"id": 9})),
    ]

    transaction = api(lambda c: c.transactions.create(TRANSACTION_INPUT))

    assert transaction.id == 9
    assert sleeps == [3.0]


def test_connection_errors_are_retried(
    api: Api, mock_api: respx.MockRouter, sleeps: list[float]
) -> None:
    route = mock_api.get("funds/1")
    route.side_effect = [
        httpx.ConnectError("refused"),
        httpx.ReadTimeout("slow"),
        httpx.Response(200, json=envelope("fund", FUND)),
    ]

    api(lambda c: c.funds.get(1))

    assert route.call_count == 3
    assert len(sleeps) == 2


def test_persistent_connection_error(api: Api, mock_api: respx.MockRouter) -> None:
    mock_api.get("funds/1").mock(side_effect=httpx.ConnectError("refused"))

    with pytest.raises(aplos.APIConnectionError, match="refused") as excinfo:
        api(lambda c: c.funds.get(1))

    assert not isinstance(excinfo.value, aplos.APITimeoutError)
    assert isinstance(excinfo.value.__cause__, httpx.ConnectError)


def test_persistent_timeout(api: Api, mock_api: respx.MockRouter) -> None:
    mock_api.get("funds/1").mock(side_effect=httpx.ReadTimeout("slow"))

    with pytest.raises(aplos.APITimeoutError):
        api(lambda c: c.funds.get(1))


def test_post_is_retried_after_connect_error_but_not_read_timeout(
    api: Api, mock_api: respx.MockRouter
) -> None:
    route = mock_api.post("transactions")
    route.side_effect = [httpx.ConnectError("refused"), httpx.ReadTimeout("slow")]

    with pytest.raises(aplos.APITimeoutError):
        api(lambda c: c.transactions.create(TRANSACTION_INPUT))

    assert route.call_count == 2


# --- Responses ----------------------------------------------------------------------------


def test_error_status_raises_specific_error(api: Api, mock_api: respx.MockRouter) -> None:
    mock_api.get("funds/99").respond(404, json=error_body(404, "Not found.", 3001))

    with pytest.raises(aplos.NotFoundError) as excinfo:
        api(lambda c: c.funds.get(99))

    assert excinfo.value.code is aplos.ErrorCode.NOT_AVAILABLE


@pytest.mark.parametrize(
    ("response", "message"),
    [
        (httpx.Response(200, text="<html>maintenance</html>"), "Expected a JSON object"),
        (httpx.Response(200, json=[1, 2]), "Expected a JSON object"),
        (httpx.Response(200, json={"status": 200}), "no 'data' object"),
        (httpx.Response(200, json={"data": {}}), "no 'fund' object"),
        (httpx.Response(200, json=envelope("fund", {"name": "no id"})), "Unexpected Fund data"),
    ],
)
def test_unexpected_success_bodies(
    api: Api, mock_api: respx.MockRouter, response: httpx.Response, message: str
) -> None:
    mock_api.get("funds/1").mock(return_value=response)

    with pytest.raises(aplos.APIResponseValidationError, match=message) as excinfo:
        api(lambda c: c.funds.get(1))

    assert excinfo.value.response.status_code == 200


def test_empty_success_for_a_missing_record_raises_not_found(
    api: Api, mock_api: respx.MockRouter
) -> None:
    # What the live API returns for e.g. GET funds/<unknown id>.
    mock_api.get("funds/9").respond(
        json={"version": "v2_0_1", "status": 200, "meta": {"resource_count": 0}, "data": {}}
    )

    with pytest.raises(aplos.NotFoundError, match="No fund found"):
        api(lambda c: c.funds.get(9))


def test_amounts_are_parsed_as_exact_decimals(api: Api, mock_api: respx.MockRouter) -> None:
    mock_api.get("transactions/1").respond(
        content=b'{"data": {"transaction": {"id": 1, "amount": 12300.45}}}',
        headers={"Content-Type": "application/json"},
    )

    transaction = api(lambda c: c.transactions.get(1))

    assert str(transaction.amount) == "12300.45"


# --- Construction and lifecycle -----------------------------------------------------------


def _pem(key: rsa.RSAPrivateKey) -> str:
    return key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()


@pytest.mark.parametrize("client_class", [aplos.Aplos, aplos.AsyncAplos])
def test_configuration_from_environment(
    monkeypatch: pytest.MonkeyPatch,
    private_key: rsa.RSAPrivateKey,
    client_class: type[aplos.Aplos | aplos.AsyncAplos],
) -> None:
    monkeypatch.setenv("APLOS_CLIENT_ID", "env-client")
    monkeypatch.setenv("APLOS_PRIVATE_KEY", _pem(private_key))
    monkeypatch.setenv("APLOS_BASE_URL", "https://sandbox.example/api")

    client = client_class()

    assert client.client_id == "env-client"
    assert str(client.base_url) == "https://sandbox.example/api/"
    assert client._private_key.private_numbers() == private_key.private_numbers()


def test_private_key_path(tmp_path: Path, private_key: rsa.RSAPrivateKey) -> None:
    key_file = tmp_path / "aplos.key"
    key_file.write_text(_pem(private_key))

    with aplos.Aplos(client_id=CLIENT_ID, private_key_path=key_file) as client:
        assert client._private_key.private_numbers() == private_key.private_numbers()


def test_private_key_path_from_environment(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, private_key: rsa.RSAPrivateKey
) -> None:
    key_file = tmp_path / "aplos.key"
    key_file.write_text(_pem(private_key))
    monkeypatch.setenv("APLOS_PRIVATE_KEY_PATH", str(key_file))

    with aplos.Aplos(client_id=CLIENT_ID) as client:
        assert client._private_key.private_numbers() == private_key.private_numbers()


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"private_key": "x"}, "client ID is required"),
        ({"client_id": CLIENT_ID}, "private key is required"),
        (
            {"client_id": CLIENT_ID, "private_key": "x", "private_key_path": "x"},
            "not both",
        ),
        ({"client_id": CLIENT_ID, "private_key": "x", "max_retries": -1}, "max_retries"),
    ],
)
def test_invalid_configuration(kwargs: dict[str, object], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        aplos.Aplos(**kwargs)  # type: ignore[arg-type]


def test_defaults_and_repr(private_key: rsa.RSAPrivateKey) -> None:
    with aplos.Aplos(client_id=CLIENT_ID, private_key=private_key, timeout=12) as client:
        assert str(client.base_url) == BASE_URL
        assert client.timeout == httpx.Timeout(12)
        assert client.max_retries == 2
        assert repr(client) == f"Aplos(client_id={CLIENT_ID!r})"
        assert repr(client.with_options(account_id="org")) == (
            f"Aplos(client_id={CLIENT_ID!r}, account_id='org')"
        )


def test_close_only_closes_owned_http_client(private_key: rsa.RSAPrivateKey) -> None:
    owned = aplos.Aplos(client_id=CLIENT_ID, private_key=private_key)
    owned.with_options(account_id="org").close()
    assert not owned._http.is_closed
    owned.close()
    assert owned._http.is_closed

    http = httpx.Client()
    with aplos.Aplos(client_id=CLIENT_ID, private_key=private_key, http_client=http):
        pass
    assert not http.is_closed
    http.close()


def test_async_close_only_closes_owned_http_client(private_key: rsa.RSAPrivateKey) -> None:
    async def main() -> None:
        async with aplos.AsyncAplos(client_id=CLIENT_ID, private_key=private_key) as owned:
            await owned.with_options(account_id="org").aclose()
            assert not owned._http.is_closed
        assert owned._http.is_closed

        http = httpx.AsyncClient()
        async with aplos.AsyncAplos(client_id=CLIENT_ID, private_key=private_key, http_client=http):
            pass
        assert not http.is_closed
        await http.aclose()

    anyio.run(main)


def test_custom_http_client_is_used(
    private_key: rsa.RSAPrivateKey, mock_api: respx.MockRouter, auth_route: respx.Route
) -> None:
    route = mock_api.get("funds/1").respond(json=envelope("fund", FUND))
    http = httpx.Client(headers={"X-Custom": "yes"})

    with aplos.Aplos(client_id=CLIENT_ID, private_key=private_key, http_client=http) as client:
        client.funds.get(1)

    assert route.calls.last.request.headers["x-custom"] == "yes"
    http.close()


def test_client_id_is_escaped_in_auth_path(
    private_key: rsa.RSAPrivateKey, mock_api: respx.MockRouter
) -> None:
    auth = mock_api.get("auth/a%2Fb").respond(json=auth_body(private_key))
    mock_api.get("funds/1").respond(json=envelope("fund", FUND))

    with aplos.Aplos(client_id="a/b", private_key=private_key) as client:
        client.funds.get(1)

    assert auth.called


def test_request_body_is_json(api: Api, mock_api: respx.MockRouter) -> None:
    route = mock_api.post("transactions").respond(json=envelope("transaction", {"id": 1}))

    api(lambda c: c.transactions.create(TRANSACTION_INPUT))

    request = route.calls.last.request
    assert request.headers["content-type"] == "application/json"
    assert json.loads(request.content)["date"] == "2015-06-01"


def test_encrypt_helper_matches_auth_body(private_key: rsa.RSAPrivateKey) -> None:
    # Guard the fixtures themselves: a token encrypted for the test key decrypts to TOKEN.
    from aplos._auth import decrypt_token

    assert decrypt_token(encrypt_token(private_key), private_key) == TOKEN


# --- Review follow-ups --------------------------------------------------------------------


def test_implausible_expiry_does_not_cause_an_auth_call_per_request(
    api: Api, mock_api: respx.MockRouter, auth_route: respx.Route, private_key: rsa.RSAPrivateKey
) -> None:
    body = auth_body(private_key)
    body["data"]["expires"] = "2015-01-01T00:00:00.000+0000"
    auth_route.respond(json=body, headers={"Date": "Fri, 01 Jan 2016 06:00:00 GMT"})
    mock_api.get("funds/1").respond(json=envelope("fund", FUND))

    for _ in range(5):
        api(lambda c: c.funds.get(1))

    assert auth_route.call_count == 1


@pytest.mark.parametrize(
    ("path", "call"),
    [
        ("payables/2/pay", lambda c: c.payables.pay(2, paid_date=date(2015, 1, 1), cash_account=1)),
        (
            "receivables/2/receive",
            lambda c: c.receivables.receive(2, received_date=date(2015, 1, 1), cash_account=1),
        ),
    ],
)
def test_payment_actions_are_not_retried_after_server_errors(
    api: Api, mock_api: respx.MockRouter, path: str, call: Callable[[Any], Any]
) -> None:
    # The payment may already be recorded; retrying could record it twice.
    route = mock_api.put(path)
    route.side_effect = [httpx.Response(503), httpx.ReadTimeout("slow")]

    with pytest.raises(aplos.InternalServerError):
        api(call)
    with pytest.raises(aplos.APITimeoutError):
        api(call)

    assert route.call_count == 2


def test_token_refresh_resends_the_same_request_without_using_a_retry(
    api: Api, mock_api: respx.MockRouter, sleeps: list[float]
) -> None:
    route = mock_api.post("transactions")
    route.side_effect = [
        httpx.Response(401, json=error_body(401, "Token expired.", 1004)),
        httpx.Response(429),
        httpx.Response(429),
        httpx.Response(200, json=envelope("transaction", {"id": 9})),
    ]

    api(lambda c: c.transactions.create(TRANSACTION_INPUT))

    first, *rest = route.calls
    assert all(call.request.content == first.request.content for call in rest)
    assert len(sleeps) == 2  # both retries still available after the refresh


def test_failed_token_fetch_does_not_poison_later_requests(
    api: Api, mock_api: respx.MockRouter, auth_route: respx.Route, private_key: rsa.RSAPrivateKey
) -> None:
    auth_route.side_effect = [
        httpx.Response(401, json=error_body(401, "Client disabled.", 1001)),
        httpx.Response(200, json=auth_body(private_key)),
    ]
    mock_api.get("funds/1").respond(json=envelope("fund", FUND))

    with pytest.raises(aplos.AuthenticationError):
        api(lambda c: c.funds.get(1))
    assert api(lambda c: c.funds.get(1)).id == 1  # the lock was released and nothing cached
