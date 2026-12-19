# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/). Until 1.0, minor versions may include breaking changes.

## [0.1.0] - Unreleased

First release.

### Added

- `aplos.Aplos` (sync) and `aplos.AsyncAplos` (async) clients with the same API.
- Resources: accounts, contacts, funds, tags, tax tags (read-only); transactions, payables,
  receivables, contributions, individual contributions, purposes (full CRUD); `payables.pay`,
  `receivables.receive`, and `partners.verify`.
- Pydantic v2 models for every request and response. Money is `Decimal`, never `float`.
- Accounts, funds, and purposes in requests accept a plain number, a fetched model, or a
  `...Ref` (`LineInput(amount=..., account=1000, fund=1)`).
- Aplos public-key authentication, with the access token cached and refreshed before it expires.
- Fields only returned by `get` (transaction, payable, receivable, and contribution `lines`;
  contact `emails`, `phones`, `addresses`) are `None` in `list()` results, not an empty list,
  so "not loaded" can't be mistaken for "none".
- Lazy, automatic pagination for every `list()` method, with `.first()` and
  `.to_list(limit=...)`.
- `find(name)` on accounts, funds, and purposes, for an exact-name lookup.
- Transaction lines are checked to balance per fund before they're sent.
- Retries with exponential backoff for rate limits, server errors, and connection failures.
  Requests that record money (POSTs, `pay`, `receive`) are only retried when the server can't
  have processed them.
- A typed exception hierarchy under `aplos.AplosError`, with `aplos.ErrorCode` for Aplos's
  documented error codes.
- Configuration from `APLOS_CLIENT_ID`, `APLOS_PRIVATE_KEY`, and `APLOS_PRIVATE_KEY_PATH`.
- A read-only `aplos` command-line tool (`aplos <resource> list|get`), printing JSON.
- `aplos.testing.FakeAplos`, an in-memory fake of the API for testing code that uses this library.
- Response models read an empty `{}` for an optional nested account, fund, purpose, or contact
  (e.g. a contribution without an expense account) as `None`.
- Aplos validation errors that nest their details under `errors.<field>[]` take their `code`
  and message from those entries (a top-level `exception` wins when present), and expose the
  per-field details as `exc.errors`.
- `FakeAplos` refuses a second `pay`/`receive` and deleting a paid payable or received receivable
  (405, code 3001), and adds `"message": "posted: <id>"` to write responses, as Aplos does.

[0.1.0]: https://github.com/dmpayton/aplos-python/releases/tag/v0.1.0
