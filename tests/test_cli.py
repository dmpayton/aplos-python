from __future__ import annotations

import json
import os
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

import aplos
from aplos import _cli
from tests.conftest import CLIENT_ID, envelope, error_body

if TYPE_CHECKING:
    import respx
    from cryptography.hazmat.primitives.asymmetric import rsa

FUND = {"id": 1, "name": "General Fund"}


@pytest.fixture(autouse=True)
def cli_env(
    monkeypatch: pytest.MonkeyPatch, private_key: rsa.RSAPrivateKey, auth_route: respx.Route
) -> None:
    pem = private_key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    monkeypatch.setenv("APLOS_CLIENT_ID", CLIENT_ID)
    monkeypatch.setenv("APLOS_PRIVATE_KEY", pem.decode())


def run(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, str, str]:
    code = _cli.main(list(argv))
    out, err = capsys.readouterr()
    return code, out, err


def test_list_prints_json_lines(
    capsys: pytest.CaptureFixture[str], mock_api: respx.MockRouter
) -> None:
    mock_api.get("funds").respond(
        json=envelope("funds", [FUND, {"id": 2, "name": "Building", "extra": [1, None]}])
    )

    code, out, err = run(capsys, "funds", "list")

    assert (code, err) == (0, "")
    lines = out.splitlines()
    assert lines[0] == '{"id":1,"name":"General Fund"}'
    assert json.loads(lines[1]) == {"id": 2, "name": "Building", "extra": [1, None]}


def test_limit_stops_before_fetching_next_page(
    capsys: pytest.CaptureFixture[str], mock_api: respx.MockRouter
) -> None:
    page1 = mock_api.get("funds", params={"page_num": "1"}).respond(
        json=envelope("funds", [FUND, {"id": 2, "name": "B"}], next_page=True)
    )
    page2 = mock_api.get("funds", params={"page_num": "2"}).respond(
        json=envelope("funds", [{"id": 3, "name": "C"}])
    )

    code, out, _ = run(capsys, "funds", "list", "--limit", "2")

    assert code == 0
    assert len(out.splitlines()) == 2
    assert page1.called
    assert not page2.called


def test_page_size_is_sent(capsys: pytest.CaptureFixture[str], mock_api: respx.MockRouter) -> None:
    route = mock_api.get("funds").respond(json=envelope("funds", []))

    code, out, _ = run(capsys, "funds", "list", "--page-size", "50")

    assert (code, out) == (0, "")
    assert route.calls.last.request.url.params["page_size"] == "50"


def test_transaction_filters_become_query_params(
    capsys: pytest.CaptureFixture[str], mock_api: respx.MockRouter
) -> None:
    route = mock_api.get("transactions").respond(json=envelope("transactions", []))

    code, _, _ = run(
        capsys,
        "transactions",
        "list",
        "--start-date",
        "2026-01-01",
        "--end-date",
        "2026-01-31",
        "--amount",
        "12.50",
        "--fund-id",
        "3",
        "--contact-name",
        "Smith",
        "--reconciled",
        "--updated-since",
        "2026-01-01T00:00:00+00:00",
    )

    assert code == 0
    params = route.calls.last.request.url.params
    assert params["f_rangestart"] == "2026-01-01"
    assert params["f_rangeend"] == "2026-01-31"
    assert params["f_fund"] == "3"
    assert params["f_contactname"] == "Smith"
    assert params["f_reconciled"] == "y"
    assert Decimal(params["f_amount"]) == Decimal("12.5")
    assert "2026-01-01" in params["f_lastupdated"]


def test_no_reconciled_flag(capsys: pytest.CaptureFixture[str], mock_api: respx.MockRouter) -> None:
    route = mock_api.get("transactions").respond(json=envelope("transactions", []))

    run(capsys, "transactions", "list", "--no-reconciled")

    assert route.calls.last.request.url.params["f_reconciled"] == "n"


def test_contact_filters_become_query_params(
    capsys: pytest.CaptureFixture[str], mock_api: respx.MockRouter
) -> None:
    route = mock_api.get("contacts").respond(json=envelope("contacts", []))

    code, _, _ = run(
        capsys, "contacts", "list", "--name", "Ann", "--contact-type", "company", "--email", "a@b.c"
    )

    assert code == 0
    params = route.calls.last.request.url.params
    assert params["f_name"] == "Ann"
    assert params["f_email"] == "a@b.c"
    assert params["f_type"] == "company"


def test_get_prints_indented_json(
    capsys: pytest.CaptureFixture[str], mock_api: respx.MockRouter
) -> None:
    mock_api.get("funds/1").respond(json=envelope("fund", FUND))

    code, out, _ = run(capsys, "funds", "get", "1")

    assert code == 0
    assert out == json.dumps(FUND, indent=2) + "\n"


def test_get_all_tags(capsys: pytest.CaptureFixture[str], mock_api: respx.MockRouter) -> None:
    route = mock_api.get("transactions/9").respond(
        json=envelope("transaction", {"id": 9, "date": "2026-01-01", "lines": []})
    )

    code, _, _ = run(capsys, "transactions", "get", "9", "--all-tags")

    assert code == 0
    assert route.calls.last.request.url.params["allTags"] == "y"


def test_money_is_lossless(capsys: pytest.CaptureFixture[str], mock_api: respx.MockRouter) -> None:
    mock_api.get("transactions/9").respond(
        content=(
            '{"version":"v2_0_0","status":200,"meta":{"resource_count":1},'
            '"data":{"transaction":{"id":9,"date":"2026-01-01","amount":1234.56,'
            '"lines":[{"id":1,"amount":10.10},{"id":2,"amount":-7}]}}}'
        )
    )

    _, out, _ = run(capsys, "transactions", "get", "9")

    # Numbers, not strings, and no float noise.
    assert '"amount": 1234.56' in out
    assert '"amount": 10.1\n' in out
    assert '"amount": -7\n' in out
    assert '"' + "1234.56" + '"' not in out


def test_undocumented_numeric_fields_are_json_numbers(
    capsys: pytest.CaptureFixture[str], mock_api: respx.MockRouter
) -> None:
    mock_api.get("funds").respond(
        content=(
            '{"version":"v2_0_0","status":200,"meta":{"resource_count":1},"data":{"funds":'
            '[{"id":1,"name":"A","rate":0.075,"whole":5.0,"precise":0.1234567890123456789,'
            '"huge":123456789012345678901234567890.5,"nested":{"v":[2.50]}}]}}'
        )
    )

    _, out, _ = run(capsys, "funds", "list")

    # Compare the text: json.loads would hide a number that was printed as a string.
    assert (
        out == '{"id":1,"name":"A","rate":0.075,"whole":5,"precise":0.1234567890123456789,'
        '"huge":123456789012345678901234567890.5,"nested":{"v":[2.5]}}\n'
    )
    assert json.loads(out, parse_float=Decimal)["precise"] == Decimal("0.1234567890123456789")


def test_dates_are_iso_strings(
    capsys: pytest.CaptureFixture[str], mock_api: respx.MockRouter
) -> None:
    mock_api.get("transactions/9").respond(
        json=envelope(
            "transaction",
            {"id": 9, "date": "2026-01-01", "created": "2026-01-02T03:04:05+00:00", "lines": []},
        )
    )

    _, out, _ = run(capsys, "transactions", "get", "9")

    assert json.loads(out)["date"] == "2026-01-01"
    assert json.loads(out)["created"] == "2026-01-02T03:04:05+00:00"


@pytest.mark.parametrize(
    ("value", "text"),
    [
        (Decimal("1000"), "1000"),
        (Decimal("1E+3"), "1000"),
        (Decimal("100"), "100"),
        (Decimal("0"), "0"),
        (Decimal("-0.50"), "-0.5"),
        (Decimal("10.10"), "10.1"),
    ],
)
def test_decimals_print_as_plain_numbers(value: Decimal, text: str) -> None:
    assert _cli._to_json({"v": value}) == f'{{"v": {text}}}'


def test_huge_exponent_decimal_prints_exact_digits() -> None:
    # int(Decimal("1E+5000")) would exceed Python's 4300-digit string limit.
    assert _cli._to_json({"v": Decimal("1E+5000")}) == '{"v": 1' + "0" * 5000 + "}"


def test_non_finite_and_unknown_values() -> None:
    assert _cli._to_json({"v": Decimal("NaN")}) == '{"v": "NaN"}'
    with pytest.raises(TypeError, match="not JSON serializable"):
        _cli._to_json({"v": object()})


def test_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        _cli.main(["--version"])

    assert exc.value.code == 0
    assert capsys.readouterr().out == f"aplos {aplos.__version__}\n"


def test_api_error_exits_1(capsys: pytest.CaptureFixture[str], mock_api: respx.MockRouter) -> None:
    mock_api.get("funds/1").respond(404, json=error_body(404, "No such fund", 4040))

    code, out, err = run(capsys, "funds", "get", "1")

    assert code == 1
    assert out == ""
    assert err.startswith("aplos: error: ")
    assert "No such fund" in err


def test_missing_credentials_exits_1(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("APLOS_CLIENT_ID")

    code, out, err = run(capsys, "funds", "list")

    assert code == 1
    assert out == ""
    assert "APLOS_CLIENT_ID" in err
    assert "APLOS_PRIVATE_KEY_PATH" in err


def test_unreadable_key_file_exits_1(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    monkeypatch.delenv("APLOS_PRIVATE_KEY")
    monkeypatch.setenv("APLOS_PRIVATE_KEY_PATH", str(tmp_path / "missing.key"))

    code, _, err = run(capsys, "funds", "list")

    assert code == 1
    assert err.startswith("aplos: error: ")


def test_non_rsa_key_exits_1(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    ec_key = ec.generate_private_key(ec.SECP256R1())
    pem = ec_key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    monkeypatch.setenv("APLOS_PRIVATE_KEY", pem.decode())

    code, out, err = run(capsys, "funds", "list")

    assert (code, out) == (1, "")
    assert "must be an RSA key" in err
    assert "Traceback" not in err


def test_keyboard_interrupt_exits_130(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def interrupt(*_: Any, **__: Any) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(_cli, "_run", interrupt)

    assert run(capsys, "funds", "list") == (130, "", "")


def test_broken_pipe_exits_quietly(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, mock_api: respx.MockRouter
) -> None:
    mock_api.get("funds").respond(json=envelope("funds", [FUND]))

    def broken_print(*_: Any, **__: Any) -> None:
        raise BrokenPipeError

    monkeypatch.setattr("builtins.print", broken_print)

    assert _cli.main(["funds", "list"]) == 0
    assert capsys.readouterr() == ("", "")


def test_silencing_stdout_does_not_leak_a_descriptor(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    opened: list[int] = []
    real_open = os.open

    def recording_open(*args: Any, **kwargs: Any) -> int:
        fd = real_open(*args, **kwargs)
        opened.append(fd)
        return fd

    with (tmp_path / "out.txt").open("w") as fake_stdout:
        monkeypatch.setattr("sys.stdout", fake_stdout)
        monkeypatch.setattr(os, "open", recording_open)

        _cli._silence_stdout()

        monkeypatch.undo()
        assert len(opened) == 1
        with pytest.raises(OSError):  # noqa: PT011 - EBADF: the devnull descriptor was closed
            os.fstat(opened[0])
        assert os.fstat(fake_stdout.fileno()).st_rdev == Path(os.devnull).stat().st_rdev


def test_every_cli_command_only_reads(
    capsys: pytest.CaptureFixture[str], mock_api: respx.MockRouter, auth_route: respx.Route
) -> None:
    mock_api.get(url__regex=r".*").respond(json={"version": "v2_0_0", "status": 200, "data": {}})
    commands: list[tuple[str, ...]] = []
    for resource in _cli._RESOURCES:
        commands.append((resource.command, "list"))
        if resource.gettable:
            extra = ("--all-tags",) if resource.has_all_tags else ()
            commands.append((resource.command, "get", "1", *extra))
    for argv in commands:
        run(capsys, *argv)

    api_calls = [c.request for c in mock_api.calls if "/auth/" not in str(c.request.url)]
    assert len(api_calls) >= len(commands)
    methods = {request.method for request in api_calls}
    assert methods == {"GET"}


@pytest.mark.parametrize(
    "argv",
    [
        ["transactions", "list", "--start-date", "yesterday"],
        ["transactions", "list", "--updated-since", "2026-01-01T00:00:00"],
        ["transactions", "list", "--updated-since", "nonsense"],
        ["transactions", "list", "--amount", "abc"],
        ["transactions", "list", "--amount", "NaN"],
        ["funds", "list", "--limit", "0"],
        ["funds", "list", "--limit", "x"],
        ["funds", "get", "abc"],
        ["accounts", "list", "--category", "bogus"],
        ["tax-tags", "get", "1"],
        ["funds"],
        [],
    ],
)
def test_bad_arguments_are_rejected(argv: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        _cli.main(argv)

    assert exc.value.code == 2
    assert capsys.readouterr().out == ""


# One (list path, get path, envelope key) per resource: proves every command is wired up.
WIRING = [
    ("accounts", "accounts", "account", {"account_number": 1000, "name": "Cash"}),
    ("contacts", "contacts", "contact", {"id": 1, "type": "company", "company_name": "Acme"}),
    ("contributions", "contributions", "contribution", {"id": 1}),
    ("funds", "funds", "fund", FUND),
    (
        "individual-contributions",
        "individual_contributions",
        "contribution",
        {"id": 1},
    ),
    ("payables", "payables", "payable", {"id": 1}),
    ("purposes", "purposes", "purpose", {"id": 1, "name": "Gala"}),
    ("receivables", "receivables", "receivable", {"id": 1}),
    ("tags", "tags", "tagcategory", {"id": 1, "name": "Cat"}),
    ("transactions", "transactions", "transaction", {"id": 1, "date": "2026-01-01"}),
]
LIST_KEYS = {
    "accounts": "accounts",
    "contacts": "contacts",
    "contributions": "contributions",
    "funds": "funds",
    "individual-contributions": "contributions",
    "payables": "payables",
    "purposes": "purposes",
    "receivables": "receivables",
    "tags": "tagcategories",
    "transactions": "transactions",
}


@pytest.mark.parametrize(("command", "path", "key", "record"), WIRING)
def test_every_resource_list_and_get(
    command: str,
    path: str,
    key: str,
    record: dict[str, Any],
    capsys: pytest.CaptureFixture[str],
    mock_api: respx.MockRouter,
) -> None:
    list_route = mock_api.get(path).respond(json=envelope(LIST_KEYS[command], [record]))
    get_id = record.get("id", record.get("account_number"))
    get_route = mock_api.get(f"{path}/{get_id}").respond(json=envelope(key, record))

    code, out, err = run(capsys, command, "list")
    assert (code, err) == (0, "")
    assert len(out.splitlines()) == 1
    assert list_route.called

    code, out, err = run(capsys, command, "get", str(get_id))
    assert (code, err) == (0, "")
    assert json.loads(out)
    assert get_route.called


def test_tax_tags_list(capsys: pytest.CaptureFixture[str], mock_api: respx.MockRouter) -> None:
    mock_api.get("taxtags").respond(
        json=envelope("tagcategories", [{"id": 1, "name": "990", "tax_tags": []}])
    )

    code, out, _ = run(capsys, "tax-tags", "list", "--name", "990")

    assert code == 0
    assert json.loads(out)["id"] == 1


def test_only_read_subcommands_exist() -> None:
    parser = _cli._build_parser()
    resources: Any = next(a for a in parser._actions if a.dest == "resource").choices
    assert resources
    for resource_parser in resources.values():
        actions: Any = next(a for a in resource_parser._actions if a.dest == "action").choices
        assert set(actions) <= {"list", "get"}
    assert {r.command for r in _cli._RESOURCES} == set(resources)


def test_module_entry_point(monkeypatch: pytest.MonkeyPatch) -> None:
    import runpy

    monkeypatch.setattr("sys.argv", ["aplos", "--version"])
    with pytest.raises(SystemExit) as exc:
        runpy.run_module("aplos", run_name="__main__")
    assert exc.value.code == 0


def test_importing_the_entry_point_module_does_not_run_the_cli(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import runpy

    monkeypatch.setattr("sys.argv", ["aplos", "--version"])
    runpy.run_module("aplos.__main__", run_name="not_main")  # must not raise SystemExit
