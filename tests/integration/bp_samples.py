"""Fictional blueprints (the docs/blueprints.md examples) and inputs for blueprint tests."""

BANK_TOML = """
[blueprint]
id = "example-bank-csv"
version = 1
kind = "delimited"
source = "example-bank"
produces = ["transactions", "balances"]
description = "Example Bank account statement export, CSV"
status = "approved"

[detect]
filename_glob = "*.csv"
encoding = "latin-1"
header_contains = ["Date", "Text", "Debit", "Credit", "Balance"]

[read]
delimiter = ";"
quotechar = '"'
header_row = 1
decimal_separator = "."
thousands_separator = "'"
date_format = "%d.%m.%Y"
skip_rows_where = { column = "Date", is_empty = true }

[account]
column = "Account"

[transactions.fields]
booking_date = { column = "Date" }
value_date   = { column = "Value date", optional = true }
amount       = { debit_column = "Debit", credit_column = "Credit" }
currency     = { value = "CHF" }
description  = { column = "Text", strip = true }
reference    = { column = "Reference", optional = true }

[balances]
take = "last_row_per_day"

[balances.fields]
as_of    = { column = "Date" }
balance  = { column = "Balance" }
currency = { value = "CHF" }

[validate]
min_rows = 1
required_fields = ["booking_date", "amount", "description"]
balance_continuity = true
"""

BANK_CSV = (
    "Date;Text;Debit;Credit;Balance;Reference;Value date;Account\n"
    "01.03.2024;Großmarkt Müller ;45.50;;1'954.50;R1;01.03.2024;CH00 0000 0123\n"
    "01.03.2024;Kiosk;4.50;;1'950.00;;;CH00 0000 0123\n"
    "04.03.2024;Salary;;3'000.00;4'950.00;R2;04.03.2024;CH00 0000 0123\n"
    ";;;;;;;\n"
)

BROKER_TOML = """
[blueprint]
id = "example-broker-xml"
version = 1
kind = "xml"
source = "example-broker"
produces = ["positions", "balances"]
description = "Example Broker daily activity report, XML"
status = "approved"

[detect]
filename_glob = "*.xml"
encoding = "utf-8"
root_element = "Report"
required_paths = ["Statements/Statement"]

[account]
container = "Statements/Statement"
attribute = "accountId"

[positions]
container = "Statements/Statement"
records = "Positions/Position"

[positions.container_fields]
as_of = { attribute = "toDate", date_format = "%Y%m%d" }

[positions.fields]
symbol       = { attribute = "symbol" }
isin         = { attribute = "isin", optional = true }
asset_class  = { attribute = "assetCategory" }
currency     = { attribute = "currency" }
quantity     = { attribute = "position" }
price        = { attribute = "markPrice" }
market_value = { attribute = "positionValue" }
cost_basis   = { attribute = "costBasisMoney", optional = true }

[balances]
container = "Statements/Statement"
records = "Cash/CashLine"
skip_where = { attribute = "currency", equals = "BASE_SUMMARY" }

[balances.container_fields]
as_of = { attribute = "toDate", date_format = "%Y%m%d" }

[balances.fields]
currency = { attribute = "currency" }
balance  = { attribute = "endingCash" }

[validate]
min_rows = 1
required_fields = ["symbol", "quantity", "market_value"]
"""

BROKER_XML = (
    "<Report>"
    "<Statements>"
    '<Statement accountId="U1234567" toDate="20240329">'
    "<Positions>"
    '<Position symbol="ABC" isin="XX0000000001" assetCategory="STK" currency="USD"'
    ' position="10" markPrice="12.5" positionValue="125.0" costBasisMoney="100.0"/>'
    '<Position symbol="BND" assetCategory="BOND" currency="EUR"'
    ' position="5.5" markPrice="100" positionValue="550"/>'
    "</Positions>"
    '<Cash><CashLine currency="USD" endingCash="1000.25"/>'
    '<CashLine currency="BASE_SUMMARY" endingCash="1500.00"/></Cash>'
    "</Statement>"
    '<Statement accountId="U7654321" toDate="20240329">'
    "<Positions>"
    '<Position symbol="XYZ" assetCategory="WEIRD" currency="CHF"'
    ' position="2" markPrice="50" positionValue="100" costBasisMoney="90"/>'
    "</Positions>"
    '<Cash><CashLine currency="CHF" endingCash="10"/></Cash>'
    "</Statement>"
    "</Statements>"
    "</Report>"
)


def write(directory, name: str, text: str, encoding: str = "utf-8"):  # type: ignore[no-untyped-def]
    """Write *text* to directory/name with *encoding* and return the path."""
    path = directory / name
    path.write_bytes(text.encode(encoding))
    return path
