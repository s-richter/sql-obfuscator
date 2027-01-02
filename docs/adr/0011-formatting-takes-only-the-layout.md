---
status: accepted
---
# Formatting takes only the layout from sqlglot

sqlglot pretty-prints a statement, but only its line breaks, indentation and spacing are used. They are put around the original tokens, so formatting cannot change a word. This replaces the list of permitted differences in section 1 of record 0009 and the addition to it in section 5 of record 0010. Which statements are formatted (record 0005) stays as decided.

Record 0009 used sqlglot's own text and rejected a statement if a token differed beyond the list. On the test scripts that rejected little. But sqlglot also rewrites everyday T-SQL those scripts rarely contain, and each of these would have left the whole statement unformatted:

| Original | sqlglot writes |
|---|---|
| `a IS NOT NULL` | `NOT a IS NULL` |
| `a NOT IN (1, 2)`, `a NOT BETWEEN 1 AND 2` | `NOT a IN (1, 2)`, `NOT a BETWEEN 1 AND 2` |
| `a != 1` | `a <> 1` |
| `DATEDIFF(DAY, a, b)` | `DATEDIFF(DAY, CAST(a AS DATETIME2), CAST(b AS DATETIME2))` |
| `SYSDATETIME()` | `GETDATE()` |
| `TOP (5)` | `TOP 5` |
| `Total = SUM(a)` | `SUM(a) AS Total` |

## How it works

- A script is cut at `GO` and at semicolons outside parentheses. A procedure, function or trigger is one chunk and stays as written until milestone 4. A plain statement in a `BEGIN ... END` block outside one is formatted and keeps its indentation.
- sqlglot gets the statement without its comments. The tokens of its output are lined up with the original ones; a token without a counterpart keeps its own spacing. Comments stay where they were: behind the code on their line, or on a line of their own.
- The result is read again and must have exactly the original tokens and comments. Only white space and the letter case of reserved words, which are written in upper case, may differ. Otherwise the statement stays as written and is listed in the report. This catches a column called `Go`, which would end up alone on a line and become a batch separator.
- A statement that touches a sqlcmd directive or variable stays as written.

## Considered Options

- **Extending the list of permitted differences**: every entry is a rewrite that has to be proved harmless, and `SYSDATETIME()` to `GETDATE()` is not.
- **Changing what sqlglot generates**, construct by construct: the list is open-ended and can grow with every upgrade.

## Consequences

- The formatted script keeps `INT`, `[int]`, `!=` and `--` comments as the user wrote them, and no alias is added.
- A wrong reading by sqlglot can only cause an odd line break.
- Evidence: of the 210 plain statements in the T-SQL scripts that are neither in a module nor touch sqlcmd, 198 are formatted. sqlglot cannot read the other 12: nine `MERGE` statements, which end in `OUTPUT ... INTO schema.table (columns)`; one `CREATE TABLE` with `TEXTIMAGE_ON`; one query with `STRING_AGG(DISTINCT ...)`; and one query with no semicolon before the next statement.
- Statements without semicolons between them are not formatted, as before.
- Lining up takes quadratic time where the two texts differ. A statement with more than 3,000 tokens in that stretch stays as written.
