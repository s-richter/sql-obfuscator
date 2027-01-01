"""Where the clauses of a script are, as far as the word rules need to know.

``find_clauses`` walks the script and records token positions. A position is recorded only
when the words around it prove the clause; anything unrecognised records nothing, so the
words there are treated as names.
"""

from collections import Counter
from dataclasses import dataclass, field

from sql_obfuscator.script_view import ScriptView
from sql_obfuscator.words import load_word_set

FOR_OPTIONS = load_word_set("for_options")
CURSOR_OPTIONS = load_word_set("cursor_options")
MODULE_OPTIONS = load_word_set("module_options")
ISOLATION_LEVELS = load_word_set("isolation_levels")

_STARTER_WORDS = (
    "ALTER BEGIN BREAK CLOSE COMMIT CONTINUE CREATE DEALLOCATE DECLARE DELETE DENY DROP ELSE END "
    "EXEC EXECUTE FETCH GOTO GRANT IF INSERT MERGE OPEN PRINT RAISERROR RETURN REVOKE ROLLBACK "
    "SAVE SELECT SET THROW TRUNCATE UPDATE USE WAITFOR WHILE WITH"
)
STATEMENT_STARTERS = frozenset(_STARTER_WORDS.split())
_STARTER_WORDS_AND_AS = STATEMENT_STARTERS | {"AS", "WHEN", "THEN", "AND", "OR", "NOT", "CASE"}
_FROM_LIST_ENDS = STATEMENT_STARTERS | frozenset(
    ["WHERE", "GROUP BY", "ORDER BY", "GROUP", "ORDER", "HAVING", "UNION", "EXCEPT", "INTERSECT"]
    + ["FOR", "OPTION", "WINDOW"]
)
_JOINS_END = STATEMENT_STARTERS - {"MERGE", "WITH"}
_OUTPUT_CLAUSE_ENDS = STATEMENT_STARTERS | {"INTO", "VALUES", "FROM", "WHERE", "OPTION"}
_AFTER_PERSISTED = frozenset(
    ["", ",", ")", ";", "NOT", "NULL", "CONSTRAINT", "PRIMARY KEY", "PRIMARY", "UNIQUE", "CHECK"]
    + ["FOREIGN KEY", "FOREIGN", "REFERENCES", "GO"]
)
_TABLE_CONSTRAINT_STARTERS = frozenset(
    ["CONSTRAINT", "INDEX", "PRIMARY", "UNIQUE", "FOREIGN", "CHECK", "DEFAULT"]
)
_FOR_MODES = frozenset(["PATH", "AUTO", "RAW", "EXPLICIT"])
_MODULE_KINDS = {
    "PROC": "procedure",
    "PROCEDURE": "procedure",
    "FUNCTION": "function",
    "TRIGGER": "trigger",
    "VIEW": "view",
}


@dataclass
class Clauses:
    type_slots: set[int] = field(default_factory=set)
    """Where the type of a variable, parameter or column stands."""
    computed_columns: set[int] = field(default_factory=set)
    """The ``AS`` of each computed column."""
    persisted: set[int] = field(default_factory=set)
    output_parameters: set[int] = field(default_factory=set)
    """``OUTPUT``, ``OUT`` or ``READONLY`` behind a parameter or an argument."""
    join_conditions: set[int] = field(default_factory=set)
    """Each ``ON`` that belongs to a ``JOIN`` or ``MERGE``."""
    from_commas: set[int] = field(default_factory=set)
    after_top: set[int] = field(default_factory=set)
    """The first token behind ``TOP n [PERCENT] [WITH TIES]``."""
    trigger_batches: set[int] = field(default_factory=set)
    """Every token that follows ``CREATE TRIGGER`` or ``ALTER TRIGGER`` up to ``GO``."""
    module_headers: dict[int, str] = field(default_factory=dict)
    """Tokens between ``CREATE <module>`` and its body, with the kind of module."""
    module_options: set[int] = field(default_factory=set)
    output_clauses: set[int] = field(default_factory=set)
    keywords: set[int] = field(default_factory=set)
    """Contextual keywords proved by a whole phrase, such as ``OFFSET ... FETCH``."""


def find_clauses(view: ScriptView) -> Clauses:
    clauses = Clauses()
    _find_from_lists_and_joins(view, clauses)
    _find_module_headers(view, clauses)
    for i in range(len(view)):
        finder = _FINDERS.get(view.upper(i))
        if finder:
            finder(view, i, clauses)
    return clauses


def starts_output_clause(view: ScriptView, i: int, clauses: Clauses) -> bool:
    """``OUTPUT`` before ``inserted.``, ``deleted.`` or ``$action``.

    Not a column or variable called Output whose type is in a schema called Deleted.
    """
    if view.upper(i - 1) in ("@", "#", ".") or i + 1 in clauses.type_slots:
        return False
    following = view.upper(i + 1)
    if following == "$ACTION":
        return True
    return following in ("INSERTED", "DELETED") and view.upper(i + 2) == "."


def _find_from_lists_and_joins(view: ScriptView, clauses: Clauses) -> None:
    open_from_lists: set[int] = set()
    pending_joins: Counter[int] = Counter()
    for i in range(len(view)):
        word, level = view.upper(i), view.parent[i]
        if word == ";" or i in view.go_separators:
            open_from_lists.clear()
            pending_joins.clear()
            continue
        if word in _FROM_LIST_ENDS:
            open_from_lists.discard(level)
        if word in _JOINS_END:
            pending_joins[level] = 0
        if word == "FROM":
            open_from_lists.add(level)
        elif word == "," and level in open_from_lists:
            clauses.from_commas.add(i)
        elif word in ("JOIN", "MERGE"):
            pending_joins[level] += 1
        elif word == "ON" and pending_joins[level]:
            pending_joins[level] -= 1
            clauses.join_conditions.add(i)


def _find_module_headers(view: ScriptView, clauses: Clauses) -> None:
    in_trigger = False
    for i in range(len(view)):
        if i in view.go_separators:
            in_trigger = False
        if in_trigger:
            clauses.trigger_batches.add(i)
        kind = _MODULE_KINDS.get(view.upper(i))
        if kind and view.upper(i - 1) in ("CREATE", "ALTER"):
            in_trigger = in_trigger or kind == "trigger"
            _read_module_header(view, i, kind, clauses)


def _read_module_header(view: ScriptView, start: int, kind: str, clauses: Clauses) -> None:
    in_options = False
    for i in range(start + 1, len(view)):
        word = view.upper(i)
        if i in view.go_separators or word in (";", "BEGIN", "RETURN"):
            return
        if word == "AS" and _ends_module_header(view, i):
            return
        clauses.module_headers[i] = kind
        if word == "WITH":
            in_options = True
        elif in_options and word in MODULE_OPTIONS:
            clauses.module_options.add(i)
        elif word != ",":
            in_options = False


def _ends_module_header(view: ScriptView, i: int) -> bool:
    is_execute_as = view.upper(i - 1) in ("EXEC", "EXECUTE")
    is_parameter_type = view.upper(i - 2) == "@"
    return not is_execute_as and not is_parameter_type


def _declare(view: ScriptView, start: int, clauses: Clauses) -> None:
    _read_variables(view, start + 1, clauses)


def _procedure(view: ScriptView, i: int, clauses: Clauses) -> None:
    if view.upper(i - 1) not in ("CREATE", "ALTER"):
        return
    after_name = view.skip_name(i + 1)
    if view.upper(after_name) == "(":
        after_name += 1
    _read_variables(view, after_name, clauses)


def _read_variables(view: ScriptView, i: int, clauses: Clauses) -> None:
    """``@name [AS] type [...], ...`` of a ``DECLARE`` or a parameter list."""
    while view.upper(i) == "@":
        type_at = i + 2
        if view.upper(type_at) == "AS":
            type_at += 1
        clauses.type_slots.add(type_at)
        end = _skip_to_next_item(view, type_at + 1)
        # Only the last word of the parameter: a table variable can have a column Output.
        if view.upper(end - 1) in ("OUTPUT", "OUT", "READONLY") and end - 1 > type_at:
            clauses.output_parameters.add(end - 1)
        if view.upper(end) != ",":
            return
        i = end + 1


def _skip_to_next_item(view: ScriptView, i: int) -> int:
    """The index of the comma or of whatever ends the list, starting inside an item."""
    case_depth = 0
    while i < len(view):
        word = view.upper(i)
        if word == "CASE":
            case_depth += 1
        elif word == "END" and case_depth:
            case_depth -= 1
        elif (
            word in (",", ")", ";", "AS")
            or i in view.go_separators
            or (word in STATEMENT_STARTERS and not case_depth)
        ):
            return i
        i = view.skip_group(i)
    return i


def _alter_table(view: ScriptView, i: int, clauses: Clauses) -> None:
    if view.upper(i - 1) != "ALTER":
        return
    action = view.skip_name(i + 1)
    if view.upper(action) == "WITH":
        action += 2  # WITH CHECK, WITH NOCHECK
    if view.upper(action) == "ALTER" and view.upper(action + 1) == "COLUMN":
        clauses.type_slots.add(action + 3)
    elif view.upper(action) == "ADD":
        _read_columns(view, action + 1, clauses)


def _read_columns(view: ScriptView, i: int, clauses: Clauses) -> None:
    """``name type [...], ...`` behind ``ADD``, without parentheses."""
    while i < len(view):
        _read_column(view, i, clauses)
        i = i + 1
        while i < len(view):
            i = _skip_to_next_item(view, i)
            if view.upper(i) != "AS":
                break
            i += 1
        if view.upper(i) != ",":
            return
        i += 1


def _read_column(view: ScriptView, i: int, clauses: Clauses) -> None:
    """The column definition, if any, that starts at ``i``."""
    if not view.is_word(i) or _starts_table_constraint(view, i):
        return
    if view.upper(i + 1) == "AS":
        clauses.computed_columns.add(i + 1)
        _find_persisted(view, i + 2, clauses)
    else:
        clauses.type_slots.add(i + 1)


def _starts_table_constraint(view: ScriptView, i: int) -> bool:
    """``CONSTRAINT name ...``, ``INDEX name ...`` or ``PRIMARY KEY ...`` in place of a column."""
    return not view.is_quoted(i) and view.upper(i).split()[0] in _TABLE_CONSTRAINT_STARTERS


def _find_persisted(view: ScriptView, i: int, clauses: Clauses) -> None:
    while i < len(view) and view.upper(i) not in (",", ")", ";"):
        if view.upper(i) == "PERSISTED" and _can_follow_expression(view, i):
            clauses.persisted.add(i)
        i = view.skip_group(i)


def _can_follow_expression(view: ScriptView, i: int) -> bool:
    before = view.upper(i - 1)
    is_operand = before == ")" or view.is_number(i - 1)
    is_operand = is_operand or (view.is_word(i - 1) and before not in _STARTER_WORDS_AND_AS)
    return is_operand and view.upper(i + 1) in _AFTER_PERSISTED


def _parenthesis(view: ScriptView, i: int, clauses: Clauses) -> None:
    if not _opens_column_definitions(view, i):
        return
    end = view.closing.get(i, len(view))
    item = i + 1
    while item < end:
        _read_column(view, item, clauses)
        while item < end and view.upper(item) != ",":
            item = view.skip_group(item)
        item += 1


def _opens_column_definitions(view: ScriptView, i: int) -> bool:
    """``TABLE name (``, ``TABLE (``, a function's parameters or ``OPENJSON(...) WITH (``."""
    before = i - 1
    if view.upper(before) == "WITH":
        call = view.opening.get(before - 1)
        return call is not None and view.upper(call - 1) in ("OPENJSON", "OPENXML")
    if view.upper(before) != "TABLE":
        before = view.name_start(before) - 1
    return view.upper(before) == "TABLE"


def _function(view: ScriptView, i: int, clauses: Clauses) -> None:
    if view.upper(i - 1) not in ("CREATE", "ALTER"):
        return
    after_name = view.skip_name(i + 1)
    if view.upper(after_name) == "(":
        _read_variables(view, after_name + 1, clauses)


def _top(view: ScriptView, i: int, clauses: Clauses) -> None:
    if view.upper(i - 1) not in ("SELECT", "DISTINCT", "ALL"):
        return  # INSERT TOP (5) Log (Id): a table follows, not an expression
    end = view.skip_group(i + 1)
    if view.upper(i + 1) == "@":
        end = i + 3
    if view.upper(end) == "PERCENT":
        end += 1
    if view.upper(end) == "WITH" and view.upper(end + 1) == "TIES":
        clauses.keywords.add(end + 1)
        end += 2
    clauses.after_top.add(end)


def _exec(view: ScriptView, i: int, clauses: Clauses) -> None:
    """``OUTPUT`` behind an argument of ``EXEC [@result =] procedure arguments``."""
    i += 1
    if view.upper(i) == "@" and view.upper(i + 2) == "=":
        i += 3
    if not view.is_word(i) and view.upper(i) != "@":
        return
    i = view.skip_name(i)
    while i < len(view):
        if view.upper(i) == "@" and view.upper(i + 2) == "=":
            i += 3
        is_variable = view.upper(i) == "@"
        i = view.skip_name(i) if is_variable else i + (2 if view.upper(i) == "-" else 1)
        if is_variable and view.upper(i) in ("OUTPUT", "OUT"):
            clauses.output_parameters.add(i)
            i += 1
        if view.upper(i) != ",":
            return
        i += 1


def _output(view: ScriptView, i: int, clauses: Clauses) -> None:
    if not starts_output_clause(view, i, clauses):
        return
    i += 1
    while i < len(view) and view.upper(i) != ";" and i not in view.go_separators:
        if view.upper(i) in _OUTPUT_CLAUSE_ENDS:
            return
        clauses.output_clauses.add(i)
        i += 1


def _merge(view: ScriptView, i: int, clauses: Clauses) -> None:
    level = view.parent[i]
    if view.upper(i + 1) in ("JOIN", "UNION"):  # a join hint, not the statement
        return
    for j in range(i + 1, len(view)):
        if view.upper(j) == ";" or j in view.go_separators:
            return
        if view.upper(j) != "USING" or view.parent[j] != level:
            continue
        # The target can be called Using as well: "MERGE INTO Using.Using AS Using USING s".
        is_target = view.upper(j - 1) in ("MERGE", "INTO", ".", "AS")
        if not is_target and view.upper(j + 1) not in (".", "AS", "USING"):
            clauses.keywords.add(j)
            return


def _set(view: ScriptView, i: int, clauses: Clauses) -> None:
    """``SET TRANSACTION ISOLATION LEVEL <level>``."""
    if [view.upper(i + k) for k in (1, 2, 3)] != ["TRANSACTION", "ISOLATION", "LEVEL"]:
        return
    clauses.keywords.update((i + 2, i + 3))
    level = i + 4
    while level < i + 6 and view.upper(level) in ISOLATION_LEVELS:
        clauses.keywords.add(level)
        level += 1


def _offset(view: ScriptView, i: int, clauses: Clauses) -> None:
    """``OFFSET n ROWS [FETCH NEXT m ROWS ONLY]``."""
    rows = _find_rows(view, i + 1)
    if rows is None or not _follows_order_by(view, i):
        return
    clauses.keywords.update((i, rows))
    if view.upper(rows + 1) != "FETCH" or view.upper(rows + 2) not in ("NEXT", "FIRST"):
        return
    rows_fetched = _find_rows(view, rows + 3)
    if rows_fetched is None or view.upper(rows_fetched + 1) != "ONLY":
        return
    clauses.keywords.update((rows + 2, rows_fetched, rows_fetched + 1))


def _follows_order_by(view: ScriptView, i: int) -> bool:
    level = view.parent[i]
    for j in range(i - 1, -1, -1):
        word = view.upper(j)
        if view.parent[j] != level:
            continue
        if word == "ORDER BY" or (word == "BY" and view.upper(j - 1) == "ORDER"):
            return True
        if word == ";" or word in STATEMENT_STARTERS - {"END"}:
            return False
    return False


def _find_rows(view: ScriptView, start: int) -> int | None:
    """The ``ROW`` or ``ROWS`` that ends the row count starting at ``start``."""
    if not (view.is_number(start) or view.upper(start) in ("@", "(")):
        return None
    i = view.skip_group(start)
    while i < len(view):
        word = view.upper(i)
        if word in ("ROW", "ROWS") and view.upper(i - 1) != "@":
            return i
        if word in (",", ";", ")") or word in STATEMENT_STARTERS:
            return None
        i = view.skip_group(i)
    return None


def _for(view: ScriptView, i: int, clauses: Clauses) -> None:
    """``FOR XML`` or ``FOR JSON`` with its mode and options.

    The mode is required. Without it the word is a name: ``DEFAULT (1) FOR Json``.
    """
    if view.upper(i + 1) not in ("XML", "JSON") or view.upper(i + 2) not in _FOR_MODES:
        return
    clauses.keywords.add(i + 1)
    i += 2
    while view.upper(i) in FOR_OPTIONS:
        while view.upper(i) in FOR_OPTIONS:
            clauses.keywords.add(i)
            i += 1
        if view.upper(i) == "(":
            i = view.skip_group(i)
        while view.upper(i) in FOR_OPTIONS:
            clauses.keywords.add(i)
            i += 1
        if view.upper(i) != ",":
            return
        i += 1


def _cursor(view: ScriptView, i: int, clauses: Clauses) -> None:
    """The options between ``CURSOR`` and ``FOR``."""
    options = []
    i += 1
    while view.upper(i) in CURSOR_OPTIONS:
        options.append(i)
        i += 1
    if view.upper(i) == "FOR":
        clauses.keywords.update(options)


_FINDERS = {
    "(": _parenthesis,
    "TABLE": _alter_table,
    "DECLARE": _declare,
    "PROC": _procedure,
    "PROCEDURE": _procedure,
    "FUNCTION": _function,
    "TOP": _top,
    "EXEC": _exec,
    "EXECUTE": _exec,
    "OUTPUT": _output,
    "MERGE": _merge,
    "SET": _set,
    "OFFSET": _offset,
    "FOR": _for,
    "CURSOR": _cursor,
}
