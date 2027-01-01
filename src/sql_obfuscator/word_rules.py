"""Decides for every word of a T-SQL script whether it is a name or is kept.

The rules are those of docs/adr/0010, section 1. A word is a name unless the words around it
prove otherwise: keeping a name by mistake is a leak, hiding a keyword is only confusing.
So every rule below asks for proof, and none of them is a fallback. The only words kept for
their text alone are unquoted reserved words.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum

from sqlglot.tokens import Token

from sql_obfuscator.clauses import Clauses, find_clauses, starts_output_clause
from sql_obfuscator.script_view import TOP_LEVEL, ScriptView
from sql_obfuscator.words import load_word_set

RESERVED = load_word_set("reserved")
"""Microsoft's documented list. A wrong entry leaks by itself: no other rule checks these."""
FUNCTIONS = load_word_set("functions")
TABLE_FUNCTIONS = load_word_set("table_functions")
TYPES = load_word_set("types")
SET_OPTIONS = load_word_set("set_options")
SET_VALUE_OPTIONS = load_word_set("set_value_options")
TABLE_HINTS = load_word_set("table_hints")
QUERY_HINTS = load_word_set("query_hints")
INDEX_OPTIONS = load_word_set("index_options")
INDEX_OPTION_VALUES = load_word_set("index_option_values")
DATE_PARTS = load_word_set("date_parts")
DATE_FUNCTIONS = load_word_set("date_functions")
PSEUDO_COLUMNS = load_word_set("pseudo_columns")
SYSTEM_VARIABLES = load_word_set("system_variables")
SYSTEM_OBJECTS = load_word_set("system_objects")
SYSTEM_PROCEDURES = load_word_set("system_procedures")
CONTEXTUAL_WORDS = load_word_set("contextual")

XML_METHODS = frozenset({"VALUE", "QUERY", "NODES", "EXIST", "MODIFY"})
_TYPE_IN_STRING = re.compile(r"N?'\s*\[?(\w+)")
STRUCTURAL_WORDS = FUNCTIONS | TABLE_FUNCTIONS | TYPES | CONTEXTUAL_WORDS | XML_METHODS
SYSTEM_SCHEMAS = frozenset({"SYS", "INFORMATION_SCHEMA"})

_OPERATORS = "= <> != < > <= >= + - * / % & | ^ ~ !"
_EXPRESSION_KEYWORDS = (
    "SELECT DISTINCT ALL WHERE AND OR NOT HAVING WHEN THEN ELSE CASE BETWEEN LIKE BY SET RETURN "
    "IF WHILE PRINT DEFAULT IN"
)
EXPRESSION_STARTERS = frozenset(f"( , {_OPERATORS} {_EXPRESSION_KEYWORDS}".split())


class Rule(StrEnum):
    """Why a word is kept."""

    RESERVED = "reserved"
    FUNCTION = "function"
    TYPE = "type"
    CONTEXTUAL = "contextual"
    SYSTEM = "system"
    FILEGROUP = "filegroup"
    USER = "user"


@dataclass(frozen=True)
class Word:
    index: int
    """The position of the word in the token list."""
    rule: Rule | None
    """Why the word is kept, or ``None`` if it is a name."""
    maybe_structural: bool
    """A name that might be a built-in, for the report."""


def classify(sql: str, tokens: list[Token], keep: frozenset[str] = frozenset()) -> list[Word]:
    """Judge every word of ``sql``, in token order.

    ``keep`` holds the lower-case entries of the user's ``keep.txt``.
    """
    view = ScriptView(sql, tokens)
    judge = _Judge(view, find_clauses(view), keep)
    return [judge.word(i) for i in range(len(view)) if view.is_word(i)]


class _Judge:
    def __init__(self, view: ScriptView, clauses: Clauses, keep: frozenset[str]) -> None:
        self.view = view
        self.clauses = clauses
        self.keep = keep
        self.contextual_rules: dict[str, Callable[[int], bool]] = {
            "GO": self._is_batch_separator,
            "TRY": self._is_try_or_catch,
            "CATCH": self._is_try_or_catch,
            "THROW": self._is_throw,
            "TIME": lambda i: self._follows_waitfor(i) or self._starts_at_time_zone(i - 1),
            "DELAY": self._follows_waitfor,
            "MATCHED": self._is_matched,
            "TARGET": self._follows_matched_by,
            "SOURCE": self._follows_matched_by,
            "APPLY": self._follows_cross_or_outer,
            "PARTITION": self._precedes_by,
            "PARTITION BY": lambda i: True,  # two words in one token, so never a name
            "GROUPING SETS": self._is_grouping_sets,
            "ROWS": self._is_frame_extent,
            "RANGE": self._is_frame_extent,
            "UNBOUNDED": self._is_unbounded,
            "PRECEDING": self._is_frame_bound,
            "FOLLOWING": self._is_frame_bound,
            "ROW": self._is_current_row,
            "NEXT": lambda i: self._is_fetch_direction(i) or self._starts_next_value_for(i),
            "PRIOR": self._is_fetch_direction,
            "FIRST": self._is_fetch_direction,
            "LAST": self._is_fetch_direction,
            "OUTPUT": self._is_output,
            "OUT": self._is_output_parameter,
            "READONLY": self._is_output_parameter,
            "INSERTED": self._is_trigger_table,
            "DELETED": self._is_trigger_table,
            "MAX": self._is_type_size,
            "INCLUDE": self._is_include,
            "NO": self._is_no_action,
            "ACTION": self._is_no_action,
            "RETURNS": self._is_returns,
            "AFTER": self._is_trigger_time,
            "INSTEAD": self._is_trigger_time,
            "TEXTIMAGE_ON": self._is_textimage_on,
            "TYPE": self._is_object_kind,
            "SEQUENCE": self._is_object_kind,
            "SYNONYM": self._is_object_kind,
            "ROLE": self._is_object_kind,
            "WITHIN": self._is_within_group,
            "AT": self._starts_at_time_zone,
            "ZONE": lambda i: self._starts_at_time_zone(i - 2),
            "VALUE": lambda i: self._starts_next_value_for(i - 1),
        }

    def word(self, i: int) -> Word:
        rule = self._rule(i)
        maybe_structural = (
            rule is None and not self.view.is_quoted(i) and self.view.upper(i) in STRUCTURAL_WORDS
        )
        return Word(i, rule, maybe_structural)

    def _rule(self, i: int) -> Rule | None:
        if self.view.bare(i).lower() in self.keep:
            return Rule.USER
        if self.view.is_quoted(i):
            return self._quoted_rule(i)
        return self._unquoted_rule(i)

    def _quoted_rule(self, i: int) -> Rule | None:
        if self._is_type(i):
            return Rule.TYPE
        if self.view.bare(i) in SYSTEM_SCHEMAS | {"DBO"}:
            return Rule.SYSTEM
        if self._is_system_object(i):
            return Rule.SYSTEM
        if self._is_primary_filegroup(i):
            return Rule.FILEGROUP
        return None

    def _unquoted_rule(self, i: int) -> Rule | None:
        view = self.view
        word, before = view.upper(i), view.upper(i - 1)
        if before == "@" and view.upper(i - 2) == "@":
            return Rule.SYSTEM if f"@@{word}" in SYSTEM_VARIABLES else None
        if before == "@" and self._is_executesql_parameter(i):
            return Rule.SYSTEM
        if before in ("@", "#") or self._is_sqlcmd_variable(i):
            return None
        if word.startswith("$"):
            return Rule.SYSTEM if word in PSEUDO_COLUMNS else None
        if before == ".":
            if self._is_xml_method(i):
                return Rule.FUNCTION
            return Rule.SYSTEM if word == "DBO" or self._is_system_object(i) else None
        if all(part in RESERVED for part in word.split()):
            return Rule.RESERVED
        if word in SYSTEM_SCHEMAS | {"DBO"} or self._is_system_procedure_call(i):
            return Rule.SYSTEM
        if self._is_type(i):
            return Rule.TYPE
        if self._is_function(i):
            return Rule.FUNCTION
        if self._is_contextual(i):
            return Rule.CONTEXTUAL
        return None

    # System objects and filegroups

    def _is_system_object(self, i: int) -> bool:
        view = self.view
        if view.upper(i - 1) != "." or view.bare(i - 2) not in SYSTEM_SCHEMAS:
            return False
        name = view.bare(i)
        return name in SYSTEM_OBJECTS or name in SYSTEM_PROCEDURES or name in TYPES

    def _is_system_procedure_call(self, i: int) -> bool:
        view = self.view
        if view.upper(i) not in SYSTEM_PROCEDURES or view.upper(i + 1) == ".":
            return False
        after_result = view.upper(i - 1) == "=" and view.upper(i - 4) in ("EXEC", "EXECUTE")
        return view.upper(i - 1) in ("EXEC", "EXECUTE") or after_result

    def _is_executesql_parameter(self, i: int) -> bool:
        """``@stmt =`` and ``@params =`` as the first and second argument of ``sp_executesql``.

        Every later argument belongs to the user's own statement.
        """
        view = self.view
        if view.upper(i + 1) != "=":
            return False
        if view.upper(i) == "STMT":
            return self._is_executesql(i - 2)
        if view.upper(i) != "PARAMS" or view.upper(i - 2) != ",":
            return False
        first = i - 3  # the statement: a string, or a variable of two tokens
        if view.upper(first - 1) == "@":
            first -= 1
        if view.upper(first - 1) == "=":
            first -= 3
        return self._is_executesql(first - 1)

    def _is_executesql(self, i: int) -> bool:
        return self.view.bare(i) == "SP_EXECUTESQL" and self._rule(i) is not None

    def _is_primary_filegroup(self, i: int) -> bool:
        view = self.view
        if view.bare(i) != "PRIMARY" or not self._follows_filegroup_keyword(i):
            return False
        following = view.upper(i + 1)
        ends = ("", ")", ";", ",", "ON", "TEXTIMAGE_ON", "WITH", "CREATE", "ALTER", "SET")
        return following in ends or i + 1 in view.go_separators

    def _follows_filegroup_keyword(self, i: int) -> bool:
        before = self.view.upper(i - 1)
        if before == "TEXTIMAGE_ON":  # can also be a column, with [PRIMARY] as its alias
            return self._is_textimage_on(i - 1)
        return before == "ON" and self.view.upper(i - 2) == ")"

    def _is_sqlcmd_variable(self, i: int) -> bool:
        return self.view.upper(i - 1) == "(" and self.view.upper(i - 2) == "$"

    # Type positions (record 0009, section 2)

    def _is_type(self, i: int) -> bool:
        if self.view.upper(i + 1) == ".":  # the schema of a user-defined type
            return False
        # A quoted word is a type only as a whole: [Text Table] is a name.
        bare = self.view.bare(i)
        parts = [bare] if self.view.is_quoted(i) else bare.split()
        if not any(part in TYPES for part in parts):
            return False
        if not all(part in TYPES or part in RESERVED for part in parts):
            return False
        return (
            i in self.clauses.type_slots
            or self._is_cast_target(i)
            or self._is_convert_target(i)
            or self._is_return_type(i)
            or self._is_ddl_base_type(i)
        )

    def _is_cast_target(self, i: int) -> bool:
        if self.view.upper(i - 1) != "AS" or not self._is_in_parentheses(i):
            return False
        call = self.view.parent[i] - 1
        is_cast = self.view.upper(call) in ("CAST", "TRY_CAST", "PARSE", "TRY_PARSE")
        return is_cast and self._is_function(call)

    def _is_convert_target(self, i: int) -> bool:
        return self.view.upper(i - 1) == "(" and self.view.upper(i - 2) in (
            "CONVERT",
            "TRY_CONVERT",
        )

    def _is_return_type(self, i: int) -> bool:
        return self.view.upper(i - 1) == "RETURNS" and self._is_returns(i - 1)

    def _is_ddl_base_type(self, i: int) -> bool:
        """``CREATE SEQUENCE x AS type`` and ``CREATE TYPE x FROM type``."""
        view = self.view
        name_start = view.name_start(i - 2)
        kind, keyword = view.upper(name_start - 1), view.upper(i - 1)
        if view.upper(name_start - 2) != "CREATE":
            return False
        return (kind, keyword) in (("SEQUENCE", "AS"), ("TYPE", "FROM"))

    def _is_in_parentheses(self, i: int) -> bool:
        return self.view.parent[i] != TOP_LEVEL

    # Built-in functions

    def _is_function(self, i: int) -> bool:
        view = self.view
        word = view.upper(i)
        if word not in FUNCTIONS | TABLE_FUNCTIONS or view.upper(i + 1) != "(":
            return False
        if self._is_cte_name(i) or self._is_hinted_table(i):
            return False
        if word in TABLE_FUNCTIONS:
            return view.upper(i - 1) in ("FROM", "JOIN", "APPLY", "USING", ",")
        return self._starts_expression(i)

    def _is_xml_method(self, i: int) -> bool:
        """``x.value('path', 'int')``, by its arguments and place.

        The method names are case-sensitive in T-SQL, and always lower-case.
        """
        view = self.view
        word = view.upper(i)
        if word not in XML_METHODS or view.raw[i] != word.lower() or view.upper(i + 1) != "(":
            return False
        if view.bare(i - 2) == "DBO" or not view.upper(i + 2).endswith("'"):
            return False
        end = view.closing.get(i + 1)
        if word == "VALUE":
            sql_type = _TYPE_IN_STRING.match(view.upper(i + 4))
            is_type = sql_type is not None and sql_type[1] in TYPES
            return view.upper(i + 3) == "," and is_type and end == i + 5
        if end != i + 3:
            return False
        if word == "NODES":  # FROM x.nodes('path') AS t(c)
            alias = end + 2 if view.upper(end + 1) == "AS" else end + 1
            return view.is_word(alias) and view.upper(alias + 1) == "("
        if word == "MODIFY":
            return view.upper(view.name_start(i) - 1) in ("SET", ",")
        return True

    def _is_cte_name(self, i: int) -> bool:
        after = self.view.skip_group(i + 1)
        return self.view.upper(after) == "AS" and self.view.upper(after + 1) == "("

    def _is_hinted_table(self, i: int) -> bool:
        """``FROM Log (NOLOCK)``, but not ``SELECT LOG(Snapshot)``."""
        return self._follows_table(i + 1) and self._is_hint_list(i + 1)

    def _starts_expression(self, i: int) -> bool:
        before = self.view.last_word(i - 1)
        if before == "ON":
            return i - 1 in self.clauses.join_conditions
        if before == "AS":
            return i - 1 in self.clauses.computed_columns
        if i - 1 in self.clauses.from_commas:
            return False
        return before in EXPRESSION_STARTERS or i in self.clauses.after_top

    # Contextual keywords

    def _is_contextual(self, i: int) -> bool:
        if i in self.clauses.keywords or i in self.clauses.persisted:
            return True
        if i in self.clauses.module_options:
            return True
        rule = self.contextual_rules.get(self.view.upper(i))
        if rule and rule(i):
            return True
        return (
            self._is_set_option(i)
            or self._is_set_value_option(i)
            or self._is_date_part(i)
            or self._is_table_hint(i)
            or self._is_query_hint(i)
            or self._is_index_option(i)
        )

    def _is_batch_separator(self, i: int) -> bool:
        return i in self.view.go_separators

    def _is_try_or_catch(self, i: int) -> bool:
        before = self.view.upper(i - 1)
        return before == "BEGIN" or (before == "END" and i - 1 not in self.view.case_ends)

    def _is_throw(self, i: int) -> bool:
        view = self.view
        before, following = view.upper(i - 1), view.upper(i + 1)
        if view.is_number(i + 1) or following == "@":
            no_statement = EXPRESSION_STARTERS | {"AS", "EXEC", "EXECUTE"}
            return before == "ELSE" or view.last_word(i - 1) not in no_statement
        stands_alone = following in ("", ";", "END") or i + 1 in view.go_separators
        in_catch = before == "CATCH" and view.upper(i - 2) == "BEGIN"
        return stands_alone and (before in (";", "BEGIN") or in_catch)

    def _follows_waitfor(self, i: int) -> bool:
        return self.view.upper(i - 1) == "WAITFOR"

    def _is_matched(self, i: int) -> bool:
        view = self.view
        if view.case_depth[i]:
            return False
        before = view.upper(i - 1)
        return before == "WHEN" or (before == "NOT" and view.upper(i - 2) == "WHEN")

    def _follows_matched_by(self, i: int) -> bool:
        return self.view.upper(i - 1) == "BY" and self.view.upper(i - 2) == "MATCHED"

    def _follows_cross_or_outer(self, i: int) -> bool:
        return self.view.upper(i - 1) in ("CROSS", "OUTER")

    def _precedes_by(self, i: int) -> bool:
        return self.view.upper(i + 1) == "BY"

    def _is_grouping_sets(self, i: int) -> bool:
        return self.view.upper(i + 1) == "("

    def _is_in_over_clause(self, i: int) -> bool:
        return self._is_in_parentheses(i) and self.view.upper(self.view.parent[i] - 1) == "OVER"

    def _is_frame_extent(self, i: int) -> bool:
        following = self.view.upper(i + 1)
        starts_bound = following in ("BETWEEN", "UNBOUNDED", "CURRENT", "@")
        return self._is_in_over_clause(i) and (starts_bound or self.view.is_number(i + 1))

    def _is_unbounded(self, i: int) -> bool:
        return self._is_in_over_clause(i) and self.view.upper(i + 1) in ("PRECEDING", "FOLLOWING")

    def _is_frame_bound(self, i: int) -> bool:
        view = self.view
        counted = view.is_number(i - 1) or view.upper(i - 2) == "@"
        return self._is_in_over_clause(i) and (view.upper(i - 1) == "UNBOUNDED" or counted)

    def _is_current_row(self, i: int) -> bool:
        return self._is_in_over_clause(i) and self.view.upper(i - 1) == "CURRENT"

    def _is_fetch_direction(self, i: int) -> bool:
        view = self.view
        followed = view.upper(i + 1) in ("FROM", "@", "(") or view.is_number(i + 1)
        return view.upper(i - 1) == "FETCH" and followed

    def _is_output(self, i: int) -> bool:
        return starts_output_clause(self.view, i, self.clauses) or self._is_output_parameter(i)

    def _is_output_parameter(self, i: int) -> bool:
        return i in self.clauses.output_parameters

    def _is_trigger_table(self, i: int) -> bool:
        in_trigger = i in self.clauses.trigger_batches
        before = self.view.upper(i - 1)
        is_table = before in ("FROM", "JOIN", "APPLY") or i - 1 in self.clauses.from_commas
        if self.view.upper(i + 1) == ".":
            # Where a table is expected, a word before a dot is a schema: FROM Deleted.Orders.
            is_schema = is_table or before in ("INTO", "UPDATE", "MERGE", "TABLE", "EXEC")
            is_schema = is_schema or i in self.clauses.module_headers
            return i in self.clauses.output_clauses or (in_trigger and not is_schema)
        return in_trigger and is_table

    def _is_type_size(self, i: int) -> bool:
        view = self.view
        if view.upper(i - 1) != "(" or view.upper(i + 1) != ")":
            return False
        return view.is_word(i - 2) and self._is_type(i - 2)

    def _is_set_option(self, i: int) -> bool:
        view = self.view
        if view.upper(i) not in SET_OPTIONS:
            return False
        first = i - 1
        while view.upper(first) in SET_OPTIONS | {",", "STATISTICS"}:
            first -= 1
        last = i + 1
        while view.upper(last) in SET_OPTIONS | {","}:
            last += 1
        return view.upper(first) == "SET" and view.upper(last) in ("ON", "OFF")

    def _is_set_value_option(self, i: int) -> bool:
        """``SET DATEFIRST 1``, but not the column in ``UPDATE t SET Datefirst = 1``."""
        view = self.view
        if view.upper(i - 1) == "DEADLOCK_PRIORITY" and view.upper(i) in ("LOW", "NORMAL", "HIGH"):
            return self._is_set_value_option(i - 1)
        if view.upper(i) not in SET_VALUE_OPTIONS or view.upper(i - 1) != "SET":
            return False
        value = i + 2 if view.upper(i + 1) == "-" else i + 1
        return view.is_number(value) or view.upper(value) == "@" or view.is_word(value)

    def _is_within_group(self, i: int) -> bool:
        view = self.view
        return (view.upper(i - 1), view.upper(i + 1), view.upper(i + 2)) == (")", "GROUP", "(")

    def _starts_at_time_zone(self, i: int) -> bool:
        view = self.view
        if [view.upper(i + k) for k in range(3)] != ["AT", "TIME", "ZONE"]:
            return False
        zone = view.upper(i + 3)
        return zone in ("@", "(") or zone.endswith("'")

    def _starts_next_value_for(self, i: int) -> bool:
        """Not ``SELECT Next Value FOR XML PATH``, where both words are names."""
        view = self.view
        if [view.upper(i + k) for k in range(3)] != ["NEXT", "VALUE", "FOR"]:
            return False
        sequence = view.upper(i + 3)
        is_name = view.is_word(i + 3) and sequence not in RESERVED
        return is_name and sequence not in ("XML", "JSON", "SYSTEM_TIME")

    def _is_date_part(self, i: int) -> bool:
        view = self.view
        return (
            view.upper(i) in DATE_PARTS
            and view.upper(i - 1) == "("
            and view.upper(i - 2) in DATE_FUNCTIONS
            and self._is_function(i - 2)
            and view.upper(i + 1) == ","
        )

    def _is_table_hint(self, i: int) -> bool:
        if self.view.upper(i) not in TABLE_HINTS or not self._is_in_parentheses(i):
            return False
        opening = self.view.parent[i]
        return self._follows_table(opening) and self._is_hint_list(opening)

    def _follows_table(self, opening: int) -> bool:
        """Whether the parenthesis at ``opening`` can hold the hints of a table."""
        view = self.view
        if view.upper(opening - 1) == "WITH":
            return True
        # Without WITH, only FROM and JOIN: "INSERT INTO t (Snapshot)" is a column list.
        start = view.name_start(opening - 1)
        return view.upper(start - 1) in ("FROM", "JOIN") or start - 1 in self.clauses.from_commas

    def _is_hint_list(self, opening: int) -> bool:
        """Whether the parentheses hold table hints and nothing else."""
        view = self.view
        end = view.closing.get(opening, len(view))
        i = opening + 1
        while i < end:
            if view.upper(i) not in TABLE_HINTS:
                return False
            i += 1
            if view.upper(i) == "=":
                i = view.skip_group(i + 1)
            elif view.upper(i) == "(":
                i = view.skip_group(i)
            if i < end and view.upper(i) != ",":
                return False
            i += 1
        return end > opening + 1

    def _is_query_hint(self, i: int) -> bool:
        view = self.view
        in_option = self._is_in_parentheses(i) and view.upper(view.parent[i] - 1) == "OPTION"
        return in_option and view.upper(i) in QUERY_HINTS

    def _is_index_option(self, i: int) -> bool:
        view = self.view
        word = view.upper(i)
        if word in INDEX_OPTION_VALUES:
            option = view.upper(i - 2)
            is_value = view.upper(i - 1) == "=" and option == "DATA_COMPRESSION"
            return is_value and self._is_index_option(i - 2)
        if word not in INDEX_OPTIONS or view.upper(i + 1) != "=" or not self._is_in_parentheses(i):
            return False
        return view.upper(view.parent[i] - 1) == "WITH" and view.upper(i - 1) in ("(", ",")

    def _is_include(self, i: int) -> bool:
        """``CREATE INDEX x ON table (keys) INCLUDE (columns)``."""
        view = self.view
        keys = view.opening.get(i - 1)
        if keys is None or view.upper(i + 1) != "(":
            return False
        return view.upper(view.name_start(keys - 1) - 1) == "ON"

    def _is_no_action(self, i: int) -> bool:
        view = self.view
        no = i if view.upper(i) == "NO" else i - 1
        return (
            view.upper(no) == "NO"
            and view.upper(no + 1) == "ACTION"
            and view.upper(no - 1) in ("DELETE", "UPDATE")
            and view.upper(no - 2) == "ON"
        )

    def _is_returns(self, i: int) -> bool:
        in_function = self.clauses.module_headers.get(i) == "function"
        return in_function and self.view.upper(i - 1) == ")"

    def _is_trigger_time(self, i: int) -> bool:
        following = self.view.upper(i + 1)
        before_event = following in ("INSERT", "UPDATE", "DELETE", "OF")
        return before_event and self.clauses.module_headers.get(i) == "trigger"

    def _is_textimage_on(self, i: int) -> bool:
        before = self.view.upper(i - 1)
        after_filegroup = self.view.is_quoted(i - 1) and self.view.upper(i - 2) == "ON"
        return self.view.is_quoted(i + 1) and (before == ")" or after_filegroup)

    def _is_object_kind(self, i: int) -> bool:
        view = self.view
        if view.upper(i - 1) not in ("CREATE", "DROP", "ALTER") or not view.is_word(i + 1):
            return False
        following = view.upper(i + 1)
        return following == "IF" or (following not in RESERVED and i + 1 not in view.go_separators)
