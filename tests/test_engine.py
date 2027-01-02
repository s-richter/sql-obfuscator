"""Obfuscating and restoring a script: decision records 0003, 0004, 0009 and 0010."""

import re
from dataclasses import replace

import pytest

from sql_obfuscator.checks import find_problems
from sql_obfuscator.engine import (
    CheckFailed,
    Comments,
    Obfuscation,
    Settings,
    Strings,
    obfuscate,
)
from sql_obfuscator.mapping import Mapping
from sql_obfuscator.restore import deobfuscate
from sql_obfuscator.tokens import Dialect, source_text, tokenize
from tests.conftest import all_scripts

TSQL_SCRIPTS = [script for script in all_scripts() if script.dialect == Dialect.TSQL]
ALL_SETTINGS = [Settings(strings, comments) for strings in Strings for comments in Comments]


def run(sql: str, settings: Settings | None = None, keep: tuple[str, ...] = (), seed: int = 1):
    return obfuscate(sql, Mapping(seed), settings or Settings(), frozenset(keep))


def fakes(text: str) -> list[str]:
    return re.findall(r"[A-Za-z]+_[A-Za-z]+", text)


# Whole scripts


@pytest.mark.parametrize("settings", ALL_SETTINGS, ids=lambda s: f"{s.strings}-{s.comments}")
@pytest.mark.parametrize("script", TSQL_SCRIPTS, ids=lambda s: s.path.stem[:2])
def test_every_script_survives_with_every_setting(script, settings: Settings):
    result = run(script.sql, settings)
    assert deobfuscate(result.obfuscated, result.mapping).text == result.formatted
    assert not find_problems(result)
    if settings.comments != Comments.STRIP:
        # One spelling per name is the only change to the script itself.
        assert result.formatted.lower() == script.sql.lower()


@pytest.mark.parametrize("script", TSQL_SCRIPTS, ids=lambda s: s.path.stem[:2])
def test_no_name_or_string_of_a_script_is_visible(script):
    """Independent of the engine's own leak check: looks for the text itself."""
    result = run(script.sql)
    visible = re.sub(r"\btext_\d+\b", "", result.obfuscated)
    kept = {entry.text.upper() for entry in result.kept_words}
    words = {word.upper() for word in re.findall(r"[^\W\d]\w+", visible)}
    leaked = {name.upper() for name in result.mapping.names} & words - kept
    assert not leaked
    # With their quotes: the word HIGH can be visible as a keyword next to a string 'HIGH'.
    strings = {
        source_text(script.sql, token).lstrip("Nn")
        for token in tokenize(script.sql, Dialect.TSQL)
        if token.token_type.name in ("STRING", "NATIONAL_STRING")
    }
    assert not [s for s in strings if re.search(r"\w", s) and s in result.obfuscated]


def test_the_same_seed_gives_the_same_output():
    sql = TSQL_SCRIPTS[10].sql
    assert run(sql, seed=5).obfuscated == run(sql, seed=5).obfuscated
    assert run(sql, seed=5).obfuscated != run(sql, seed=6).obfuscated


# Names


def test_names_are_replaced_part_by_part_and_sigils_and_quotes_stay():
    result = run("SELECT [Customer Name], @Total FROM SalesDB.dbo.#Recent, dbo.[Recent]")
    assert re.fullmatch(
        r"SELECT \[(\w+)\], @(\w+) FROM (\w+)\.dbo\.#(\w+), dbo\.\[\4\]", result.obfuscated
    )


@pytest.mark.parametrize(
    ("name", "shape"),
    [
        ("CUSTOMERS", r"[A-Z]+_[A-Z]+"),
        ("customers", r"[a-z]+_[a-z]+"),
        ("Customers", r"[A-Z][a-z]+_[A-Z][a-z]+"),
        ("customerId", r"[A-Z][a-z]+_[A-Z][a-z]+"),
        ("[Customer_ID]", r"\[[A-Z][a-z]+_[A-Z][a-z]+\]"),
    ],
)
def test_the_fake_name_follows_the_casing(name: str, shape: str):
    assert re.fullmatch(f"SELECT {shape}", run(f"SELECT {name}").obfuscated)


def test_a_name_gets_the_spelling_the_workspace_saw_first():
    first = run("SELECT CustomerId, [CUSTOMERID], @customerid")
    assert first.formatted == "SELECT CustomerId, [CustomerId], @CustomerId"
    second = obfuscate("SELECT CUSTOMERID", first.mapping, Settings())
    assert second.formatted == "SELECT CustomerId"
    assert fakes(second.obfuscated) == fakes(first.obfuscated)[:1]


def test_kept_words_keep_their_own_casing():
    assert run("select COUNT(*), count(1) from dbo.t").formatted.startswith(
        "select COUNT(*), count"
    )


def test_a_mapping_only_grows_and_is_not_changed_in_place():
    empty = Mapping(3)
    first = obfuscate("SELECT a FROM b", empty, Settings())
    second = obfuscate("SELECT z, a FROM b", first.mapping, Settings())
    assert not empty.names
    assert list(first.mapping.names) == ["a", "b"]
    assert list(second.mapping.names) == ["a", "b", "z"]
    assert fakes(second.obfuscated)[1:] == fakes(first.obfuscated)


def test_a_fake_name_is_never_a_word_of_the_script():
    fake = fakes(run("SELECT a").obfuscated)[0]
    result = run(f"SELECT a, {fake}, '{fake}'")
    assert fake.lower() not in result.obfuscated.lower()
    assert deobfuscate(result.obfuscated, result.mapping).text == result.formatted


def test_a_name_that_touches_a_number_gets_a_space():
    result = run("SELECT 1a, 2[b], 3 c FROM t WHERE x=1AND y=2")
    assert result.formatted == "SELECT 1 a, 2[b], 3 c FROM t WHERE x=1AND y=2"


# Strings


def test_strings_become_numbered_placeholders_with_prefix():
    result = run("SELECT 'EMEA', N'EMEA', 'O''Brien', 'emea'")
    assert result.obfuscated == "SELECT 'text_001', N'text_001', 'text_002', 'text_003'"


def test_harmless_strings_stay():
    sql = "SELECT '', ' ', ',', ' - ', '%'"
    assert run(sql).obfuscated == sql


def test_strings_on_the_keep_list_stay_in_any_casing():
    assert run("SELECT 'Y', 'y', 'N'", keep=("y",)).obfuscated == "SELECT 'Y', 'y', 'text_001'"


def test_kept_strings_are_replaced_if_they_contain_a_name():
    sql = "SELECT 'plain', 'dbo.customers.x', 'Customersx' FROM Customers"
    result = run(sql, Settings(strings=Strings.KEEP))
    assert "'plain', 'text_001', 'Customersx'" in result.obfuscated
    assert result.replaced_strings == ["'dbo.customers.x'"]


def test_a_kept_string_that_looks_like_a_placeholder_is_replaced():
    result = run("SELECT 'text_001', 'see text_007'", Settings(strings=Strings.KEEP))
    assert deobfuscate(result.obfuscated, result.mapping).text == result.formatted


def test_numbers_are_kept():
    sql = "SELECT 4711283, 1000.50, 0x1F, $1250.75, 1e6, -.5"
    assert run(sql).obfuscated == sql


# Comments


def test_comments_become_markers():
    result = run("SELECT 1 -- Customers\r\n/* a /* b */ c */\r\n, 2 --x")
    assert result.obfuscated == "SELECT 1 /* c1 */\r\n/* c2 */\r\n, 2 /* c3 */"


def test_stripped_comments_leave_the_formatted_script_too():
    result = run("SELECT a/* x */b -- y\nFROM t/*z*/", Settings(comments=Comments.STRIP))
    assert result.formatted == "SELECT a b \nFROM t"


def test_kept_comments_are_replaced_if_they_contain_a_name_or_look_like_a_marker():
    sql = "-- fine\n/* uses CUSTOMERS */ /* c1 */ SELECT 1 FROM Customers"
    result = run(sql, Settings(comments=Comments.KEEP))
    assert result.obfuscated.startswith("-- fine\n/* c1 */ /* c2 */ SELECT")
    assert result.replaced_comments == ["/* uses CUSTOMERS */", "/* c1 */"]
    assert deobfuscate(result.obfuscated, result.mapping).text == result.formatted


def test_kept_comments_are_replaced_if_they_contain_a_protected_value():
    sql = "-- only emea, see plan\nSELECT 'EMEA', 'x y' -- or x  y"
    result = run(sql, Settings(comments=Comments.KEEP))
    assert result.obfuscated == "/* c1 */\nSELECT 'text_001', 'text_002' -- or x  y"
    both_kept = run(sql, Settings(Strings.KEEP, Comments.KEEP))
    assert both_kept.obfuscated == sql


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT 'O''Brien' -- ask O'Brien",
        "SELECT 1 WHERE 1 LIKE '%ACME%' -- only ACME",
        "SELECT 'EMEA ' -- EMEA",
    ],
)
def test_a_kept_comment_cannot_show_a_value_in_another_spelling(sql: str):
    result = run(sql, Settings(comments=Comments.KEEP))
    assert result.obfuscated.endswith("/* c1 */")
    shown = result.obfuscated.replace("/* c1 */", sql[sql.index("--") :])
    assert "leak" in {p.check for p in find_problems(replace(result, obfuscated=shown))}


# sqlcmd


def test_sqlcmd_directives_hide_their_values():
    result = run(
        ":setvar Db SalesDB\n"
        ':setvar Path "C:\\it\'s here\\"\n'
        ":r .\\Customers\\x.sql\n"
        ":on error exit\n"
        "!!del C:\\Secret\n"
        "SELECT 1 FROM $(Db).dbo.t, [$(Db)].x\n"
    )
    lines = result.obfuscated.splitlines()
    assert re.fullmatch(r":setvar (\w+_\w+) text_001", lines[0])
    assert re.fullmatch(r':setvar \w+_\w+ "text_002"', lines[1])
    assert lines[2:5] == [":r text_003", ":on error exit", "!!text_004"]
    variable = lines[0].split()[1]
    assert f"$({variable}).dbo." in lines[5]
    assert "$(" not in lines[5].partition("$(")[2]


def test_a_directive_inside_a_string_or_comment_is_not_one():
    sql = "SELECT '\n:setvar A b\n' /*\n:r secret\n*/, 1"
    assert run(sql).obfuscated == "SELECT 'text_001' /* c1 */, 1"


# keep.txt


def test_a_word_added_to_the_keep_list_is_kept_but_its_fake_name_still_reads_back():
    first = run("SELECT Region FROM t")
    fake = fakes(first.obfuscated)[0]
    second = obfuscate("SELECT region FROM t", first.mapping, Settings(), frozenset({"region"}))
    assert second.obfuscated.startswith("SELECT region FROM")
    assert deobfuscate(f"SELECT {fake}", second.mapping).text == "SELECT Region"
    third = obfuscate("SELECT Region FROM t", second.mapping, Settings())
    assert third.obfuscated == first.obfuscated


# The report


def test_the_report_lists_kept_words_that_are_also_names():
    result = run("SELECT Date, CAST(1 AS DATE)\nFROM [Order] ORDER BY 1")
    assert [(e.text, e.line) for e in result.kept_but_also_names] == [("DATE", 1)]


def test_the_report_lists_renamed_words_that_might_be_structural():
    assert [(e.text, e.line) for e in run("SELECT a,\nDate").maybe_structural] == [("Date", 2)]


# The checks


def tampered(result: Obfuscation, old: str, new: str) -> Obfuscation:
    assert old in result.obfuscated
    return replace(result, obfuscated=result.obfuscated.replace(old, new, 1))


def problems(result: Obfuscation) -> set[str]:
    return {problem.check for problem in find_problems(result)}


@pytest.fixture
def result() -> Obfuscation:
    return run(":setvar Db SalesDB\nSELECT Date, 'EMEA', CAST(1 AS DATE) FROM t -- about t\n")


def test_an_untouched_result_has_no_problems(result: Obfuscation):
    assert not find_problems(result)


def test_the_leak_check_finds_a_name_even_if_the_same_word_is_kept_elsewhere(result: Obfuscation):
    fake = fakes(result.obfuscated.splitlines()[1])[0]
    assert "leak" in problems(tampered(result, fake, "Date"))


def test_the_leak_check_finds_a_word_that_is_not_in_the_mapping(result: Obfuscation):
    fake = fakes(result.obfuscated.splitlines()[1])[0]
    assert "leak" in problems(tampered(result, fake, "Unknown"))


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("text_002", "EMEA"),
        ("text_002", "text_999"),
        ("/* c1 */", "-- about t"),
        ("/* c1 */", "/* c9 */"),
        ("text_001", "SalesDB"),
    ],
)
def test_the_leak_check_finds_a_visible_value(result: Obfuscation, old: str, new: str):
    assert "leak" in problems(tampered(result, old, new))


@pytest.mark.parametrize(
    ("old", "new"), [("SELECT", "SELECT DISTINCT"), ("CAST(1", "CAST(2"), ("DATE)", "INT)")]
)
def test_the_structure_or_round_trip_check_finds_a_changed_script(result, old: str, new: str):
    assert problems(tampered(result, old, new)) & {"structure", "round-trip"}


def test_the_structure_check_finds_an_added_token(result: Obfuscation):
    assert "structure" in problems(tampered(result, "SELECT", "SELECT 1,"))


def test_the_round_trip_check_finds_lost_white_space(result: Obfuscation):
    assert problems(tampered(result, ", ", ",")) == {"round-trip"}


def test_a_failed_check_raises_and_names_the_check(monkeypatch: pytest.MonkeyPatch):
    from sql_obfuscator import engine

    monkeypatch.setattr(Mapping, "fake_name", lambda self, spelling: spelling)
    with pytest.raises(CheckFailed, match="leak") as error:
        engine.obfuscate("SELECT secret", Mapping(1), Settings())
    assert error.value.problems


# Reading back what an LLM changed (record 0010, section 9)


@pytest.fixture
def mapping() -> Mapping:
    sql = "SELECT Customers, [Customer Name], [Order], 'O''Brien' -- a */ b\n"
    return run(sql).mapping


def fake_of(mapping: Mapping, name: str) -> str:
    return mapping.names[name.lower()].fake


def test_fake_names_are_read_in_any_casing(mapping: Mapping):
    fake = fake_of(mapping, "Customers")
    text = f"{fake} {fake.upper()} {fake.lower()}"
    assert deobfuscate(text, mapping).text == "Customers Customers Customers"


def test_derived_names_are_read(mapping: Mapping):
    fake = fake_of(mapping, "Customers")
    text = f"IX_{fake}, {fake}_Id, PK_{fake}_{fake}"
    expected = "IX_Customers, Customers_Id, PK_Customers_Customers"
    assert deobfuscate(text, mapping).text == expected


def test_plurals_and_unknown_pairs_are_left_and_listed(mapping: Mapping):
    fake = fake_of(mapping, "Customers")
    unused = next(
        f"{a}_{b}"
        for a, b in [("frozen", "lion"), ("quiet", "heron"), ("calm", "otter"), ("shy", "wolf")]
        if f"{a}_{b}" not in {entry.fake.lower() for entry in mapping.names.values()}
    )
    result = deobfuscate(f"{fake}s {unused} order_by text_999 /* c99 */", mapping)
    assert result.text == f"{fake}s {unused} order_by text_999 /* c99 */"
    assert result.unknown == [f"{fake}s", unused, "text_999", "/* c99 */"]


def test_dropped_brackets_come_back_in_sql_but_not_in_prose(mapping: Mapping):
    name, order = fake_of(mapping, "Customer Name"), fake_of(mapping, "Order")
    text = f"{name} [{name}] IX_{name} @{name} {order} [{order}]"
    assert deobfuscate(text, mapping).text == (
        "[Customer Name] [Customer Name] [IX_Customer Name] @Customer_Name [Order] [Order]"
    )
    assert deobfuscate(f"{name}, {order}", mapping, sql=False).text == "Customer Name, Order"


def test_strings_are_escaped_in_sql_and_plain_in_prose(mapping: Mapping):
    assert deobfuscate("'text_001' '%text_001%'", mapping).text == "'O''Brien' '%O''Brien%'"
    assert deobfuscate("the value text_001", mapping, sql=False).text == "the value O'Brien"


def test_a_line_comment_cannot_swallow_code_behind_it(mapping: Mapping):
    assert deobfuscate("1 /* c1 */  \n2", mapping).text == "1 -- a */ b  \n2"
    assert deobfuscate("1 /* c1 */, 2", mapping).text == "1 /* a * / b */, 2"


def test_restored_text_is_not_read_again():
    fake = fakes(run("SELECT a").obfuscated)[0]
    result = run("SELECT a, 'see text_001', 'text_001'")
    assert fake in result.obfuscated
    assert deobfuscate(result.obfuscated, result.mapping).text == result.formatted


def test_a_directive_value_is_escaped_anywhere_in_a_string():
    path = ":r C:\\O'Brien\\data.sql\n"
    result = run(path)
    assert deobfuscate(result.obfuscated, result.mapping).text == path
    restored = deobfuscate("SELECT 'text_001', N'from text_001 on'", result.mapping).text
    assert restored == "SELECT 'C:\\O''Brien\\data.sql', N'from C:\\O''Brien\\data.sql on'"


def test_a_name_that_is_a_whole_string_gets_no_brackets():
    mapping = run("SELECT [Customer Name] FROM t").mapping
    fake = mapping.names["customer name"].fake
    restored = deobfuscate(f"SELECT '{fake}', N'{fake}', 'SELECT {fake} FROM t'", mapping)
    expected = "SELECT 'Customer Name', N'Customer Name', 'SELECT [Customer Name] FROM t'"
    assert restored.text == expected


def test_every_string_token_of_the_output_is_a_placeholder_or_harmless():
    for script in TSQL_SCRIPTS:
        text = run(script.sql).obfuscated
        if script.path.stem.startswith("57"):
            continue
        for token in tokenize(text, Dialect.TSQL):
            if "STRING" in token.token_type.name and token.token_type.name != "HEX_STRING":
                value = source_text(text, token).lstrip("Nn")[1:-1]
                assert re.fullmatch(r"text_\d{3,}|[\W_]*", value), value
