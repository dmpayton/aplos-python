from typing import Any

import httpx
import pytest

import aplos
from aplos._exceptions import error_from_response


def make_response(status: int, **kwargs: Any) -> httpx.Response:
    return httpx.Response(
        status, request=httpx.Request("GET", "https://app.aplos.com/hermes/api/v1/x"), **kwargs
    )


def aplos_error_body(status: int, message: str, code: int) -> dict[str, Any]:
    return {"version": "v2_0_0", "status": status, "exception": {"message": message, "code": code}}


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (400, aplos.APIStatusError),
        (401, aplos.AuthenticationError),
        (403, aplos.PermissionDeniedError),
        (404, aplos.NotFoundError),
        (405, aplos.APIStatusError),
        (422, aplos.UnprocessableEntityError),
        (429, aplos.RateLimitError),
        (500, aplos.InternalServerError),
        (503, aplos.InternalServerError),
    ],
)
def test_status_maps_to_most_specific_error(status: int, expected: type[Exception]) -> None:
    error = error_from_response(make_response(status, json={}))

    assert type(error) is expected
    assert isinstance(error, aplos.AplosError)
    assert error.status_code == status


def test_parses_documented_error_body() -> None:
    body = aplos_error_body(401, "Token could not be located.", 1002)
    error = error_from_response(make_response(401, json=body))

    assert error.message == "Token could not be located."
    assert error.code is aplos.ErrorCode.MISSING_TOKEN
    assert error.body == body
    assert str(error) == "401: Token could not be located. (code 1002)"


def test_preserves_undocumented_error_code_as_int() -> None:
    error = error_from_response(make_response(422, json=aplos_error_body(422, "Huh", 4999)))

    assert error.code == 4999
    assert not isinstance(error.code, aplos.ErrorCode)


@pytest.mark.parametrize(
    "response_kwargs",
    [
        {"text": "<html>Bad Gateway</html>"},
        {"content": b""},
        {"json": ["not", "a", "dict"]},
        {"json": {"exception": "not a dict"}},
        {"json": {"exception": {"code": "1002"}}},
        {"json": {"exception": {"code": True}}},
    ],
)
def test_tolerates_unexpected_bodies(response_kwargs: dict[str, Any]) -> None:
    error = error_from_response(make_response(502, **response_kwargs))

    assert isinstance(error, aplos.InternalServerError)
    assert error.message == "Bad Gateway"
    assert error.code is None
    assert str(error) == "502: Bad Gateway"


def test_non_json_body_is_kept_as_text() -> None:
    error = error_from_response(make_response(502, text="upstream down"))

    assert error.body == "upstream down"


def test_timeout_is_a_connection_error() -> None:
    assert issubclass(aplos.APITimeoutError, aplos.APIConnectionError)


def test_ambiguous_match_error_survives_pickle_and_copy() -> None:
    import copy
    import pickle

    original = aplos.AmbiguousMatchError("2 funds are named 'x'", matches=[1, 2])
    for clone in (pickle.loads(pickle.dumps(original)), copy.copy(original)):  # noqa: S301
        assert isinstance(clone, aplos.AmbiguousMatchError)
        assert (str(clone), clone.matches) == ("2 funds are named 'x'", [1, 2])


def test_ambiguous_match_error_matches_is_optional() -> None:
    assert aplos.AmbiguousMatchError("x").matches == []


NESTED = {
    "errors": {
        "account-0": [{"field": "account-0", "code": 4001, "message": "Field is required."}],
        "fund-0": [
            {"field": "fund-0", "code": 4000, "message": "Invalid."},
            {"field": "fund-0", "code": 4002, "message": "Bad format."},
        ],
    }
}


def test_nested_field_errors_provide_code_message_and_details() -> None:
    error = error_from_response(make_response(422, json=NESTED))

    assert isinstance(error, aplos.UnprocessableEntityError)
    assert error.code == aplos.ErrorCode.REQUIRED_DATA
    assert error.message == "account-0: Field is required.; fund-0: Invalid.; fund-0: Bad format."
    assert error.errors == NESTED["errors"]


def test_top_level_code_wins_over_nested_errors() -> None:
    body = {"exception": {"message": "Nope", "code": 3000}, **NESTED}
    error = error_from_response(make_response(422, json=body))

    assert error.code == aplos.ErrorCode.UNAUTHORIZED
    assert error.message == "Nope"
    assert error.errors == NESTED["errors"]


def test_nested_code_used_when_exception_has_a_message_but_no_code() -> None:
    body = {"exception": {"message": "Nope"}, **NESTED}
    error = error_from_response(make_response(422, json=body))

    assert error.code == aplos.ErrorCode.REQUIRED_DATA
    assert error.message == "Nope"


def test_errors_is_empty_by_default() -> None:
    assert error_from_response(make_response(404, json={"exception": {"code": 1}})).errors == {}


@pytest.mark.parametrize(
    ("errors", "code", "details"),
    [
        ("not a dict", None, {}),
        (["a"], None, {}),
        ({"f": "not a list"}, None, {}),
        ({"f": ["not a dict", 3]}, None, {}),
        (
            {"f": [{"code": "4001", "message": "m"}]},
            None,
            {"f": [{"code": "4001", "message": "m"}]},
        ),
        ({"f": [{"code": True}]}, None, {"f": [{"code": True}]}),
        ({"f": [{"code": 9999}]}, 9999, {"f": [{"code": 9999}]}),
        ({"f": [{"code": "x"}, {"code": 4001}]}, 4001, {"f": [{"code": "x"}, {"code": 4001}]}),
        ({"f": ["junk", {"code": 4002}]}, 4002, {"f": [{"code": 4002}]}),
    ],
)
def test_malformed_nested_errors_are_tolerated(
    errors: Any, code: int | None, details: dict[str, Any]
) -> None:
    error = error_from_response(make_response(422, json={"errors": errors}))

    assert error.code == code
    assert error.errors == details
    assert error.message  # never empty: falls back to the reason phrase or the field name


def test_nested_error_without_message_names_the_field() -> None:
    error = error_from_response(make_response(422, json={"errors": {"f": [{"code": 4001}]}}))

    assert error.message == "f"


@pytest.mark.parametrize(
    ("message", "expected"),
    [(404, "f: 404"), (["a", "b"], "f: ['a', 'b']"), (None, "f"), ("", "f")],
)
def test_nested_message_of_any_type_is_rendered(message: Any, expected: str) -> None:
    body = {"errors": {"f": [{"code": 4001, "message": message}]}}

    assert error_from_response(make_response(422, json=body)).message == expected
