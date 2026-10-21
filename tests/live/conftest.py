"""Opt-in tests against the real Aplos API. Read-only: they only send GET requests.

Run with::

    APLOS_CLIENT_ID=... APLOS_PRIVATE_KEY_PATH=~/.config/aplos/aplos.key uv run pytest -m live

They are deselected by default (see ``addopts`` in pyproject.toml), so CI never runs them.
"""

from __future__ import annotations

import os
from collections import defaultdict
from typing import TYPE_CHECKING

import pydantic
import pytest

import aplos

if TYPE_CHECKING:
    from collections.abc import Iterator

    from _pytest.terminal import TerminalReporter

#: Undocumented fields seen in responses, by model name. Reported at the end of the run.
UNKNOWN_FIELDS: defaultdict[str, set[str]] = defaultdict(set)


def record_unknown_fields(value: object) -> None:
    """Note any fields Aplos returned that a response model doesn't declare, recursively."""
    if isinstance(value, list):
        for item in value:
            record_unknown_fields(item)
    elif isinstance(value, pydantic.BaseModel):
        if value.model_extra:
            UNKNOWN_FIELDS[type(value).__name__].update(value.model_extra)
        for name in type(value).model_fields:
            record_unknown_fields(getattr(value, name))


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        if "tests/live/" in item.nodeid:
            item.add_marker(pytest.mark.live)


@pytest.fixture(autouse=True)
def _clean_env() -> None:
    """Override the unit tests' fixture: live tests need the real credentials."""


@pytest.fixture(scope="session")
def live_client() -> Iterator[aplos.Aplos]:
    if not os.environ.get("APLOS_CLIENT_ID") or not (
        os.environ.get("APLOS_PRIVATE_KEY") or os.environ.get("APLOS_PRIVATE_KEY_PATH")
    ):
        pytest.skip("Set APLOS_CLIENT_ID and APLOS_PRIVATE_KEY_PATH to run live tests.")
    # One client for the whole session, so the run makes a single auth call.
    with aplos.Aplos() as client:
        yield client


def pytest_terminal_summary(terminalreporter: TerminalReporter) -> None:
    if not UNKNOWN_FIELDS:
        return
    terminalreporter.section("Undocumented fields returned by Aplos")
    for model, fields in sorted(UNKNOWN_FIELDS.items()):
        terminalreporter.write_line(f"{model}: {', '.join(sorted(fields))}")
