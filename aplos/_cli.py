"""Read-only command-line interface: ``aplos <resource> list|get``.

Credentials come only from the environment variables the client already reads, so they never
end up in shell history. There are deliberately no commands that write to the books.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import itertools
import json
import os
import sys
import uuid
from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from aplos import Aplos, AplosError, __version__

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Sequence

_ACCOUNT_CATEGORIES = ("asset", "liability", "equity", "income", "expense")
_CONTACT_TYPES = ("individual", "company")


def _date(value: str) -> dt.date:
    try:
        return dt.date.fromisoformat(value)
    except ValueError:
        msg = f"invalid date {value!r}; use YYYY-MM-DD"
        raise argparse.ArgumentTypeError(msg) from None


def _aware_datetime(value: str) -> dt.datetime:
    try:
        parsed = dt.datetime.fromisoformat(value)
    except ValueError:
        msg = f"invalid datetime {value!r}; use ISO 8601, e.g. 2026-01-01T00:00:00+00:00"
        raise argparse.ArgumentTypeError(msg) from None
    if parsed.tzinfo is None:
        msg = f"datetime {value!r} needs a UTC offset, e.g. 2026-01-01T00:00:00+00:00 or ...Z"
        raise argparse.ArgumentTypeError(msg)
    return parsed


def _decimal(value: str) -> Decimal:
    try:
        number = Decimal(value)
    except ArithmeticError:
        number = Decimal("NaN")
    if not number.is_finite():
        msg = f"invalid amount {value!r}"
        raise argparse.ArgumentTypeError(msg)
    return number


def _positive_int(value: str) -> int:
    try:
        number = int(value)
    except ValueError:
        number = 0
    if number < 1:
        msg = f"{value!r} is not a positive integer"
        raise argparse.ArgumentTypeError(msg)
    return number


@dataclass(frozen=True)
class _Filter:
    """One ``--flag`` of a ``list`` command; ``name`` is the SDK keyword argument."""

    name: str
    type: Callable[[str], Any] = str
    choices: tuple[str, ...] | None = None
    boolean: bool = False
    help: str | None = None

    @property
    def flag(self) -> str:
        return "--" + self.name.replace("_", "-")


@dataclass(frozen=True)
class _Resource:
    attr: str  # attribute on the client
    list_filters: tuple[_Filter, ...] = ()
    gettable: bool = True
    has_all_tags: bool = False  # `get` accepts all_tags=

    @property
    def command(self) -> str:
        return self.attr.replace("_", "-")


def _text(name: str, help_: str | None = None) -> _Filter:
    return _Filter(name, help=help_)


_NAME = _text("name", "match any part of the name, case-insensitively")
_UPDATED_SINCE = _Filter(
    "updated_since", _aware_datetime, help="only records changed since this timezone-aware time"
)
_ACCOUNT_NUMBER = _Filter("account_number", int)
_AMOUNT = _Filter("amount", _decimal, help="total amount (always positive)")
_START = _Filter("start_date", _date, help="inclusive, YYYY-MM-DD")
_END = _Filter("end_date", _date, help="inclusive, YYYY-MM-DD")

_INVOICE_FILTERS = (
    _ACCOUNT_NUMBER,
    _AMOUNT,
    _Filter("contact_id", int),
    _text("contact_name"),
    _Filter("fund_id", int),
    _text("note"),
    _text("reference_number"),
    _START,
    _END,
)
_CONTRIBUTION_FILTERS = (
    _Filter("contact_id", int),
    _text("contact_name"),
    _START,
    _END,
    _UPDATED_SINCE,
)

_RESOURCES: tuple[_Resource, ...] = (
    _Resource(
        "accounts",
        (
            _Filter("category", choices=_ACCOUNT_CATEGORIES),
            _Filter("enabled", boolean=True),
            _NAME,
        ),
    ),
    _Resource(
        "contacts",
        (
            _text("email"),
            _NAME,
            _Filter("contact_type", choices=_CONTACT_TYPES),
            _UPDATED_SINCE,
        ),
    ),
    _Resource("contributions", _CONTRIBUTION_FILTERS),
    _Resource("funds", (_Filter("balance_account_number", int), _NAME)),
    _Resource("individual_contributions", _CONTRIBUTION_FILTERS),
    _Resource("payables", _INVOICE_FILTERS, has_all_tags=True),
    _Resource("purposes", (_Filter("enabled", boolean=True), _NAME)),
    _Resource("receivables", _INVOICE_FILTERS, has_all_tags=True),
    _Resource("tags", (_NAME,)),
    _Resource("tax_tags", (_NAME,), gettable=False),
    _Resource(
        "transactions",
        (
            _ACCOUNT_NUMBER,
            _AMOUNT,
            _Filter("contact_id", int),
            _text("contact_name"),
            _Filter("fund_id", int),
            _text("memo"),
            _text("note"),
            _START,
            _END,
            _Filter("reconciled", boolean=True),
            _text("tag_name"),
            _text("tax_tag_name"),
            _UPDATED_SINCE,
        ),
        has_all_tags=True,
    ),
)

_ENV_HINT = (
    "set APLOS_CLIENT_ID and either APLOS_PRIVATE_KEY or APLOS_PRIVATE_KEY_PATH "
    "(APLOS_BASE_URL is optional)"
)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="aplos",
        description=(
            "Read-only access to the Aplos API. Credentials are read from the environment: "
            + _ENV_HINT
            + "."
        ),
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    resources = parser.add_subparsers(dest="resource", metavar="RESOURCE", required=True)
    for resource in _RESOURCES:
        resource_parser = resources.add_parser(resource.command, help=f"read {resource.command}")
        actions = resource_parser.add_subparsers(dest="action", metavar="ACTION", required=True)

        list_parser = actions.add_parser(
            "list", help="print records as JSON Lines", description="Print records as JSON Lines."
        )
        for filter_ in resource.list_filters:
            _add_filter(list_parser, filter_)
        list_parser.add_argument(
            "--limit", type=_positive_int, metavar="N", help="stop after N records"
        )
        list_parser.add_argument(
            "--page-size", type=_positive_int, metavar="N", help="records fetched per request"
        )

        if resource.gettable:
            get_parser = actions.add_parser(
                "get", help="print one record as JSON", description="Print one record as JSON."
            )
            get_parser.add_argument("id", type=int)
            if resource.has_all_tags:
                get_parser.add_argument(
                    "--all-tags", action="store_true", help="include every tag, not just a subset"
                )
    return parser


def _add_filter(parser: argparse.ArgumentParser, filter_: _Filter) -> None:
    if filter_.boolean:
        parser.add_argument(
            filter_.flag, action=argparse.BooleanOptionalAction, default=None, help=filter_.help
        )
    else:
        parser.add_argument(
            filter_.flag,
            type=filter_.type,
            choices=filter_.choices,
            default=None,
            metavar=None if filter_.choices else filter_.name.upper(),
            help=filter_.help,
        )


def _dump(record: Any) -> dict[str, Any]:
    """The record as plain Python, with ``Decimal`` and dates left for :func:`_to_json`."""
    dumped: dict[str, Any] = record.model_dump(mode="python", exclude_none=True)
    return dumped


def _plain_digits(value: Decimal) -> str:
    """A finite decimal as plain digits without trailing fraction zeros, at full precision.

    ``Decimal.normalize`` would round to the context precision (28 digits), so strip the text.
    """
    digits = format(value, "f")
    return digits.rstrip("0").rstrip(".") if "." in digits else digits


def _to_json(value: Any, **kwargs: Any) -> str:
    """Serialize to JSON with every ``Decimal`` as a JSON number, never a string.

    Finite decimals are written as their exact digits, without trailing zeros (``10.10`` prints
    as ``10.1``, ``1E+3`` as ``1000``), so no precision is lost and the output is a plain
    number whatever the exponent.
    """
    token = uuid.uuid4().hex
    exact: dict[str, str] = {}

    def default(obj: Any) -> Any:
        if isinstance(obj, Decimal):
            if obj.is_finite():
                marker = f"{token}{len(exact)}"
                exact[marker] = _plain_digits(obj)
                return marker
            return str(obj)  # NaN and infinity have no JSON number form
        if isinstance(obj, dt.date):  # includes datetime
            return obj.isoformat()
        msg = f"Object of type {type(obj).__name__} is not JSON serializable"
        raise TypeError(msg)

    text = json.dumps(value, default=default, **kwargs)
    for marker, digits in exact.items():
        text = text.replace(f'"{marker}"', digits)
    return text


class _SetupError(Exception):
    pass


def _run(args: argparse.Namespace) -> None:
    resource = next(r for r in _RESOURCES if r.command == args.resource)
    try:
        client = Aplos()
    except (ValueError, TypeError, OSError) as error:
        # Missing client ID or key, an unreadable key file, or a key that isn't RSA.
        raise _SetupError(f"{error}\nhint: {_ENV_HINT}") from error
    with client:
        api = getattr(client, resource.attr)
        if args.action == "get":
            kwargs = {"all_tags": True} if resource.has_all_tags and args.all_tags else {}
            print(_to_json(_dump(api.get(args.id, **kwargs)), indent=2))
            return
        filters = {
            f.name: value
            for f in resource.list_filters
            if (value := getattr(args, f.name)) is not None
        }
        records: Iterable[Any] = api.list(page_size=args.page_size, **filters)
        if args.limit is not None:
            records = itertools.islice(records, args.limit)
        for record in records:
            print(_to_json(_dump(record), separators=(",", ":")), flush=True)


def _silence_stdout() -> None:
    """Point stdout at devnull so the interpreter's exit flush doesn't fail on a closed pipe."""
    with contextlib.suppress(OSError, ValueError):
        stdout_fd = sys.stdout.fileno()
        devnull = os.open(os.devnull, os.O_WRONLY)
        try:
            os.dup2(devnull, stdout_fd)
        finally:
            os.close(devnull)


def main(argv: Sequence[str] | None = None) -> int:
    """Run the CLI and return the process exit code."""
    args = _build_parser().parse_args(argv)
    try:
        _run(args)
    except AplosError as error:
        print(f"aplos: error: {error}", file=sys.stderr)
        return 1
    except _SetupError as error:
        print(f"aplos: error: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    except BrokenPipeError:
        _silence_stdout()
        return 0
    return 0
