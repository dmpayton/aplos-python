# aplos-python

Unofficial Python client for the Aplos Open API. Distribution name `aplos-python`, import name
`aplos`.

## API reference

There is no official spec. `docs/aplos-api/` mirrors the help-center articles (endpoints, params,
example payloads); `docs/aplos-api/examples/` has Aplos's own example clients. Treat these as the
source of truth. The folder is git-ignored (it's Aplos's copyrighted material and this repo is
public); create or refresh it with `uv run scripts/fetch_docs.py`. Base URL:
`https://app.aplos.com/hermes/api/v1/`.

API quirks the code relies on:
- Auth header is `Authorization: Bearer: <token>`, colon included, as in the docs and examples.
- Single-resource responses use a singular key (`data.payable`). The docs show contacts and tags
  returning a one-item list under the plural key instead; live contacts don't, but `Result.one`
  accepts both. (Tags are unverified live.)
- Missing records (verified live, 2026-10-21): accounts, funds, and purposes return an empty
  200 (`data: {}`, `meta.resource_count: 0`), which `Result.one` turns into `NotFoundError`.
  Contacts and transactions return a 500 with code 5000; that stays `InternalServerError`,
  since it can't be told apart from a real server failure.
- `links.next` paths omit `/hermes`, so pagination increments `page_num` rather than following them.
- Accounts, contacts, and funds writes are documented as "NOT AVAILABLE" (405); don't add them.
- An unauthorized partner verify is an HTTP 422 that still carries the result.
- Verified live on a trial account, 2026-12-18:
  - A second `pay`/`receive`, and deleting a paid payable or received receivable, are 405 with
    code 3001 (`NOT_AVAILABLE`). The delete succeeds once the payment transaction is deleted.
  - Deleting a contribution also deletes its deposit transaction.
  - 422 validation errors nest codes under `errors.<field>[]` (`{"field", "code", "message"}`)
    with no top-level `exception`; the client reads the first code and exposes them as `exc.errors`.
  - Optional nested summaries may come back as `{}` (e.g. a contribution's `expense_account`);
    response models read that as `None`.

## Layout

- `aplos/_client.py`: `Aplos` (sync) and `AsyncAplos`, including the request/retry/token-refresh
  loop. The two loops are intentionally parallel; change both together.
- `aplos/_base_client.py`: I/O-free shared code: config, request building, retry policy,
  response unwrapping (`Result`).
- `aplos/_auth.py`: key loading, token decryption, token cache.
- `aplos/models.py` (public): response models (allow extra fields) and `...Input`/`...Ref` request
  models (forbid extra fields). Money is `Money` (Decimal, sent as a JSON number).
- `aplos/_resources/`: one sync and one async class per resource, over `SyncResource`/`AsyncResource`.
- `aplos/_cli.py`: the `aplos` command (argparse, stdlib only). Read-only by design: only `list`
  and `get` subcommands. Never add commands that write.
- `aplos/testing.py` (public): `FakeAplos`, an in-memory fake API behind an `httpx.MockTransport`.
  When the API, its quirks, or a model changes, update the fake too, and keep its docstring's
  list of guessed and unmodelled behavior accurate.

## Design decisions

- Python 3.11+, flat layout (`aplos/` at the repo root), `uv_build` backend, `py.typed`.
  CI also runs the tests against the built wheel, to catch packaging mistakes.
- httpx for HTTP; both clients share auth, models, and errors.
- Pydantic v2 models for request and response data.
- `cryptography` for decrypting the auth token. Tokens last 30 minutes; cache and reuse them.
  Aplos may deactivate accounts that request tokens too often.
- Never retry a non-idempotent request unless it provably wasn't processed (429, connect
  failure): it could duplicate accounting records. POSTs are non-idempotent by default; action
  PUTs like `pay`/`receive` pass `idempotent=False`.
- Don't trust a server-reported token expiry under `MIN_TRUSTED_LIFETIME`: honoring a bogus one
  means an auth call per request.
- Every exception derives from `aplos.AplosError`. Don't name anything `ValidationError`, because
  it clashes with Pydantic's.
- Every ID interpolated into a URL path goes through `path_id()` (`aplos/_resources/_base.py`),
  which rejects anything that isn't an integer: a string like `"12/pay"` would hit another endpoint.
- Private modules are `_underscored`; the public API is re-exported from `aplos/__init__.py`.

## Workflow

- Live, read-only tests against the real API: `APLOS_CLIENT_ID=... APLOS_PRIVATE_KEY_PATH=~/.config/aplos/aplos.key
  uv run pytest -m live`. They're deselected by default, and report undocumented response fields.
- Live write tests (`tests/live_write/`) run against a separate free-trial Aplos account, never the
  real books: `APLOS_LIVE_WRITE=1 APLOS_TRIAL_CLIENT_ID=...
  APLOS_TRIAL_PRIVATE_KEY_PATH=~/.config/aplos/trial.key uv run pytest -m live_write` (without
  `APLOS_LIVE_WRITE=1` they skip). They use only the `APLOS_TRIAL_*` variables as credentials,
  refuse to run unless the account has a fund named exactly `aplos-python sandbox`, tag every record
  they create with `aplos-python live_write <run id>`, delete it afterwards, and sweep leftovers at
  the start and end of a run (anything that can't be deleted fails the run).
  Deselected by default, and `-m live` never selects them. They report the API behavior they
  observe and compare write responses with `FakeAplos`. Each run costs two auth calls, so don't
  run them in a loop.

- `uv run pytest --cov`, `uv run ruff check`, `uv run ruff format`, `uv run mypy` must all pass.
- Tests never hit the network; mock HTTP with respx.
- Resource and client tests use the `api` fixture (`tests/conftest.py`), which runs each test
  against both the sync and async client. Use it for anything with sync and async variants.
- Coverage must stay at or above 95% (branch coverage).
