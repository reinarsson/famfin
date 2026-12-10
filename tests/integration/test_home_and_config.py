from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from famfin.cli.main import app
from famfin.config.loader import ConfigError, FamfinConfig
from famfin.config.paths import guard_home, home_layout, resolve_home
from famfin.domain.model import SourceCategory

runner = CliRunner()

FAMFIN_TOML = """\
schema_version = 1
base_currency = "CHF"
blueprint_dirs = ["blueprints", "ABSDIR"]

[household]
members = ["ann", "bob"]
"""

BANKS_TOML = """\
[demo-bank]
name = "Demo Bank"
country = "CH"
blueprints = ["demo-csv"]

[[demo-bank.accounts]]
alias = "Main Account"
owner = "ann"
currency = "CHF"
match = "1234"
"""


def make_home(tmp_path: Path, **files: str) -> Path:
    config = tmp_path / "config"
    config.mkdir(parents=True)
    (config / "famfin.toml").write_text(
        files.pop("famfin", FAMFIN_TOML).replace("ABSDIR", (tmp_path / "abs").as_posix()),
        encoding="utf-8",
    )
    for name, text in files.items():
        (config / f"{name}.toml").write_text(text, encoding="utf-8")
    return tmp_path


def test_resolve_home_env_and_default(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("FAMFIN_HOME", str(tmp_path))
    assert resolve_home() == tmp_path.resolve()
    monkeypatch.delenv("FAMFIN_HOME")
    assert resolve_home().name == "famfin"


def test_home_layout(tmp_path: Path) -> None:
    layout = home_layout(tmp_path)
    assert set(layout) == {"config", "inbox", "archive", "data"}
    assert layout["inbox"] == tmp_path / "inbox"


def test_guard_refuses_home_inside_git_tree(tmp_path: Path) -> None:
    (tmp_path / ".git").mkdir()
    nested = tmp_path / "a" / "b"
    nested.mkdir(parents=True)
    with pytest.raises(ValueError, match="git working tree"):
        guard_home(nested)
    with pytest.raises(ValueError, match="git working tree"):
        guard_home(tmp_path)


def test_init_creates_layout_and_is_idempotent(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    home = tmp_path / "home"
    monkeypatch.setenv("FAMFIN_HOME", str(home))
    result = runner.invoke(app, ["init"])
    assert result.exit_code == 0, result.output
    for name in ("config", "inbox", "archive", "data"):
        assert (home / name).is_dir()
    for name in ("famfin", "banks", "cards", "investments", "other"):
        assert (home / "config" / f"{name}.toml").is_file()

    edited = home / "config" / "famfin.toml"
    edited.write_text("# my edit\n", encoding="utf-8")
    result = runner.invoke(app, ["init"])
    assert result.exit_code == 0
    assert "0 config file(s) created" in result.output
    assert edited.read_text(encoding="utf-8") == "# my edit\n"


def test_init_example_config_loads(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("FAMFIN_HOME", str(tmp_path / "home"))
    runner.invoke(app, ["init"])
    config = FamfinConfig(tmp_path / "home")
    assert config.base_currency == "CHF"
    assert config.sources == []


def test_init_refuses_home_in_git_tree(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    (tmp_path / ".git").mkdir()
    home = tmp_path / "home"
    monkeypatch.setenv("FAMFIN_HOME", str(home))
    result = runner.invoke(app, ["init"])
    assert result.exit_code == 1
    assert "git working tree" in result.output
    assert not home.exists()


def test_config_loads_sources_accounts_and_dirs(tmp_path: Path) -> None:
    home = make_home(
        tmp_path,
        banks=BANKS_TOML,
        investments=BANKS_TOML.replace("demo-bank", "demo-broker"),
        other=BANKS_TOML.replace("demo-bank", "demo-ref").replace(
            'country = "CH"', 'country = "CH"\ncategory = "receipts"'
        ),
    )
    config = FamfinConfig(home)
    by_id = {s.id: s for s in config.sources}
    assert by_id["demo-bank"].category is SourceCategory.BANK
    assert by_id["demo-broker"].category is SourceCategory.BROKER
    assert by_id["demo-ref"].category is SourceCategory.RECEIPTS
    assert by_id["demo-bank"].blueprints == ("demo-csv",)
    [account] = config.accounts_for_source("demo-bank")
    assert account.id == "demo-bank-main-account"
    assert account.owner == "ann"
    assert config.match_suffix(account.id) == "1234"
    assert config.accounts_for_source("nope") == []
    assert config.blueprint_dirs[0] == (home / "config" / "blueprints").resolve()
    assert config.blueprint_dirs[1] == tmp_path / "abs"


def test_other_defaults_to_reference_data(tmp_path: Path) -> None:
    config = FamfinConfig(make_home(tmp_path, other=BANKS_TOML))
    assert config.sources[0].category is SourceCategory.REFERENCE_DATA


def test_missing_famfin_toml(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        FamfinConfig(tmp_path)


def test_error_names_file_section_field_without_value(tmp_path: Path) -> None:
    bad = BANKS_TOML.replace('currency = "CHF"', 'currency = "SECRET-VALUE"')
    with pytest.raises(ConfigError) as info:
        FamfinConfig(make_home(tmp_path, banks=bad))
    message = str(info.value)
    assert "banks.toml" in message
    assert "[demo-bank]" in message
    assert "accounts.0.currency" in message
    assert "SECRET-VALUE" not in message


def test_unknown_owner_and_empty_match(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match=r"banks.toml: \[demo-bank\] accounts.0.owner") as info:
        FamfinConfig(make_home(tmp_path, banks=BANKS_TOML.replace('"ann"', '"zed"')))
    assert "zed" not in str(info.value)


def test_empty_match_rejected(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match=r"accounts.0.match"):
        FamfinConfig(make_home(tmp_path, banks=BANKS_TOML.replace('"1234"', '""')))


def test_extra_key_and_famfin_toml_errors(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match=r"banks.toml: \[demo-bank\] colour"):
        FamfinConfig(
            make_home(tmp_path, banks=BANKS_TOML.replace("country", "colour = 1\ncountry"))
        )


def test_bad_famfin_toml(tmp_path: Path) -> None:
    bad = FAMFIN_TOML.replace('"CHF"', '"hidden"')
    with pytest.raises(ConfigError, match=r"famfin.toml: \[root\] base_currency") as info:
        FamfinConfig(make_home(tmp_path, famfin=bad))
    assert "hidden" not in str(info.value)
    with pytest.raises(ConfigError, match="schema_version"):
        FamfinConfig(make_home(tmp_path / "x", famfin=FAMFIN_TOML.replace("= 1", "= 9")))


def test_toml_syntax_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match=r"banks\.toml"):
        FamfinConfig(make_home(tmp_path, banks="[oops\n"))


def test_category_key_only_in_other(tmp_path: Path) -> None:
    bad = BANKS_TOML.replace('country = "CH"', 'country = "CH"\ncategory = "receipts"')
    with pytest.raises(ConfigError, match=r"category: only allowed in other\.toml"):
        FamfinConfig(make_home(tmp_path, banks=bad))
    with pytest.raises(ConfigError, match="category: must be"):
        FamfinConfig(make_home(tmp_path / "y", other=bad.replace("receipts", "bank")))


def test_duplicate_alias_and_source(tmp_path: Path) -> None:
    dup = BANKS_TOML + BANKS_TOML.split("\n\n", 1)[1].replace("Main Account", "main-account")
    with pytest.raises(ConfigError, match="duplicate account alias"):
        FamfinConfig(make_home(tmp_path, banks=dup))
    with pytest.raises(ConfigError, match="duplicate source id"):
        FamfinConfig(make_home(tmp_path / "z", banks=BANKS_TOML, cards=BANKS_TOML))


def test_non_table_source_and_blank_alias(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="expected a table"):
        FamfinConfig(make_home(tmp_path, banks="demo = 3\n"))
    with pytest.raises(ConfigError, match=r"accounts\.0\.alias"):
        FamfinConfig(make_home(tmp_path / "w", banks=BANKS_TOML.replace("Main Account", "---")))


def test_account_id_collision_across_sources(tmp_path: Path) -> None:
    clash = BANKS_TOML.replace("demo-bank", "demo").replace("Main Account", "bank-x")
    other = BANKS_TOML.replace("demo-bank", "demo-bank").replace("Main Account", "x")
    with pytest.raises(ConfigError, match=r"cards\.toml.*already used by \[demo\] in banks\.toml"):
        FamfinConfig(
            make_home(tmp_path, banks=clash, cards=other.replace("demo-bank", "demo-bank"))
        )


def test_payment_account_category(tmp_path: Path) -> None:
    text = BANKS_TOML.replace('country = "CH"', 'country = "CH"\ncategory = "payment_account"')
    config = FamfinConfig(make_home(tmp_path, other=text))
    assert config.sources[0].category is SourceCategory.PAYMENT_ACCOUNT
    assert config.accounts[0].kind == "payment"
