"""Which words are names and which are kept: decision record 0010, section 1."""

import re
from collections.abc import Iterable
from functools import cache
from importlib.resources import files
from itertools import cycle, islice, pairwise
from pathlib import Path
from random import Random

import pytest
from sqlglot.tokens import Token

from sql_obfuscator import word_rules
from sql_obfuscator.tokens import Dialect, source_text, tokenize
from sql_obfuscator.word_rules import RESERVED, Rule, classify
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
        # A column named like a table hint does not turn a function into a table.
        ("SELECT LOG(Snapshot) FROM t", ["Snapshot", "t"]),
        ("SELECT ABS(Nowait), MAX(Snapshot) FROM t", ["Nowait", "Snapshot", "t"]),
        ("SELECT 1 FROM t WHERE LEN(Snapshot) > 1", ["t", "Snapshot"]),
        ("SELECT 1 FROM t JOIN Log (NOLOCK) ON 1 = 1", ["t", "Log"]),
        ("INSERT TOP (5) Log (Id) SELECT 1", ["Log", "Id"]),
        # Rules that look at a neighbour which can be a name itself.
        ("SELECT a FROM t WHERE Data_Compression = Page", ["a", "t", "Data_Compression", "Page"]),
        ("INSERT INTO Datepart (Day, Month) VALUES (1, 2)", ["Datepart", "Day", "Month"]),
        ("EXEC Throw 1", ["Throw"]),
        ("SELECT 1 FROM Catch Throw", ["Catch", "Throw"]),
        ("CREATE TABLE t (Output Deleted.x)", ["t", "Output", "Deleted", "x"]),
        ("DECLARE @Output Deleted.x", ["Output", "Deleted", "x"]),
        ("CREATE TABLE Parse (a INT, b AS Date)", ["Parse", "a", "b", "Date"]),
        ("ALTER TABLE t ADD CONSTRAINT c DEFAULT (1) FOR Json", ["t", "c", "Json"]),
        (
            "CREATE TRIGGER r ON Deleted.Log AFTER DELETE AS SELECT 1 FROM deleted",
            ["r", "Deleted", "Log"],
        ),
        (
            "SELECT Textimage_On [PRIMARY], Other FROM t",
            ["Textimage_On", "[PRIMARY]", "Other", "t"],
        ),
        ("CREATE TABLE t (a INT) ON [Archive]", ["t", "a", "[Archive]"]),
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
        ("DECLARE @t TABLE (Output INT, Out INT)", ["t", "Output", "Out"]),
        ("CREATE PROC p @a INT = 1 OUTPUT, @b INT OUT AS SELECT 1", ["p", "a", "b"]),
        ("MERGE INTO Using.Using AS Using USING s ON 1 = 1", ["Using", "Using", "Using", "s"]),
        ("MERGE Using USING (SELECT 1 AS a) AS s ON 1 = 1", ["Using", "a", "s"]),
        (
            "CREATE TRIGGER r ON t AFTER DELETE AS INSERT INTO Deleted.Log SELECT 1 FROM deleted",
            ["r", "t", "Deleted", "Log"],
        ),
        # Type words used as names.
        ("SELECT Date, [int] FROM t", ["Date", "[int]", "t"]),
        ("CREATE TABLE t (Date DATE, [date] [date], Text TEXT)", ["t", "Date", "[date]", "Text"]),
        ("DECLARE @Date DATE, @Money AS MONEY", ["Date", "Money"]),
        ("DECLARE @x [date].[CustomerType]", ["x", "[date]", "[CustomerType]"]),
        ("CREATE TABLE t (x Date.CustomerType)", ["t", "x", "Date", "CustomerType"]),
        ("SELECT CAST(a AS Date.CustomerType)", ["a", "Date", "CustomerType"]),
        # A constraint or index in a column list is not a column with a type.
        ("CREATE TABLE t (a INT, CONSTRAINT [date] PRIMARY KEY (a))", ["t", "a", "[date]", "a"]),
        ("CREATE TABLE t (a INT, CONSTRAINT Date UNIQUE (a))", ["t", "a", "Date", "a"]),
        ("CREATE TABLE t (CONSTRAINT [int] CHECK (a > 1), a INT)", ["t", "[int]", "a", "a"]),
        ("CREATE TABLE t (a INT CONSTRAINT [date] DEFAULT 1)", ["t", "a", "[date]"]),
        ("CREATE TABLE t (a INT, INDEX [date] (a))", ["t", "a", "[date]", "a"]),
        ("DECLARE @t TABLE (a INT, INDEX Time (a))", ["t", "a", "Time", "a"]),
        ("ALTER TABLE t ADD CONSTRAINT [date] UNIQUE (a)", ["t", "[date]", "a"]),
        ("ALTER TABLE t ADD a INT, CONSTRAINT Date UNIQUE (a)", ["t", "a", "Date", "a"]),
        ("ALTER TABLE t WITH CHECK ADD CONSTRAINT [xml] CHECK (a > 1)", ["t", "[xml]", "a"]),
        ("ALTER TABLE t ADD INDEX [date] (a)", ["t", "[date]", "a"]),
        ("ALTER TABLE t DROP CONSTRAINT [date]", ["t", "[date]"]),
        ("CREATE TABLE t ([constraint] [date], [index] INT)", ["t", "[constraint]", "[index]"]),
        # Not XML methods: these could be the user's own functions.
        ("SELECT dbo.value('a', 'int')", ["value"]),
        ("SELECT s.Value('a', 'int')", ["s", "Value"]),
        ("SELECT s.[value]('a', 'int')", ["s", "[value]"]),
        ("SELECT s.value('a', 'Customers')", ["s", "value"]),
        ("SELECT s.value('a'), s.value(1, 'int')", ["s", "value", "s", "value"]),
        ("SELECT s.value('a', 'int', 1), s.value", ["s", "value", "s", "value"]),
        ("SELECT value('a', 'int'), exist('a')", ["value", "exist"]),
        ("SELECT s.query(1), s.exist('a', 'b')", ["s", "query", "s", "exist"]),
        ("SELECT a FROM s.nodes('a') AS b", ["a", "s", "nodes", "b"]),
        ("SELECT s.modify('a')", ["s", "modify"]),
        # Not the parameters of sp_executesql itself.
        ("EXEC sp_Secret @stmt = 1, @params = 2", ["sp_Secret", "stmt", "params"]),
        ("DECLARE @stmt INT, @params INT", ["stmt", "params"]),
        ("EXEC sp_executesql @stmt, @params, @stmt = 1", ["stmt", "params", "stmt"]),
        ("EXEC sp_executesql N'', N'', @params = 1", ["params"]),
        ("EXEC sp_executesql @stmt = @stmt, @params = @params", ["stmt", "params"]),
        # Quoted words.
        ("SELECT [Order], [Select] FROM [Group]", ["[Order]", "[Select]", "[Group]"]),
        ("SELECT a FROM t JOIN u ON [Primary] = 1", ["a", "t", "u", "[Primary]"]),
        ("CREATE INDEX IX ON [Primary] (a)", ["IX", "[Primary]", "a"]),
    ],
)
def test_a_word_in_the_position_of_a_name_is_a_name(sql: str, names: list[str]):
    """Any name missing here would reach the LLM."""
    assert _names(sql) == names


KEYWORD_POSITIONS = [
    "SELECT LOG(1), LEN('a') + ABS(-1)",
    "SELECT TOP 5 LEN('a')",
    "SELECT TOP (5) LEN('a')",
    "SELECT TOP (5) PERCENT LEN('a')",
    "SELECT 1 ORDER BY SUM(1)",
    "SELECT 1 FROM STRING_SPLIT('a,b', ',')",
    "SELECT 1 FROM OPENJSON('[]')",
    "SELECT CAST(1 AS INT), TRY_CAST(1 AS [nvarchar](max)), CONVERT(DATE, '', 112)",
    "SELECT PARSE('1' AS INT), TRY_PARSE('1' AS DATE)",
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
    "SELECT 1 FOR XML AUTO, ELEMENTS",
    "SELECT 1 OPTION (RECOMPILE, MAXDOP 1)",
    "SELECT 1 FROM sys.tables WITH (NOLOCK)",
    "SELECT 1 FROM INFORMATION_SCHEMA.COLUMNS",
    "EXEC sp_executesql N''",
    "SELECT STRING_AGG(1, ',') WITHIN GROUP (ORDER BY 1)",
    "SELECT GETDATE() AT TIME ZONE 'UTC'",
    "SET DATEFIRST 1",
    "SET LOCK_TIMEOUT -1",
    "SET DEADLOCK_PRIORITY LOW",
    "SELECT CAST('' AS XML).value('(/a)[1]', 'nvarchar(10)')",
    "EXEC sp_executesql @stmt = N'', @params = N''",
    "EXECUTE [sys].[sp_executesql] N'', @params = N''",
]


@pytest.mark.parametrize("sql", KEYWORD_POSITIONS)
def test_a_word_in_the_position_of_a_keyword_is_kept(sql: str):
    assert _names(sql) == []


def test_xml_methods_are_kept_and_what_they_are_called_on_is_a_name():
    sql = (
        "SELECT x.n.value('(a/text())[1]', N'[decimal](9, 2)'), t.Doc.query('/a') "
        "FROM t CROSS APPLY t.Doc.nodes('/a') AS x(n), @d.nodes('/b') y (m) "
        "WHERE Doc.exist('/a') = 1"
    )
    expected = ["x", "n", "t", "Doc", "t", "t", "Doc", "x", "n", "d", "y", "m", "Doc"]
    assert _names(sql) == expected
    assert _names("UPDATE t SET a = 1, Doc.modify('x')") == ["t", "a", "Doc"]
    assert _names("SET @d.modify('x')") == ["d"]


def test_next_value_for_is_kept_and_its_sequence_is_a_name():
    assert _names("SELECT NEXT VALUE FOR dbo.OrderIds") == ["OrderIds"]


def test_every_word_the_rules_mention_is_in_the_word_lists():
    """The tests below draw on the lists, so a word found only in the code goes untested."""
    source = Path(word_rules.__file__).parent
    code = "".join((source / f"{name}.py").read_text("utf-8") for name in ("word_rules", "clauses"))
    literals = re.findall(r'"([A-Z_ ]+)"', code)
    mentioned = {word for literal in literals for word in literal.split()}
    listed = word_rules.STRUCTURAL_WORDS | RESERVED | set(_structural_words())
    assert mentioned - listed == {"DBO", "SYS", "INFORMATION_SCHEMA", "SP_EXECUTESQL"}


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


def test_whitespace_inside_a_quoted_name_matters_for_the_keep_list():
    sql = "SELECT [Customer  Name], [Customer Name] FROM t"
    tokens = tokenize(sql, Dialect.TSQL)
    for entry, expected in (("customer name", 3), ("customer  name", 1)):
        words = classify(sql, tokens, keep=frozenset({entry}))
        assert [w.index for w in words if w.rule == Rule.USER] == [expected]


def test_a_renamed_word_that_might_be_structural_is_flagged_for_the_report():
    sql = "SELECT Date, x.value('a'), Region FROM dbo.Log s"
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


@cache
def _names_of_all_scripts() -> list[tuple[Script, str, list[Token]]]:
    result = []
    for script in all_scripts():
        if script.dialect == Dialect.TSQL:
            sql = script.sql
            tokens = tokenize(sql, script.dialect)
            names = [tokens[word.index] for word in classify(sql, tokens) if word.rule is None]
            result.append((script, sql, names))
    return result


@pytest.mark.parametrize(
    "disguise",
    ["Date", "Log", "Rank", "Deleted", "Inserted", "Level", "Target", "Output", "Snapshot", "Day"]
    + ["Matched", "Next", "Rows", "Time", "Type", "Max", "Path", "Nocount", "Throw", "Apply"]
    + ["Nolock", "Persisted", "Include", "Using", "Partition", "Try", "Catch", "String_Split"]
    + ["[date]", "[int]", "[Log]", "[Order]", "[Primary]", "[Select]"],
)
def test_a_name_stays_a_name_when_it_looks_structural(disguise: str):
    """Every name of every script in turn looks like a keyword, type or function.

    ``Go`` is not tried: alone on a line, SSMS and sqlcmd read it as the batch separator too.
    Script 33 is a trigger with table aliases. An alias ``Deleted`` cannot be told from the
    trigger's own table ``deleted`` there, which is a known limit.
    """
    leaks = []
    for script, sql, names in _names_of_all_scripts():
        if disguise in ("Deleted", "Inserted") and script.path.name.startswith("33"):
            continue
        parts, starts, position, length = [], set(), 0, 0
        for token in names:
            # Names cannot be quoted after a sigil or in $(variable).
            after_sigil = sql[token.start - 1 : token.start] in ("@", "#")
            after_sigil = after_sigil or sql[token.start - 2 : token.start] == "$("
            new = disguise.strip("[]") if after_sigil else disguise
            between = sql[position : token.start]
            starts.add(length + len(between))
            parts += [between, new]
            length += len(between) + len(new)
            position = token.end + 1
        disguised = "".join(parts) + sql[position:]
        tokens = tokenize(disguised, script.dialect)
        for word in classify(disguised, tokens):
            start = tokens[word.index].start
            if word.rule and start in starts:
                line = disguised.count("\n", 0, start)
                leaks.append(f"{script.path.name[:2]} {word.rule}: {disguised.splitlines()[line]}")
    assert not leaks, f"{len(leaks)} kept, such as {leaks[:12]}"


NAME_POSITIONS = (Path(__file__).parent / "name_positions.txt").read_text("utf-8").splitlines()
"""T-SQL statements, one per line, with ``~`` wherever a user's name stands."""


def _structural_words() -> list[str]:
    """Every word of the shipped lists that a user could also choose as a name."""
    lists = files("sql_obfuscator.wordlists").iterdir()
    words = {
        word
        for path in lists
        if path.name.endswith(".txt") and path.stem not in ("adjectives", "animals")
        for word in path.read_text("utf-8").split()
        # System procedures and schemas are known by their name alone.
        if word.replace("_", "").isalnum() and not word.startswith(("SP_", "XP_"))
    }
    words |= word_rules.XML_METHODS | {"STMT", "PARAMS"}
    return sorted(words - {"DBO", "SYS", "INFORMATION_SCHEMA"})


def _fill(statement: str, words: Iterable[str], random: Random) -> tuple[str, set[int]]:
    """``statement`` with the next of ``words`` in each name position, and where they start."""
    parts = statement.split("~")
    sql, starts = parts[0], set()
    for part, word in zip(parts[1:], words, strict=False):
        starts.add(len(sql))
        # The XML methods are recognised in lower case only.
        cased = word.lower() if word in word_rules.XML_METHODS else word.title()
        if sql.endswith(("@", "#")):  # no quotes after a sigil, so no reserved word either
            sql += "Log" if word in RESERVED else cased
        elif word in RESERVED or random.random() < 0.3:
            sql += f"[{cased}]"
        else:
            sql += cased
        sql += part
    return sql, starts


def _kept_names(sql: str, starts: set[int]) -> list[str]:
    tokens = tokenize(sql, Dialect.TSQL)
    return [
        f"{source_text(sql, tokens[word.index])} ({word.rule}) in {sql}"
        for word in classify(sql, tokens)
        if word.rule and tokens[word.index].start in starts
    ]


@pytest.mark.parametrize("seed", range(4))
def test_a_name_position_is_recognised_whatever_word_stands_there(seed: int):
    random = Random(seed)
    words = _structural_words()
    leaks = []
    for statement in NAME_POSITIONS * 20:
        sql, starts = _fill(statement, iter(lambda: random.choice(words), None), random)
        leaks += _kept_names(sql, starts)
    assert not leaks, f"{len(leaks)} names kept, such as {leaks[:5]}"


@cache
def _neighbours() -> list[tuple[str, str]]:
    """Pairs of structural words that follow each other in real T-SQL.

    The first is never reserved: as a name it would be quoted, and no rule trusts that.
    """
    scripts = [script.sql for script in all_scripts() if script.dialect == Dialect.TSQL]
    statements = [line.replace("~", "") for line in NAME_POSITIONS]
    known = set(_structural_words())
    pairs = set()
    for sql in [*scripts, *statements, *KEYWORD_POSITIONS]:
        texts = [source_text(sql, t).upper().strip("[]") for t in tokenize(sql, Dialect.TSQL)]
        pairs.update(pairwise(text for text in texts if text[0].isalpha()))
    return sorted((a, b) for a, b in pairs if a in known - RESERVED and b in known)


@pytest.mark.parametrize("offset", [0, 1])
def test_two_names_that_are_neighbours_in_real_sql_are_still_names(offset: int):
    """The dangerous names come in pairs, such as ``Data_Compression = Page``."""
    random = Random(offset)
    leaks = []
    for pair in _neighbours():
        for statement in NAME_POSITIONS:
            words = islice(cycle(pair), offset, None)
            leaks += _kept_names(*_fill(statement, words, random))
    assert not leaks, f"{len(leaks)} names kept, such as {leaks[:5]}"
