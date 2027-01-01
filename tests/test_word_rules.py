"""Which words are names and which are kept: decision record 0010, section 1."""

from pathlib import Path

import pytest

from sql_obfuscator.tokens import Dialect, source_text, tokenize
from sql_obfuscator.word_rules import Rule, classify
from tests.conftest import Script, all_scripts

EXPECTED_DIR = Path(__file__).parent / "expected_words"
"""One file per script: the words of each line, with ``*`` after every name. Drafted
with a throwaway classifier and then read against the script; do not regenerate them from
the engine, or they stop being a check on it."""

EXPECTED = sorted(EXPECTED_DIR.glob("*.txt"))


def _marked(sql: str) -> list[str]:
    """``sql`` as its words, with ``*`` after every name."""
    tokens = tokenize(sql, Dialect.TSQL)
    return [
        source_text(sql, tokens[word.index]) + ("" if word.rule else "*")
        for word in classify(sql, tokens)
    ]


def _names(sql: str) -> list[str]:
    return [text[:-1] for text in _marked(sql) if text.endswith("*")]


@pytest.mark.parametrize("expected", EXPECTED, ids=lambda path: path.stem)
def test_every_word_of_the_script_is_judged_as_listed_by_hand(expected: Path):
    script = next(s for s in all_scripts() if s.path.stem == expected.stem)
    sql = script.sql
    tokens = tokenize(sql, script.dialect)
    lines: dict[int, list[str]] = {}
    for word in classify(sql, tokens):
        token = tokens[word.index]
        number = sql.count("\n", 0, token.start) + 1
        lines.setdefault(number, []).append(source_text(sql, token) + ("" if word.rule else "*"))
    actual = [f"{number}: {' '.join(words)}" for number, words in lines.items()]
    assert actual == expected.read_text(encoding="utf-8").splitlines()


@pytest.mark.parametrize(
    ("sql", "names"),
    [
        # Function names used as the user's own names.
        ("INSERT INTO Log (Id) VALUES (1)", ["Log", "Id"]),
        ("INSERT Log (Id) VALUES (1)", ["Log", "Id"]),
        ("CREATE INDEX IX ON Log (Id)", ["IX", "Log", "Id"]),
        ("SELECT 1 FROM Log (NOLOCK)", ["Log"]),
        ("SELECT 1 FROM a, Log (NOLOCK)", ["a", "Log"]),
        ("WITH Rank (a) AS (SELECT 1) SELECT a FROM Rank", ["Rank", "a", "a", "Rank"]),
        ("WITH x AS (SELECT 1 AS a), Rank (b) AS (SELECT 2) SELECT 1", ["x", "a", "Rank", "b"]),
        ("SELECT dbo.Format(1)", ["Format"]),
        ("SELECT 1 FROM t AS Rank (a)", ["t", "Rank", "a"]),
        # Keywords used as names.
        ("SELECT CASE x WHEN Matched THEN 1 END", ["x", "Matched"]),
        ("SELECT a FROM t GROUP BY Target", ["a", "t", "Target"]),
        ("SELECT a FROM t WHERE Range BETWEEN 1 AND 2", ["a", "t", "Range"]),
        ("SELECT @x Output", ["x", "Output"]),
        ("SELECT t.Deleted, Inserted FROM t", ["t", "Deleted", "Inserted", "t"]),
        ("UPDATE t SET Nocount = 1", ["t", "Nocount"]),
        ("SELECT CASE WHEN 1 = 1 THEN 1 ELSE Throw END", ["Throw"]),
        ("SELECT Go FROM t", ["Go", "t"]),
        ("SELECT a FROM OPENJSON(@j) WITH (Nolock INT, Id INT)", ["a", "j", "Nolock", "Id"]),
        ("MERGE t Using USING s ON 1 = 1", ["t", "Using", "s"]),
        ("MERGE t AS Using USING s ON 1 = 1", ["t", "Using", "s"]),
        ("SELECT Next Value FOR XML PATH", ["Next", "Value"]),
        ("SELECT At, Zone, Within FROM t", ["At", "Zone", "Within", "t"]),
        ("UPDATE t SET Datefirst = 1", ["t", "Datefirst"]),
        ("UPDATE t SET Language -= 1", ["t", "Language"]),
        ("SELECT @@Secret", ["Secret"]),
        ("SELECT sys.Secret, $Secret FROM t AS sys", ["Secret", "$Secret", "t"]),
        ("EXEC sp_Secret", ["sp_Secret"]),
        # Type words used as names.
        ("SELECT Date, [int] FROM t", ["Date", "[int]", "t"]),
        ("CREATE TABLE t (Date DATE, [date] [date], Text TEXT)", ["t", "Date", "[date]", "Text"]),
        ("DECLARE @Date DATE, @Money AS MONEY", ["Date", "Money"]),
        # Quoted words.
        ("SELECT [Order], [Select] FROM [Group]", ["[Order]", "[Select]", "[Group]"]),
        ("SELECT a FROM t JOIN u ON [Primary] = 1", ["a", "t", "u", "[Primary]"]),
        ("CREATE INDEX IX ON [Primary] (a)", ["IX", "[Primary]", "a"]),
    ],
)
def test_a_word_in_the_position_of_a_name_is_a_name(sql: str, names: list[str]):
    """Any name missing here would reach the LLM."""
    assert _names(sql) == names


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT LOG(1), LEN('a') + ABS(-1)",
        "SELECT TOP 5 LEN('a')",
        "SELECT TOP (5) LEN('a')",
        "SELECT TOP (5) PERCENT LEN('a')",
        "SELECT 1 ORDER BY SUM(1)",
        "SELECT 1 FROM STRING_SPLIT('a,b', ',')",
        "SELECT 1 FROM OPENJSON('[]')",
        "SELECT CAST(1 AS INT), TRY_CAST(1 AS [nvarchar](max)), CONVERT(DATE, '', 112)",
        "SELECT DATEADD(DAY, 1, GETDATE()), DATEDIFF(minute, '', '')",
        "BEGIN TRY SELECT 1 END TRY BEGIN CATCH THROW END CATCH",
        "IF 1 = 1 THROW 50001, 'x', 1",
        "SET NOCOUNT, XACT_ABORT ON",
        "SET TRANSACTION ISOLATION LEVEL READ UNCOMMITTED",
        "WAITFOR TIME '23:00'",
        "WAITFOR DELAY '00:00:05'",
        "SELECT 1\nGO 5\nSELECT 2\n  go\n",
        "SELECT SUM(1) OVER (ORDER BY (SELECT 1) ROWS BETWEEN 1 PRECEDING AND UNBOUNDED FOLLOWING)",
        "SELECT 1 ORDER BY 1 OFFSET 5 ROWS FETCH NEXT 1 ROW ONLY",
        "SELECT 1 FOR JSON PATH",
        "SELECT 1 FOR XML PATH(''), TYPE",
        "SELECT @@ROWCOUNT, $IDENTITY, $1250.75",
        "SELECT 1 OPTION (RECOMPILE, MAXDOP 1)",
        "SELECT 1 FROM sys.tables WITH (NOLOCK)",
        "SELECT 1 FROM INFORMATION_SCHEMA.COLUMNS",
        "EXEC sp_executesql N''",
        "SELECT STRING_AGG(1, ',') WITHIN GROUP (ORDER BY 1)",
        "SELECT GETDATE() AT TIME ZONE 'UTC'",
        "SET DATEFIRST 1",
        "SET LOCK_TIMEOUT -1",
        "SET DEADLOCK_PRIORITY LOW",
    ],
)
def test_a_word_in_the_position_of_a_keyword_is_kept(sql: str):
    assert _names(sql) == []


def test_next_value_for_is_kept_and_its_sequence_is_a_name():
    assert _names("SELECT NEXT VALUE FOR dbo.OrderIds") == ["OrderIds"]


def test_kept_words_say_which_rule_kept_them():
    sql = "SELECT LEN(CAST(a AS INT)) FROM dbo.Log WITH (NOLOCK)"
    tokens = tokenize(sql, Dialect.TSQL)
    rules = {source_text(sql, tokens[w.index]): w.rule for w in classify(sql, tokens)}
    assert rules["SELECT"] == Rule.RESERVED
    assert rules["LEN"] == Rule.FUNCTION
    assert rules["INT"] == Rule.TYPE
    assert rules["NOLOCK"] == Rule.CONTEXTUAL
    assert rules["dbo"] == Rule.SYSTEM
    assert rules["Log"] is None


def test_words_on_the_users_keep_list_are_kept_in_any_casing_and_quoting():
    sql = "SELECT Region, [region], REGION, Other FROM t"
    tokens = tokenize(sql, Dialect.TSQL)
    words = classify(sql, tokens, keep=frozenset({"region"}))
    kept = [source_text(sql, tokens[w.index]) for w in words if w.rule == Rule.USER]
    assert kept == ["Region", "[region]", "REGION"]


def test_a_renamed_word_that_might_be_structural_is_flagged_for_the_report():
    sql = "SELECT Date, x.value('a', 'int'), Region FROM dbo.Log s"
    tokens = tokenize(sql, Dialect.TSQL)
    flagged = [
        source_text(sql, tokens[w.index]) for w in classify(sql, tokens) if w.maybe_structural
    ]
    assert flagged == ["Date", "value", "Log"]


def test_every_word_token_is_judged_exactly_once(script: Script):
    """A word the rules skip would pass through unseen."""
    if script.dialect != Dialect.TSQL:
        pytest.skip("Hive arrives in milestone 3")
    sql = script.sql
    tokens = tokenize(sql, script.dialect)
    judged = [word.index for word in classify(sql, tokens)]
    assert judged == sorted(set(judged))
    for index in set(range(len(tokens))) - set(judged):
        text = source_text(sql, tokens[index])
        is_value = text[0].isdigit() or text[-1] == "'"
        is_money = text[0] == "$" and text[1:].isdigit()
        assert is_value or is_money or not any(c.isalnum() for c in text), text
