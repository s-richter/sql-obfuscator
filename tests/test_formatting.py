"""Formatting a script: decision records 0005 and 0011."""

import logging
from random import Random

import pytest

from sql_obfuscator.engine import obfuscate
from sql_obfuscator.formatting import format_script
from sql_obfuscator.mapping import Mapping
from sql_obfuscator.reading import read
from sql_obfuscator.tokens import Dialect
from sql_obfuscator.word_rules import classify
from tests.conftest import all_scripts
from tests.test_engine import ALL_SETTINGS
from tests.test_word_rules import NAME_POSITIONS, RESERVED, _fill, _structural_words

MODULE = "code of a procedure, function or trigger"
TSQL_SCRIPTS = [script for script in all_scripts() if script.dialect == Dialect.TSQL]


def _judged_words(sql: str) -> list[tuple[str, str | None]]:
    """Every token, comment and directive part in order, with the rule that keeps a word.

    The letter case of reserved words is the only thing left out.
    """
    reading = read(sql)
    rules = {word.index: word.rule for word in classify(reading.code, reading.tokens)}
    return [
        (text.upper() if text.upper() in RESERVED else text, rules.get(piece.index))
        for piece in reading.pieces
        for text in [" ".join(piece.text.split()) if piece.index in rules else piece.text]
    ]


@pytest.mark.parametrize("script", TSQL_SCRIPTS, ids=lambda script: script.path.name)
def test_formatting_a_script_changes_only_white_space_and_reserved_words(script):
    result = format_script(script.sql)
    assert _judged_words(result.text) == _judged_words(script.sql)
    assert format_script(result.text).text == result.text
    assert ("\r\n" in result.text) == ("\r\n" in script.sql)


@pytest.mark.parametrize("script", TSQL_SCRIPTS, ids=lambda script: script.path.name)
def test_a_formatted_script_can_be_obfuscated_with_every_setting(script):
    formatted = format_script(script.sql).text
    for settings in ALL_SETTINGS:
        obfuscate(formatted, Mapping(7), settings)  # raises if a check fails


@pytest.mark.parametrize("seed", range(4))
def test_formatting_never_turns_a_name_into_a_keyword(seed: int):
    random = Random(seed)
    words = _structural_words()
    for statement in NAME_POSITIONS * 3:
        sql, _ = _fill(statement, iter(lambda: random.choice(words), None), random)
        assert _judged_words(format_script(sql).text) == _judged_words(sql), sql


def test_most_plain_statements_of_the_scripts_are_formatted():
    """The evidence in decision record 0011. A sqlglot upgrade may change the number."""
    left = [
        f"{script.path.name}:{entry.line}"
        for script in TSQL_SCRIPTS
        for entry in format_script(script.sql).unformatted
        if entry.reason in ("sqlglot cannot read it", "formatting would change it")
    ]
    assert len(left) == 12, left


def test_a_query_is_laid_out_with_its_comments_in_place():
    sql = (
        "  select Total = sum(x), -- the total\n"
        "b, /* b! */ c from t where a is not null and b not in (1,2)\n"
        "-- own line\n"
        "and c != 3 order by 1"
    )
    assert format_script(sql).text == (
        "  SELECT\n"
        "    Total = sum(x), -- the total\n"
        "    b, /* b! */\n"
        "    c\n"
        "  FROM t\n"
        "  WHERE\n"
        "    a IS NOT NULL AND b NOT IN (1, 2)\n"
        "  -- own line\n"
        "  AND c != 3\n"
        "  ORDER BY\n"
        "    1"
    )


@pytest.mark.parametrize(
    "condition",
    [
        "a IS NOT NULL",
        "a NOT IN (1, 2)",
        "a NOT BETWEEN 1 AND 2",
        "a != 1",
        "a > SYSDATETIME()",
        "DATEDIFF(DAY, a, b) > 1",
        "a = .5",
        "a = EOMONTH(b)",
        "EXISTS (SELECT TOP (5) 1 FROM u)",
    ],
)
def test_what_sqlglot_would_rewrite_is_laid_out_and_keeps_its_words(condition: str):
    sql = f"SELECT x = a, y = b FROM t WHERE {condition}"
    result = format_script(sql)
    assert not result.unformatted
    assert result.text.startswith("SELECT\n  x = a,\n  y = b\nFROM t\nWHERE")
    assert _judged_words(result.text) == _judged_words(sql)


def test_types_keep_the_spelling_sqlglot_would_change():
    sql = "CREATE TABLE t ([a] [int] NOT NULL, b DECIMAL(9, 2), c NTEXT)"
    assert format_script(sql).text == (
        "CREATE TABLE t (\n  [a] [int] NOT NULL,\n  b DECIMAL(9, 2),\n  c NTEXT\n)"
    )


def test_statements_in_a_block_keep_their_indentation_and_surroundings():
    sql = "BEGIN TRY\r\n\tSET @a = 1;  \r\n\tDELETE FROM t WHERE a = 1; -- done\r\nEND TRY"
    assert format_script(sql).text == (
        "BEGIN TRY\r\n\tSET @a = 1;  \r\n"
        "\tDELETE FROM t\r\n\tWHERE\r\n\t  a = 1; -- done\r\nEND TRY"
    )


def test_line_breaks_inside_strings_and_comments_stay():
    sql = "SELECT 'a\nb', /* c\n d */ x\r\nFROM t"
    result = format_script(sql)
    assert not result.unformatted
    assert "'a\nb'" in result.text and "/* c\n d */" in result.text
    assert "FROM t" in result.text.split("\r\n")


@pytest.mark.parametrize(
    ("sql", "reason"),
    [
        (
            "CREATE PROC p AS SELECT a FROM t; SELECT b FROM t",
            MODULE,
        ),
        (
            "CREATE OR ALTER FUNCTION f() RETURNS INT AS BEGIN RETURN 1; END",
            MODULE,
        ),
        ("IF @a = 1 SELECT a FROM t", "not a statement that is formatted"),
        ("SELECT a FROM $(Db).dbo.t", "contains a sqlcmd directive or variable"),
        ("SELECT a FROM [$(Db)].dbo.t", "contains a sqlcmd directive or variable"),
        ("SELECT a\n:r x.sql\nFROM t", "contains a sqlcmd directive or variable"),
        ("SELECT a FROM t SELECT b FROM t", "sqlglot cannot read it"),
        ("SELECT a, Go FROM t", "formatting would change it"),
    ],
)
def test_a_statement_that_cannot_be_formatted_is_left_as_written(sql: str, reason: str):
    result = format_script(sql)
    assert result.text == sql
    assert [entry.reason for entry in result.unformatted] == [reason]


def test_the_report_names_the_line_and_kind_of_statement():
    sql = "SELECT 1;\nDECLARE @a INT;\nGO 5\nALTER PROC p AS SELECT 1; SELECT 2\nGO\nSELECT 3"
    entries = [(entry.line, entry.statement) for entry in format_script(sql).unformatted]
    assert entries == [(2, "DECLARE"), (4, "ALTER PROC")]


def test_sqlglot_logs_nothing_about_a_script(caplog):
    with caplog.at_level(logging.DEBUG):
        format_script("CREATE TABLE Secret (a INT) ON [PRIMARY] TEXTIMAGE_ON [PRIMARY]")
    assert not caplog.records
