# aplos-python

[![CI](https://github.com/dmpayton/aplos-python/actions/workflows/ci.yml/badge.svg)](https://github.com/dmpayton/aplos-python/actions/workflows/ci.yml)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

An unofficial, typed Python client for the [Aplos](https://www.aplos.com) Open API, for both
sync and async code.

> **Status:** pre-alpha. Not affiliated with or endorsed by Aplos.

```console
pip install aplos-python
```

Until the first release is on PyPI, install from GitHub:
`pip install git+https://github.com/dmpayton/aplos-python`.

- Sync (`aplos.Aplos`) and async (`aplos.AsyncAplos`) clients with the same API
- Typed Pydantic models; money is `Decimal`, never `float`
- Handles Aplos's public-key auth for you, and caches the access token
- Automatic pagination, retries with backoff, and a typed exception hierarchy
- An `aplos` command for quick read-only lookups from the shell
- `aplos.testing.FakeAplos`, an in-memory fake API for testing your own code

## Quick start

An Aplos administrator can create an API client ID and download its private key from the API
settings page. The key file can be used exactly as downloaded.

```python
import aplos

with aplos.Aplos(
    client_id="your-client-id",
    private_key_path="~/.config/aplos/aplos.key",
) as client:
    for contact in client.contacts.list(name="smith"):
        print(contact.id, contact.firstname, contact.lastname)

    fund = client.funds.get(1)
```

Credentials can also come from the environment: `APLOS_CLIENT_ID`, and either
`APLOS_PRIVATE_KEY` (the key itself) or `APLOS_PRIVATE_KEY_PATH`.

```python
client = aplos.Aplos()  # reads the environment
```

**Keep the private key secret.** Aplos API clients have no scopes or read-only mode: the key and
client ID together can read and change every record the API exposes. Store the key outside your
project (for example `~/.config/aplos/`, readable only by you), never commit it, and if it leaks,
disable the client in Aplos's API settings and create a new one.

### Async

```python
async with aplos.AsyncAplos() as client:
    async for transaction in client.transactions.list(start_date=date(2025, 1, 1)):
        ...
    purpose = await client.purposes.get(1)
```

## Resources

| Attribute | Operations |
|---|---|
| `client.accounts` | `list`, `get` |
| `client.contacts` | `list`, `get` |
| `client.funds` | `list`, `get` |
| `client.tags` | `list`, `get` |
| `client.tax_tags` | `list` |
| `client.transactions` | `list`, `get`, `create`, `update`, `delete` |
| `client.payables` | `list`, `get`, `create`, `update`, `delete`, `pay` |
| `client.receivables` | `list`, `get`, `create`, `update`, `delete`, `receive` |
| `client.contributions` | `list`, `get`, `create`, `update`, `delete` |
| `client.individual_contributions` | `list`, `get`, `create`, `update`, `delete` |
| `client.purposes` | `list`, `get`, `create`, `update`, `delete` |
| `client.partners` | `verify` |

Aplos documents no create, update, or delete operations for accounts, contacts, or funds.

### Listing and filtering

`list()` methods take keyword filters and return a lazy iterator that fetches pages as you go:

```python
from datetime import UTC, date, datetime

recent = client.transactions.list(
    account_number=1000,
    start_date=date(2025, 1, 1),  # inclusive
    end_date=date(2025, 3, 31),  # inclusive
    updated_since=datetime(2025, 3, 1, tzinfo=UTC),  # must be timezone-aware
    reconciled=False,
)
for transaction in recent:
    print(transaction.date, transaction.amount)

first_ten = client.contacts.list().to_list(limit=10)
one = client.transactions.list(start_date=date(2025, 1, 1)).first()  # or None
```

Text filters match any part of the field, case-insensitively. The async paginator has the same
helpers: `await client.contacts.list().to_list(limit=10)`.

To get one account, fund, or purpose by its exact name (ignoring case), use `find()`:

```python
general = client.funds.find("General Fund")
checking = client.accounts.find("Checking", enabled=True)
```

`find()` raises `aplos.NoMatchError` if nothing has that name, and `aplos.AmbiguousMatchError`
(with the candidates in `.matches`) if more than one does. Both derive from `aplos.MatchError`.

### Creating and updating

Writes take an input model, or a plain dict that is validated against it before anything is
sent:

```python
from decimal import Decimal
from aplos.models import ContactInput, LineInput, TransactionInput

transaction = client.transactions.create(
    TransactionInput(
        date=date(2025, 6, 1),
        note="Grant received",
        contact=ContactInput(companyname="Example Foundation", type="company"),
        lines=[
            LineInput(amount=Decimal("500.00"), account=1000, fund=1),
            LineInput(amount=Decimal("-500.00"), account=4000, fund=1),
        ],
    )
)

client.payables.pay(42, paid_date=date(2025, 6, 15), cash_account=1000)
```

Accounts, funds, and purposes in a request can be given as a plain number (account number or
ID), as a fetched model (`client.funds.get(1)`), or as an explicit `AccountRef`, `FundRef`, or
`PurposeRef`. They're all sent the same way.

Transaction lines must balance (sum to zero) within each fund, and a transaction needs at least
two lines. This is checked before anything is sent, so a mistake raises Pydantic's
`ValidationError` instead of reaching Aplos.

`update()` replaces the whole record, lines included, as the API does.

Response models keep fields Aplos adds that this library doesn't know about yet (see
`model.model_extra`). Input models reject unknown fields, so typos fail fast.

### Multiple organizations (partners)

To act on behalf of a specific Aplos account, set `account_id`, or derive a scoped client that
shares the connection pool and access token:

```python
org = client.with_options(account_id="12345")
org.transactions.list()

client.partners.verify("12345").authorized  # True or False
```

## Errors

Every exception derives from `aplos.AplosError`:

```
AplosError
├── APIConnectionError          # no response (DNS, refused connection, ...)
│   └── APITimeoutError
├── APIStatusError              # error response; has .status_code, .code, .message, .response
│   ├── AuthenticationError         # 401
│   ├── PermissionDeniedError       # 403
│   ├── NotFoundError               # 404
│   ├── UnprocessableEntityError    # 422, e.g. a closed period
│   ├── RateLimitError              # 429
│   └── InternalServerError         # 5xx
├── APIResponseValidationError  # success response in an unexpected shape
├── MatchError                  # find() didn't match exactly one record
│   ├── NoMatchError
│   └── AmbiguousMatchError
└── TokenDecryptionError        # the private key doesn't match the client ID
```

`APIStatusError.code` is an `aplos.ErrorCode` for documented Aplos error codes:

```python
try:
    client.transactions.create(transaction)
except aplos.UnprocessableEntityError as e:
    if e.code is aplos.ErrorCode.CLOSED_PERIOD:
        ...
```

Invalid input raises Pydantic's `ValidationError` before any request is made.

Aplos isn't consistent about missing records. Accounts, funds, and purposes answer with an empty
success response, which this library raises as `NotFoundError`. Contacts and transactions
answer with a server error (500, code 5000), which surfaces as `InternalServerError`, because
it can't be told apart from a real failure.

## Command line

Installing the package adds an `aplos` command for quick lookups. It reads credentials from the
environment variables above, and it can only read: there are no commands that change data.

```console
aplos funds list
aplos transactions list --start-date 2025-01-01 --limit 20
aplos contacts list --name smith | jq .email
aplos transactions get 12345 --all-tags
```

`list` prints one JSON object per line; `get` prints one formatted JSON object. Run
`aplos <resource> list --help` to see its filters.

## Testing your code

`aplos.testing.FakeAplos` is an in-memory stand-in for the Aplos API. The real clients run
against it unchanged (auth, pagination, and errors included), so you don't have to mock HTTP:

```python
from decimal import Decimal
from aplos import models
from aplos.testing import FakeAplos


def test_records_grant():
    fake = FakeAplos()
    fake.add(models.Fund(id=1, name="General Fund"))
    fake.add(models.Account(account_number=1000, name="Checking"))
    fake.add(models.Account(account_number=4000, name="Grants"))

    with fake.client() as client:  # or fake.async_client()
        record_grant(client, Decimal("500.00"))  # your code

    [transaction] = fake.all(models.Transaction)
    assert transaction.amount == Decimal("500.00")
```

It reproduces Aplos's documented behavior, including its quirks for missing records. Writes that
refer to an account, fund, purpose, or contact you haven't added are rejected, to catch typos
in IDs; pass `FakeAplos(strict_refs=False)` to allow them. Filters the fake doesn't
implement fail loudly instead of being ignored. Its module docstring lists what isn't modelled,
such as closed periods.

## Retries, timeouts, and tokens

- Rate-limited requests (429), server errors (500, 502, 503, 504), and connection failures are
  retried up to `max_retries` times (default 2), with exponential backoff and jitter. A
  `Retry-After` header is respected.
- Requests that create records or record payments (POSTs, `payables.pay`,
  `receivables.receive`) are only retried when the server can't have processed them: after a
  429, or a failure to connect.
- The default timeout is 30 seconds (10 to connect). Pass `timeout=` as seconds or an
  `httpx.Timeout`.
- The access token is cached and refreshed shortly before it expires, timed against the
  server's clock. If Aplos rejects a token as expired or revoked, the client gets a new one
  and retries once. Aplos may deactivate accounts that request tokens too often, so reuse one
  client instead of creating one per request.

To configure proxies, TLS, or other transport settings, pass your own `httpx.Client` (or
`httpx.AsyncClient`) as `http_client`. You remain responsible for closing it.

Logs go to the `aplos` logger: retries at `INFO`, requests at `DEBUG`.

## Development

```console
uv sync                  # create .venv with dev dependencies
uv run pytest --cov      # tests with coverage
uv run ruff check        # lint
uv run ruff format       # format
uv run mypy              # type-check (strict)
```

Tests never touch the network; HTTP is mocked with [respx](https://lundberg.github.io/respx/).

A separate, opt-in suite checks the library against the real API. It only reads data, and is
skipped unless you run it explicitly with your own credentials:

```console
APLOS_CLIENT_ID=... APLOS_PRIVATE_KEY_PATH=~/.config/aplos/aplos.key uv run pytest -m live
```

Aplos has no sandbox, so a second opt-in suite exercises the write endpoints against a separate
free-trial account. Give that account a fund named exactly `aplos-python sandbox` (the suite
refuses to run without it) and run it with the trial account's own credentials:

```console
APLOS_LIVE_WRITE=1 APLOS_TRIAL_CLIENT_ID=... APLOS_TRIAL_PRIVATE_KEY_PATH=~/.config/aplos/trial.key uv run pytest -m live_write
```

`APLOS_LIVE_WRITE=1` is required on top of the marker: without it the tests skip. The suite tags
everything it creates and deletes it afterwards, sweeping at the start and end of a run for
anything a crash or a failed test left behind. If a record still can't be deleted, it says so
loudly and the run exits non-zero, so check the trial account then. It never uses
`APLOS_CLIENT_ID` or the other non-trial variables as credentials (it only compares the client
IDs, to refuse a trial ID equal to the real one), so it can't touch your real books by accident.

Aplos documents the API only in its
[help center](https://help.aplos.com/hc/en-us/sections/34126779266957-Aplos-Open-API).
`uv run scripts/fetch_docs.py` downloads those articles and Aplos's example clients into
`docs/aplos-api/` (git-ignored) for local reference.

## Contributing

Bug reports and pull requests are welcome in
[GitHub issues](https://github.com/dmpayton/aplos-python/issues). Aplos's API is undocumented in
places, so reports of responses that don't match the models are especially useful. See
[CHANGELOG.md](CHANGELOG.md) for what changed in each release.

## License

MIT. See [LICENSE](LICENSE).
