"""Validation rules, canonical output and the blueprint CLI commands."""

import json
import shutil
from pathlib import Path

import bp_samples
import pytest
from bp_samples import write
from typer.testing import CliRunner

from famfin.blueprints.delimited import DelimitedParser
from famfin.blueprints.loader import BlueprintLoader
from famfin.blueprints.validation import validate_result
from famfin.cli.main import app

HEADER = "Date;Text;Debit;Credit;Balance;Reference;Value date;Account\n"
ROW = "01.03.2024;Kiosk;4.50;;1'950.00;;;ACC\n"


def parse(bank_bp: Path, tmp_path: Path, body: str, toml: str | None = None):
    if toml is not None:
        write(bank_bp.parent, bank_bp.name, toml)
    bp = BlueprintLoader([bank_bp.parent]).newest("example-bank-csv")
    return DelimitedParser().parse(write(tmp_path, "in.csv", HEADER + body, "latin-1"), bp)


def test_min_rows_fails_without_values(bank_bp: Path, tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="expected at least 1 record"):
        parse(bank_bp, tmp_path, "")


def test_balance_continuity_failure_names_account_only(bank_bp: Path, tmp_path: Path) -> None:
    body = ROW + "02.03.2024;Shop;1.00;;1'900.00;;;ACC\n"
    with pytest.raises(ValueError) as err:
        parse(bank_bp, tmp_path, body)
    assert "balance continuity broken for account acct-1 in 1 interval(s)" in str(err.value)
    assert "1900" not in str(err.value) and "ACC" not in str(err.value)
    ok = ROW + "02.03.2024;Shop;1.00;;1'949.00;;;ACC\n"
    assert len(parse(bank_bp, tmp_path, ok).balances) == 2


def test_required_fields_and_currencies(bank_bp: Path, tmp_path: Path) -> None:
    toml = bp_samples.BANK_TOML.replace(
        "balance_continuity = true",
        'balance_continuity = false\ncurrencies = ["EUR"]\n',
    ).replace('"description"]', '"description", "reference"]')
    with pytest.raises(ValueError) as err:
        parse(bank_bp, tmp_path, ROW, toml)
    msg = str(err.value)
    assert "[transactions] required field reference is empty in 1 record(s)" in msg
    assert "[transactions] 1 record(s) use a currency outside the allowed list" in msg
    assert "[balances] 1 record(s) use a currency outside the allowed list" in msg
    assert "CHF" not in msg


def test_validate_result_on_empty_result_passes_without_rules(bank_bp: Path) -> None:
    from famfin.ports import ParseResult

    loaded = BlueprintLoader([bank_bp.parent]).newest("example-bank-csv")
    rules = loaded.validation.model_copy(
        update={"min_rows": 0, "required_fields": [], "balance_continuity": False}
    )
    validate_result(loaded.model_copy(update={"validation": rules}), ParseResult())
    with pytest.raises(Exception, match="frozen"):
        loaded.validation.min_rows = 0  # type: ignore[misc]


runner = CliRunner()

FAMFIN_TOML = """schema_version = 1
base_currency = "CHF"
blueprint_dirs = [{dirs}]

[household]
members = ["me"]
"""


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "home"
    (path / "config").mkdir(parents=True)
    monkeypatch.setenv("FAMFIN_HOME", str(path))
    return path


def test_cli_list_and_validate(home: Path, bank_bp: Path, broker_bp: Path) -> None:
    result = runner.invoke(app, ["blueprints", "list", "--dir", str(bank_bp.parent)])
    assert result.exit_code == 0
    assert "example-bank-csv@1  delimited  approved  example-bank" in result.output
    assert "example-broker-xml@1  xml  approved  example-broker" in result.output
    result = runner.invoke(app, ["blueprints", "validate", "--dir", str(bank_bp.parent)])
    assert result.exit_code == 0 and "2 blueprint(s) valid." in result.output


def test_cli_validate_reports_errors_without_values(home: Path, bdir: Path) -> None:
    write(
        bdir,
        "example-bank-csv@1.toml",
        bp_samples.BANK_TOML.replace("[detect]", "[detect]\nx = 'SENTINEL-9f3'"),
    )
    result = runner.invoke(app, ["blueprints", "validate", "--dir", str(bdir)])
    assert result.exit_code == 1
    assert "example-bank-csv@1.toml: [detect] x: Extra inputs are not permitted" in result.output
    assert "SENTINEL" not in result.output
    listed = runner.invoke(app, ["blueprints", "list", "--dir", str(bdir)])
    assert listed.exit_code == 0 and "Extra inputs" in listed.output


def test_cli_uses_blueprint_dirs_from_home_config(home: Path, bank_bp: Path) -> None:
    toml = home / "config" / "famfin.toml"
    toml.write_text(FAMFIN_TOML.format(dirs=f'"{bank_bp.parent.as_posix()}"'), encoding="utf-8")
    result = runner.invoke(app, ["blueprints", "list"])
    assert "example-bank-csv@1" in result.output
    assert runner.invoke(app, ["blueprints", "validate"]).exit_code == 0
    # a relative directory resolves against the config dir
    shutil.copytree(bank_bp.parent, home / "config" / "rel")
    toml.write_text(FAMFIN_TOML.format(dirs='"rel"'), encoding="utf-8")
    assert "example-bank-csv@1" in runner.invoke(app, ["blueprints", "list"]).output


def test_cli_without_famfin_toml_falls_back_with_a_note(home: Path, bank_bp: Path) -> None:
    result = runner.invoke(app, ["blueprints", "validate", "--dir", str(bank_bp.parent)])
    assert result.exit_code == 0 and "no famfin.toml" in result.output
    empty = runner.invoke(app, ["blueprints", "list"])
    assert empty.exit_code == 0 and "example-bank-csv" not in empty.output


def test_cli_bad_config_or_missing_dir_fails_validate_but_only_warns_elsewhere(
    home: Path, bank_bp: Path, tmp_path: Path
) -> None:
    toml = home / "config" / "famfin.toml"
    toml.write_text("not = [valid", encoding="utf-8")
    assert runner.invoke(app, ["blueprints", "validate"]).exit_code == 1
    listed = runner.invoke(app, ["blueprints", "list"])
    assert listed.exit_code == 0 and "warning: config:" in listed.output
    toml.write_text(
        FAMFIN_TOML.format(dirs=f'"{(tmp_path / "gone").as_posix()}"'), encoding="utf-8"
    )
    result = runner.invoke(app, ["blueprints", "validate"])
    assert result.exit_code == 1 and "blueprint directory does not exist" in result.output
    assert runner.invoke(app, ["blueprints", "list"]).exit_code == 0


def test_cli_refuses_home_inside_git_tree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    monkeypatch.setenv("FAMFIN_HOME", str(repo / "home"))
    assert runner.invoke(app, ["blueprints", "validate"]).exit_code == 1


def test_cli_schema_stdout_and_output_file(home: Path, tmp_path: Path) -> None:
    result = runner.invoke(app, ["blueprints", "schema"])
    assert result.exit_code == 0
    schema = json.loads(result.stdout)
    assert "validate" in schema["properties"] and schema["title"] == "Blueprint"
    out = tmp_path / "schema.json"
    result = runner.invoke(app, ["blueprints", "schema", "--output", str(out)])
    assert result.exit_code == 0 and json.loads(out.read_text(encoding="utf-8")) == schema


def test_cli_test_with_file_prints_masked_canonical_json(
    home: Path, bank_bp: Path, tmp_path: Path
) -> None:
    sample = write(tmp_path, "s.csv", bp_samples.BANK_CSV, "latin-1")
    args = ["blueprints", "test", "example-bank-csv", "--dir", str(bank_bp.parent)]
    result = runner.invoke(app, [*args, "--file", str(sample)])
    assert result.exit_code == 0
    data = json.loads(result.stdout)
    assert data["accounts"] == [{"key": "acct-1", "identifier": "****123"}]
    assert len(data["transactions"]) == 3 and "FAKE-0123" not in result.output


def test_cli_test_uses_fixture_sample_next_to_blueprints(
    home: Path, tmp_path: Path, broker_bp: Path
) -> None:
    fixtures = broker_bp.parent.parent / "fixtures"
    folder = fixtures / "example-broker-xml" / "1"
    folder.mkdir(parents=True)
    write(folder, "sample.xml", bp_samples.BROKER_XML)
    args = ["blueprints", "test", "example-broker-xml@1", "--dir", str(broker_bp.parent)]
    result = runner.invoke(app, args)
    assert result.exit_code == 0 and len(json.loads(result.stdout)["positions"]) == 3
    elsewhere = tmp_path / "elsewhere" / "example-broker-xml" / "1"
    elsewhere.mkdir(parents=True)
    write(elsewhere, "sample.xml", bp_samples.BROKER_XML)
    result = runner.invoke(app, [*args, "--fixtures", str(tmp_path / "elsewhere")])
    assert result.exit_code == 0


def test_cli_test_failures(home: Path, bank_bp: Path, tmp_path: Path) -> None:
    base = ["blueprints", "test", "--dir", str(bank_bp.parent)]
    result = runner.invoke(app, [*base, "nope"])
    assert result.exit_code == 1 and "No blueprint nope found." in result.output
    result = runner.invoke(app, [*base, "example-bank-csv@x"])
    assert result.exit_code == 1
    result = runner.invoke(app, [*base, "example-bank-csv"])
    assert result.exit_code == 1 and "No sample found" in result.output
    missing = tmp_path / "missing.csv"
    result = runner.invoke(app, [*base, "example-bank-csv", "--file", str(missing)])
    assert result.exit_code == 1 and "does not exist" in result.output
    bad = write(tmp_path, "bad.csv", HEADER + "01.03.2024;T;SENTINEL;;1;;;A\n", "latin-1")
    result = runner.invoke(app, [*base, "example-bank-csv", "--file", str(bad)])
    assert result.exit_code == 1 and "field amount" in result.output
    assert "SENTINEL" not in result.output
