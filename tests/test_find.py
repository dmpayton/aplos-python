from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest

import aplos
from tests.conftest import envelope

if TYPE_CHECKING:
    import respx

    from tests.conftest import Api

# (resource attribute, route, response key, id field, id label function)
CASES = [
    pytest.param("accounts", "accounts", "accounts", "account_number", id="accounts"),
    pytest.param("funds", "funds", "funds", "id", id="funds"),
    pytest.param("purposes", "purposes", "purposes", "id", id="purposes"),
]


def record(id_field: str, id_: int, name: str | None) -> dict[str, Any]:
    return {id_field: id_, "name": name}


@pytest.mark.parametrize(("resource", "route", "key", "id_field"), CASES)
def test_find_picks_the_exact_match_among_substring_results(
    api: Api, mock_api: respx.MockRouter, resource: str, route: str, key: str, id_field: str
) -> None:
    called = mock_api.get(route).respond(
        json=envelope(
            key,
            [
                record(id_field, 1, "General Fund Reserve"),
                record(id_field, 2, "General"),
                record(id_field, 3, None),
            ],
        )
    )

    found = api(lambda c: getattr(c, resource).find("General"))

    assert getattr(found, id_field) == 2
    assert called.calls.last.request.url.params["f_name"] == "General"


@pytest.mark.parametrize(("resource", "route", "key", "id_field"), CASES)
def test_find_is_case_insensitive(
    api: Api, mock_api: respx.MockRouter, resource: str, route: str, key: str, id_field: str
) -> None:
    mock_api.get(route).respond(json=envelope(key, [record(id_field, 7, "Building Fund")]))

    assert getattr(api(lambda c: getattr(c, resource).find("BUILDING fund")), id_field) == 7


@pytest.mark.parametrize(("resource", "route", "key", "id_field"), CASES)
def test_find_without_a_match_raises(
    api: Api, mock_api: respx.MockRouter, resource: str, route: str, key: str, id_field: str
) -> None:
    mock_api.get(route).respond(json=envelope(key, [record(id_field, 1, "General Fund")]))

    with pytest.raises(aplos.NoMatchError, match="'General'"):
        api(lambda c: getattr(c, resource).find("General"))


@pytest.mark.parametrize(("resource", "route", "key", "id_field"), CASES)
def test_find_with_several_matches_raises_and_lists_them(
    api: Api, mock_api: respx.MockRouter, resource: str, route: str, key: str, id_field: str
) -> None:
    mock_api.get(route).respond(
        json=envelope(key, [record(id_field, 4, "General"), record(id_field, 9, "general")])
    )

    with pytest.raises(aplos.AmbiguousMatchError, match="4, 9") as excinfo:
        api(lambda c: getattr(c, resource).find("General"))

    assert [getattr(m, id_field) for m in excinfo.value.matches] == [4, 9]
    assert isinstance(excinfo.value, aplos.MatchError)
    assert isinstance(excinfo.value, LookupError)
    assert isinstance(excinfo.value, aplos.AplosError)


@pytest.mark.parametrize(("resource", "route", "key", "id_field"), CASES)
def test_find_strips_surrounding_whitespace(
    api: Api, mock_api: respx.MockRouter, resource: str, route: str, key: str, id_field: str
) -> None:
    called = mock_api.get(route).respond(json=envelope(key, [record(id_field, 5, "General Fund")]))

    found = api(lambda c: getattr(c, resource).find("  General Fund\t"))

    assert getattr(found, id_field) == 5
    assert called.calls.last.request.url.params["f_name"] == "General Fund"


@pytest.mark.parametrize(("resource", "route", "key", "id_field"), CASES[::2])
@pytest.mark.parametrize("sent", ["y", "n"])
def test_find_can_filter_by_enabled(
    api: Api,
    mock_api: respx.MockRouter,
    resource: str,
    route: str,
    key: str,
    id_field: str,
    sent: str,
) -> None:
    called = mock_api.get(route).respond(json=envelope(key, [record(id_field, 8, "Old")]))

    found = api(lambda c: getattr(c, resource).find("Old", enabled=sent == "y"))

    assert getattr(found, id_field) == 8
    assert called.calls.last.request.url.params["f_enabled"] == sent


@pytest.mark.parametrize(("resource", "route", "key", "id_field"), CASES)
def test_find_sends_no_enabled_filter_by_default(
    api: Api, mock_api: respx.MockRouter, resource: str, route: str, key: str, id_field: str
) -> None:
    called = mock_api.get(route).respond(json=envelope(key, [record(id_field, 8, "Old")]))

    api(lambda c: getattr(c, resource).find("Old"))

    assert "f_enabled" not in called.calls.last.request.url.params
