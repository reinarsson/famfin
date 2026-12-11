# Fictional blueprints (the docs/blueprints.md examples) and inputs for blueprint tests.
from pathlib import Path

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
    "01.03.2024;Großmarkt Müller ;45.50;;1'954.50;R1;01.03.2024;FAKE-0123\n"
    "01.03.2024;Kiosk;4.50;;1'950.00;;;FAKE-0123\n"
    "04.03.2024;Salary;;3'000.00;4'950.00;R2;04.03.2024;FAKE-0123\n"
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
attribute = "account"

[positions]
container = "Statements/Statement"
records = "Positions/Position"

[positions.container_fields]
as_of = { attribute = "date", date_format = "%Y%m%d" }

[positions.fields]
symbol       = { attribute = "symbol" }
isin         = { attribute = "isin", optional = true }
asset_class  = { attribute = "category" }
currency     = { attribute = "currency" }
quantity     = { attribute = "quantity" }
price        = { attribute = "price" }
market_value = { attribute = "value" }
cost_basis   = { attribute = "cost", optional = true }

[balances]
container = "Statements/Statement"
records = "Cash/CashLine"
skip_where = { attribute = "currency", equals = "TOTAL" }

[balances.container_fields]
as_of = { attribute = "date", date_format = "%Y%m%d" }

[balances.fields]
currency = { attribute = "currency" }
balance  = { attribute = "amount" }

[validate]
min_rows = 1
required_fields = ["symbol", "quantity", "market_value"]
"""

BROKER_XML = (
    "<Report>"
    "<Statements>"
    '<Statement account="ACC-0001234" date="20240329">'
    "<Positions>"
    '<Position symbol="ABC" isin="XX0000000001" category="STK" currency="USD"'
    ' quantity="10" price="12.5" value="125.0" cost="100.0"/>'
    '<Position symbol="BND" category="BOND" currency="EUR"'
    ' quantity="5.5" price="100" value="550"/>'
    "</Positions>"
    '<Cash><CashLine currency="USD" amount="1000.25"/>'
    '<CashLine currency="TOTAL" amount="1500.00"/></Cash>'
    "</Statement>"
    '<Statement account="ACC-0007654" date="20240329">'
    "<Positions>"
    '<Position symbol="XYZ" category="WEIRD" currency="CHF"'
    ' quantity="2" price="50" value="100" cost="90"/>'
    "</Positions>"
    '<Cash><CashLine currency="CHF" amount="10"/></Cash>'
    "</Statement>"
    "</Statements>"
    "</Report>"
)


def write(directory: Path, name: str, text: str, encoding: str = "utf-8") -> Path:
    path = directory / name
    path.write_bytes(text.encode(encoding))
    return path
