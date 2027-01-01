"""Pretty-prints the plain statements of a T-SQL script (docs/adr/0005 and 0011).

sqlglot decides where the lines break, and nothing else: its layout is put around the
original tokens, because its own text can differ from the original in meaning. Whatever
cannot be laid out stays as written, so this never makes a script unusable.
"""

import logging
import re
from collections.abc import Iterator
from dataclasses import dataclass
from difflib import SequenceMatcher

import sqlglot
from sqlglot import exp

from sql_obfuscator.reading import Kind, Piece, Reading, UnreadableScript, read
from sql_obfuscator.script_view import TOP_LEVEL, ScriptView
from sql_obfuscator.tokens import Dialect
from sql_obfuscator.word_rules import Rule, classify

_STATEMENTS = (exp.Query, exp.Insert, exp.Update, exp.Delete, exp.Merge, exp.Create)
_FIRST_WORDS = {"SELECT", "WITH", "INSERT", "UPDATE", "DELETE", "MERGE"}
_CREATED = {"TABLE", "VIEW", "INDEX", "UNIQUE", "CLUSTERED", "NONCLUSTERED"}
_MODULES = {"PROCEDURE", "PROC", "FUNCTION", "TRIGGER"}
_SAME_WORD = {"INT": "INTEGER", "DECIMAL": "NUMERIC", "!=": "<>"}
"""Words sqlglot writes differently. They only help to line the two texts up."""
_ENOUGH_ALIGNED = 0.4
"""With a smaller share of tokens lined up, sqlglot has read a different statement. A list of
``Total = a`` columns, which it writes as ``a AS Total``, lines up by half."""
_MOST_TOKENS_TO_ALIGN = 3000
"""Lining up takes quadratic time. Equal beginnings and ends do not count."""


@dataclass(frozen=True)
class Unformatted:
    """A statement that was left as written."""

    line: int
    statement: str
    """The first word, or two for ``CREATE TABLE``."""
    reason: str


@dataclass(frozen=True)
class Formatting:
    text: str
    unformatted: list[Unformatted]


class _LeaveAsWritten(Exception):
    """Carries the reason for the report."""


@dataclass(frozen=True)
class _Chunk:
    """The tokens from ``first`` up to, not including, ``end``."""

    first: int
    end: int
    is_module: bool


def format_script(sql: str) -> Formatting:
    reading = read(sql)
    view = ScriptView(reading.code, reading.tokens)
    words = classify(reading.code, reading.tokens)
    reserved = {reading.tokens[word.index].start for word in words if word.rule == Rule.RESERVED}
    newline = "\r\n" if "\r\n" in sql else "\n"
    parts: list[str] = []
    unformatted: list[Unformatted] = []
    done = 0
    for chunk in _chunks(view):
        start, end = view.tokens[chunk.first].start, view.tokens[chunk.end - 1].end + 1
        try:
            text = _format_chunk(reading, view, chunk, reserved, newline)
        except _LeaveAsWritten as left:
            unformatted.append(
                Unformatted(reading.line(start), _opening(view, chunk.first), str(left))
            )
            continue
        parts += [sql[done:start], text]
        done = end
    return Formatting("".join(parts) + sql[done:], unformatted)


def _chunks(view: ScriptView) -> Iterator[_Chunk]:
    """Cut at ``GO`` and at semicolons outside parentheses; a module is one chunk."""
    first = 0
    for i in range(len(view) + 1):
        ends_batch = i == len(view) or i in view.go_separators
        is_module = first < len(view) and _starts_module(view, first)
        ends_statement = view.upper(i) == ";" and view.parent[i] == TOP_LEVEL and not is_module
        if ends_batch or ends_statement:
            if i > first:
                yield _Chunk(first, i, is_module)
            first = i + 1
            if i in view.go_separators and view.is_number(first):
                first += 1  # GO 5


def _starts_module(view: ScriptView, i: int) -> bool:
    kind = i + 3 if [view.upper(i + 1), view.upper(i + 2)] == ["OR", "ALTER"] else i + 1
    return view.upper(i) in ("CREATE", "ALTER") and view.upper(kind) in _MODULES


def _opening(view: ScriptView, i: int) -> str:
    first = view.upper(i) if not view.is_quoted(i) else view.raw[i]
    if first in ("CREATE", "ALTER", "DROP"):
        return f"{first} {view.upper(i + 1)}"
    return first


def _format_chunk(
    reading: Reading, view: ScriptView, chunk: _Chunk, reserved: set[int], newline: str
) -> str:
    opening = view.upper(chunk.first)
    if chunk.is_module:
        raise _LeaveAsWritten("code of a procedure, function or trigger")
    is_create = opening == "CREATE" and view.upper(chunk.first + 1).split(" ")[0] in _CREATED
    if opening not in _FIRST_WORDS and not is_create:
        raise _LeaveAsWritten("not a statement that is formatted")
    start, end = view.tokens[chunk.first].start, view.tokens[chunk.end - 1].end + 1
    original = reading.text[start:end]
    pieces = [piece for piece in reading.pieces if start <= piece.start < end]
    has_directive = any(
        piece.kind in (Kind.DIRECTIVE, Kind.VARIABLE, Kind.VALUE) for piece in pieces
    )
    if has_directive or "$(" in original:
        raise _LeaveAsWritten("contains a sqlcmd directive or variable")

    gaps = _gaps(view, chunk, _pretty_printed(reading, pieces, start, end))
    line_start = max(reading.text.rfind(c, 0, start) for c in "\r\n") + 1
    indentation = re.match(r"[ \t]*", reading.text[line_start:start]).group()
    text = _written(reading, pieces, gaps, newline + indentation, newline, reserved)
    if not _is_same_code(original, text):
        raise _LeaveAsWritten("formatting would change it")
    return text


def _pretty_printed(reading: Reading, pieces: list[Piece], start: int, end: int) -> str:
    """What sqlglot makes of the statement without its comments."""
    code = list(reading.code[start:end])
    for piece in pieces:
        if piece.kind == Kind.COMMENT:
            code[piece.start - start : piece.end - start] = " " * (piece.end - piece.start)
    warnings = _Warnings()
    logger = logging.getLogger("sqlglot")
    propagate, logger.propagate = logger.propagate, False
    logger.addHandler(warnings)
    try:
        trees = sqlglot.parse("".join(code), read=Dialect.TSQL.value)
        if len(trees) != 1 or not isinstance(trees[0], _STATEMENTS):
            raise _LeaveAsWritten("sqlglot cannot read it")
        pretty = trees[0].sql(dialect=Dialect.TSQL.value, pretty=True)
    except _LeaveAsWritten:
        raise
    except Exception:  # sqlglot fails in many ways, and obfuscation must not depend on it
        raise _LeaveAsWritten("sqlglot cannot read it") from None
    finally:
        logger.removeHandler(warnings)
        logger.propagate = propagate
    if warnings.seen:
        raise _LeaveAsWritten("sqlglot cannot read it")
    return pretty


class _Warnings(logging.Handler):
    """Notices a warning. Its text is dropped, because it can quote the script."""

    def __init__(self) -> None:
        super().__init__(logging.WARNING)
        self.seen = False

    def emit(self, record: logging.LogRecord) -> None:
        self.seen = True


def _gaps(view: ScriptView, chunk: _Chunk, pretty: str) -> list[str]:
    """The white space before each token of ``chunk``, as sqlglot lays it out."""
    try:
        target = read(pretty)
    except UnreadableScript:
        raise _LeaveAsWritten("sqlglot cannot read it") from None
    laid_out = ScriptView(target.code, target.tokens)
    ends = [0] + [token.end + 1 for token in target.tokens]
    target_gaps = [
        pretty[end : token.start] for end, token in zip(ends, target.tokens, strict=False)
    ]
    source = [_aligned_as(view, i) for i in range(chunk.first, chunk.end)]
    for i in _leading_aliases(view, chunk):
        source[i - chunk.first] = source[i + 1 - chunk.first] = ""  # lines up with nothing
    matches = _align(source, [_aligned_as(laid_out, j) for j in range(len(laid_out))])
    if len(matches) < _ENOUGH_ALIGNED * len(source):
        raise _LeaveAsWritten("sqlglot cannot read it")

    tokens = view.tokens[chunk.first : chunk.end]
    gaps = [""]
    for before, token in zip(tokens, tokens[1:], strict=False):
        gaps.append(" " if token.start > before.end + 1 else "")
    previous = (-1, -1)
    for i, j in matches:
        between = target_gaps[previous[1] + 1 : j + 1]
        line_break = next((gap for gap in reversed(between) if "\n" in gap), None)
        if line_break is not None:
            start = i
            if line_break == between[0]:
                # Tokens without a counterpart start the line, as Total = in Total = SUM(x).
                unmatched = range(previous[0] + 1, i)
                start = next((k for k in unmatched if source[k] not in (")", ",")), i)
            gaps[start] = line_break
        elif (i - 1, j - 1) == previous:
            gaps[i] = between[0]
        previous = (i, j)
    gaps[0] = ""
    for i in range(1, len(gaps)):
        if view.upper(chunk.first + i) == "TOP" and "\n" in gaps[i]:
            gaps[i] = " "  # sqlglot writes TOP on a line of its own
    return gaps


def _aligned_as(view: ScriptView, i: int) -> str:
    return _SAME_WORD.get(view.bare(i), view.bare(i))


def _leading_aliases(view: ScriptView, chunk: _Chunk) -> Iterator[int]:
    """Each ``Total`` in ``SELECT Total = SUM(x)``, which sqlglot moves behind the column."""
    in_select_list: dict[int, bool] = {}
    for i in range(chunk.first, chunk.end):
        word, level = view.upper(i), view.parent[i]
        if word == "SELECT":
            in_select_list[level] = True
        elif word in ("FROM", "INTO", "WHERE", "UNION", "SET"):
            in_select_list[level] = False
        elif (
            in_select_list.get(level)
            and not view.case_depth[i]
            and view.is_word(i)
            and view.upper(i - 1) != "@"
            and view.upper(i + 1) == "="
        ):
            yield i


def _align(source: list[str], target: list[str]) -> list[tuple[int, int]]:
    """Pairs of positions with equal words, both ascending."""
    shorter = min(len(source), len(target))
    head = next((k for k in range(shorter) if source[k] != target[k]), shorter)
    rest = shorter - head
    tail = next((k for k in range(rest) if source[-1 - k] != target[-1 - k]), rest)
    middle_source = source[head : len(source) - tail]
    middle_target = target[head : len(target) - tail]
    if max(len(middle_source), len(middle_target)) > _MOST_TOKENS_TO_ALIGN:
        raise _LeaveAsWritten("too long")
    pairs = [(k, k) for k in range(head)]
    matcher = SequenceMatcher(None, middle_source, middle_target, autojunk=False)
    for block in matcher.get_matching_blocks():
        pairs += [(head + block.a + k, head + block.b + k) for k in range(block.size)]
    pairs += [(len(source) - k, len(target) - k) for k in range(tail, 0, -1)]
    return pairs


def _written(
    reading: Reading,
    pieces: list[Piece],
    gaps: list[str],
    line_break: str,
    newline: str,
    reserved: set[int],
) -> str:
    """The pieces with ``gaps`` between them and the comments where they were.

    ``line_break`` is a new line with the indentation of the statement.
    """
    parts: list[str] = []
    next_gap = iter(gaps)
    previous: Piece | None = None
    for position, piece in enumerate(pieces):
        starts_line = previous is not None and bool(
            re.search(r"[\r\n]", reading.text[previous.end : piece.start])
        )
        after_comment = previous is not None and previous.kind == Kind.COMMENT
        if piece.kind == Kind.COMMENT:
            # A comment on a line of its own is indented like the code that follows it.
            upcoming = gaps[sum(p.kind != Kind.COMMENT for p in pieces[:position])]
            own_line = line_break + upcoming.rpartition("\n")[2] if "\n" in upcoming else None
            gap = (own_line or line_break) if starts_line else " "
            parts += [gap, piece.text]
        else:
            gap = next(next_gap).replace("\n", line_break)
            if after_comment and newline not in gap:
                gap = line_break if starts_line else " "
            text = piece.text.upper() if piece.start in reserved else piece.text
            parts += [gap, text]
        previous = piece
    return "".join(parts)


def _is_same_code(original: str, text: str) -> bool:
    """Whether only white space and the letter case of reserved words differ."""
    try:
        before, after = read(original), read(text)
    except UnreadableScript:
        return False
    if len(before.pieces) != len(after.pieces):
        return False
    # A column called Go must not end up alone on a line.
    for reading in (before, after):
        if ScriptView(reading.code, reading.tokens).go_separators:
            return False
    rules = {word.index: word.rule for word in classify(before.code, before.tokens)}
    for old, new in zip(before.pieces, after.pieces, strict=True):
        if old.kind != new.kind:
            return False
        if old.text != new.text and not (
            rules.get(old.index) == Rule.RESERVED and old.text.upper() == new.text
        ):
            return False
    return True
