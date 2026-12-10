"""Docs examples parsed end to end into canonical rows (expected values derived by hand)."""

import json
from pathlib import Path

import bp_samples
import pytest
from bp_samples import write

from famfin.blueprints.canonical import mask, to_canonical, to_json
from famfin.blueprints.delimited import DelimitedParser
from famfin.blueprints.loader import BlueprintLoader
from famfin.blueprints.xml import XmlParser


def parse_csv(bdir: Path, toml: str, csv_text: str, encoding: str = "utf-8", name="t@1.toml"):
    bp_id = name.split("@")[0]
    write(bdir, name, toml)
    loader = BlueprintLoader([bdir], strict=True)
    bp = loader.newest(bp_id)
    sample = write(bdir.parent, "in.csv", csv_text, encoding)
    return DelimitedParser().parse(sample, bp)


def test_delimited_example_parses_to_canonical(bank_bp: Path, tmp_path: Path) -> None:
    bp = BlueprintLoader([bank_bp.parent]).newest("example-bank-csv")
    sample = write(tmp_path, "export.csv", bp_samples.BANK_CSV, "latin-1")
    result = DelimitedParser().parse(sample, bp)
    assert DelimitedParser().can_parse(bp) and not XmlParser().can_parse(bp)
    assert to_canonical(result) == {
        "accounts": [{"key": "acct-1", "identifier": "****123"}],
        "transactions": [
            {
                "account": "acct-1",
                "booking_date": "2024-03-01",
                "value_date": "2024-03-01",
                "amount": "-4.50",
                "currency": "CHF",
                "original_amount": None,
                "original_currency": None,
                "description": "Kiosk",
                "counterparty": None,
                "reference": None,
            },
            {
                "account": "acct-1",
                "booking_date": "2024-03-01",
                "value_date": "2024-03-01",
                "amount": "-45.50",
                "currency": "CHF",
                "original_amount": None,
                "original_currency": None,
                "description": "Gro\u00dfmarkt M\u00fcller",
                "counterparty": None,
                "reference": "R1",
            },
            {
                "account": "acct-1",
                "booking_date": "2024-03-04",
                "value_date": "2024-03-04",
                "amount": "3000.00",
                "currency": "CHF",
                "original_amount": None,
                "original_currency": None,
                "description": "Salary",
                "counterparty": None,
                "reference": "R2",
            },
        ],
        "balances": [
            {"account": "acct-1", "as_of": "2024-03-01", "balance": "1950.00", "currency": "CHF"},
            {"account": "acct-1", "as_of": "2024-03-04", "balance": "4950.00", "currency": "CHF"},
        ],
        "positions": [],
        "warnings": [],
    }
    # Records carry the per-file key and empty ids; the raw identifier is only in the map.
    assert result.account_identifiers == {"acct-1": "CH00 0000 0123"}
    assert result.account_aliases == {}
    assert all(t.id == "" and t.fingerprint == "" and t.batch_id == "" for t in result.transactions)
    text = to_json(result)
    assert "0000 0123" not in text and json.loads(text)["accounts"][0]["identifier"] == "****123"


def test_xml_example_parses_multi_account_with_skipped_summary(
    broker_bp: Path, tmp_path: Path
) -> None:
    bp = BlueprintLoader([broker_bp.parent]).newest("example-broker-xml")
    sample = write(tmp_path, "report.xml", bp_samples.BROKER_XML)
    result = XmlParser().parse(sample, bp)
    assert result.account_identifiers == {"acct-1": "U1234567", "acct-2": "U7654321"}
    canon = to_canonical(result)
    assert canon["accounts"] == [
        {"key": "acct-1", "identifier": "****567"},
        {"key": "acct-2", "identifier": "****321"},
    ]
    pos = [
        tuple(
            p[k]
            for k in (
                "account",
                "as_of",
                "symbol",
                "isin",
                "asset_class",
                "currency",
                "quantity",
                "price",
                "market_value",
                "cost_basis",
            )
        )
        for p in canon["positions"]
    ]
    assert pos == [
        (
            "acct-1",
            "2024-03-29",
            "ABC",
            "XX0000000001",
            "STK",
            "USD",
            "10",
            "12.5",
            "125.0",
            "100.0",
        ),
        ("acct-1", "2024-03-29", "BND", None, "BOND", "EUR", "5.5", "100", "550", None),
        ("acct-2", "2024-03-29", "XYZ", None, "OTHER", "CHF", "2", "50", "100", "90"),
    ]
    assert canon["balances"] == [
        {"account": "acct-1", "as_of": "2024-03-29", "balance": "1000.25", "currency": "USD"},
        {"account": "acct-2", "as_of": "2024-03-29", "balance": "10", "currency": "CHF"},
    ]
    assert canon["transactions"] == []


def test_canonical_output_is_deterministic_regardless_of_row_order(
    bank_bp: Path, tmp_path: Path
) -> None:
    bp = BlueprintLoader([bank_bp.parent]).newest("example-bank-csv")
    lines = bp_samples.BANK_CSV.splitlines(keepends=True)
    shuffled = lines[0] + lines[3] + lines[1] + lines[2] + lines[4]
    a = DelimitedParser().parse(write(tmp_path, "a.csv", bp_samples.BANK_CSV, "latin-1"), bp)
    b = DelimitedParser().parse(write(tmp_path, "b.csv", shuffled, "latin-1"), bp)
    assert to_canonical(a)["transactions"] == to_canonical(b)["transactions"]
    assert to_json(a) == to_json(a)


def test_mask() -> None:
    assert mask("CH00 0000 0123") == "****123"
    assert mask("ab") == "****"


DELIM_BASE = """
[blueprint]
id = "t"
version = 1
kind = "delimited"
produces = ["transactions"]

[detect]
encoding = "utf-8"

[read]
{read}

[account]
{account}

[transactions.fields]
booking_date = {{ column = "D" }}
amount       = {{ column = "A", sign = "invert", replace = {{ "," = "." }} }}
currency     = {{ column = "C", default = "EUR" }}
description  = {{ column = "T", default = "n/a" }}
counterparty = {{ column = "P", optional = true }}
"""


def test_delimited_options_header_row_skips_footer_alias_sign_default(tmp_path: Path) -> None:
    toml = DELIM_BASE.format(
        read='delimiter = "\\t"\nheader_row = 2\nskip_rows_after_header = 1\n'
        'skip_footer_rows = 1\ndecimal_separator = "."',
        account='alias = "main"',
    )
    csv_text = (
        "junk line\n"
        "D\tA\tC\tT\tP\n"
        "-- units row --\t\t\t\t\n"
        "2024-01-05\t10,5\t\t\tBob\n"
        "2024-01-06\t-2\tUSD\tCoffee\t\n"
        "total\t8.5\t\t\t\n"
    )
    result = parse_csv(tmp_path, toml, csv_text)
    assert result.account_aliases == {"acct-1": "main"}
    assert result.account_identifiers == {}
    rows = [
        (str(t.booking_date), t.amount.amount, t.amount.currency, t.description, t.counterparty)
        for t in result.transactions
    ]
    from decimal import Decimal

    assert rows == [
        ("2024-01-05", Decimal("-10.5"), "EUR", "n/a", "Bob"),
        ("2024-01-06", Decimal("2"), "USD", "Coffee", None),
    ]


def test_delimited_balances_take_last_row_and_quoted_fields(tmp_path: Path) -> None:
    toml = """
[blueprint]
id = "t"
version = 1
kind = "delimited"
produces = ["balances"]
[detect]
[account]
column = "Acc"
[balances]
take = "last_row"
[balances.fields]
as_of = { column = "D" }
balance = { column = "B" }
currency = { value = "CHF" }
"""
    csv_text = 'Acc,D,B\n"A,1",2024-01-01,"1,000.50"\n"A,1",2024-01-02,2\n"B2",2024-01-01,3\n'
    result = parse_csv(
        tmp_path, toml.replace('column = "B" }', 'column = "B", replace = { "," = "" } }'), csv_text
    )
    assert result.account_identifiers == {"acct-1": "A,1", "acct-2": "B2"}
    out = [(b.account_id, str(b.as_of), str(b.balance.amount)) for b in result.balances]
    assert out == [("acct-1", "2024-01-02", "2"), ("acct-2", "2024-01-01", "3")]


def test_delimited_bom_and_missing_optional_column(tmp_path: Path) -> None:
    toml = DELIM_BASE.format(read="", account='alias = "x"').replace(
        "optional = true }", 'optional = true }\nreference = { column = "Nope", optional = true }'
    )
    result = parse_csv(tmp_path, toml, "\ufeffD,A,C,T,P\n2024-01-05,1,CHF,x,\n")
    assert result.transactions[0].reference is None
    assert result.transactions[0].amount.amount == -1


XML_BASE = """
[blueprint]
id = "t"
version = 1
kind = "xml"
produces = ["transactions"]
[detect]
root_element = "R"
[account]
alias = "a"
[transactions]
container = "Rows"
records = "Row"
skip_where = { path = "Skip", is_empty = false }
[transactions.container_fields]
booking_date = { attribute = "d" }
[transactions.fields]
amount = { path = "Amt", sign = "invert" }
currency = { value = "CHF" }
description = { path = "Desc", default = "none", optional = true }
"""


def parse_xml(tmp_path: Path, xml: str, toml: str = XML_BASE):
    write(tmp_path, "t@1.toml", toml)
    bp = BlueprintLoader([tmp_path]).newest("t")
    return XmlParser().parse(write(tmp_path, "in.xml", xml), bp)


def test_xml_path_mappings_skip_where_and_alias(tmp_path: Path) -> None:
    xml = (
        '<R><Rows d="2024-02-01">'
        "<Row><Amt>5.5</Amt><Desc>Hi</Desc></Row>"
        "<Row><Amt>1</Amt><Skip>x</Skip></Row>"
        "<Row><Amt>2</Amt></Row>"
        "</Rows></R>"
    )
    result = parse_xml(tmp_path, xml)
    assert [(str(t.amount.amount), t.description) for t in result.transactions] == [
        ("-5.5", "Hi"),
        ("-2", "none"),
    ]
    assert result.account_aliases == {"acct-1": "a"}


@pytest.mark.parametrize(
    ("xml", "needle"),
    [
        (
            "<R><Rows d='2024-02-01'><Row><Amt>SENTINEL</Amt></Row></Rows></R>",
            "[transactions] record 1: field amount",
        ),
        ("<R><Rows d='2024-02-01'><Row/></Rows></R>", "field amount: value is not present"),
        ("<R><Rows><Row><Amt>1</Amt></Row></Rows></R>", "field booking_date: value is not present"),
        ("<Other/>", "root element differs"),
        ("<R><Rows", "not well-formed"),
        ('<!DOCTYPE R [<!ENTITY e "SENTINEL">]><R>&e;</R>', "forbidden XML construct"),
    ],
)
def test_xml_errors_name_location_never_values(tmp_path: Path, xml: str, needle: str) -> None:
    with pytest.raises(ValueError, match="t@1") as err:
        parse_xml(tmp_path, xml)
    assert needle in str(err.value)
    assert "SENTINEL" not in str(err.value)


def test_xml_undecodable_and_missing_account_attribute(tmp_path: Path, broker_bp: Path) -> None:
    bp = BlueprintLoader([broker_bp.parent]).newest("example-broker-xml")
    bad = tmp_path / "bad.xml"
    bad.write_bytes(b"<Report>\xff\xfe</Report>")
    with pytest.raises(ValueError, match="cannot be decoded"):
        XmlParser().parse(bad, bp)
    xml = bp_samples.BROKER_XML.replace('accountId="U1234567"', 'accountId=" "')
    with pytest.raises(ValueError, match="field account"):
        XmlParser().parse(write(tmp_path, "r.xml", xml), bp)


def test_delimited_errors_name_row_and_field_never_values(bank_bp: Path, tmp_path: Path) -> None:
    bp = BlueprintLoader([bank_bp.parent]).newest("example-bank-csv")
    parser = DelimitedParser()
    cases = {
        "01.03.2024;T;SENTINEL;;5;R;;CH1\n": "row 2: field amount: not a valid number",
        "SENTINEL;T;1;;5;R;;CH1\n": "row 2: field booking_date: not a valid date",
        "01.03.2024;T;;;5;R;;CH1\n": "field amount: debit and credit are both empty",
        "01.03.2024;T;1;;5;R;;\n": "field account: identifier is empty",
    }
    header = "Date;Text;Debit;Credit;Balance;Reference;Value date;Account\n"
    for line, needle in cases.items():
        with pytest.raises(ValueError) as err:
            parser.parse(write(tmp_path, "x.csv", header + line, "latin-1"), bp)
        assert needle in str(err.value)
        assert "SENTINEL" not in str(err.value) and "CH1" not in str(err.value)


def test_delimited_missing_column_and_undecodable_and_no_header(
    bank_bp: Path, tmp_path: Path
) -> None:
    bp = BlueprintLoader([bank_bp.parent]).newest("example-bank-csv")
    parser = DelimitedParser()
    with pytest.raises(ValueError, match=r"\[transactions\] field amount: column not found"):
        parser.parse(write(tmp_path, "a.csv", "Date;Text;Account\n", "latin-1"), bp)
    bad = tmp_path / "b.csv"
    bad.write_bytes(b"Date;Text\n" + b"")
    utf = BlueprintLoader([bank_bp.parent]).newest("example-bank-csv")
    utf.detect.encoding = "ascii"
    bad.write_bytes(b"Date;\xe9\n")
    with pytest.raises(ValueError, match="cannot be decoded"):
        parser.parse(bad, utf)
    with pytest.raises(ValueError, match="no header row"):
        parser.parse(write(tmp_path, "c.csv", "", "latin-1"), bp)


def test_fields_of_other_currency_and_original_amount(tmp_path: Path) -> None:
    toml = """
[blueprint]
id = "t"
version = 1
kind = "delimited"
produces = ["transactions"]
[detect]
[account]
alias = "a"
[transactions.fields]
booking_date = { column = "D" }
amount = { column = "A" }
currency = { value = "chf" }
original_amount = { column = "OA", optional = true }
original_currency = { column = "OC", optional = true }
"""
    result = parse_csv(tmp_path, toml, "D,A,OA,OC\n2024-01-01,1,2.5,usd\n2024-01-02,1,,\n")
    first, second = result.transactions
    assert first.amount.currency == "CHF"
    assert first.original_amount is not None and first.original_amount.currency == "USD"
    assert second.original_amount is None and second.description == ""
    with pytest.raises(ValueError, match="original_currency is empty"):
        parse_csv(tmp_path, toml, "D,A,OA,OC\n2024-01-01,1,2.5,\n")
