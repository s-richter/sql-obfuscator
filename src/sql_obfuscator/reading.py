"""A T-SQL script cut into the pieces that obfuscation and its checks look at.

The pieces are the tokens, the comments between them and the parts of sqlcmd directives,
in order. Everything between two pieces is white space: text that is none of these becomes
a piece of kind ``UNKNOWN``, which nothing can explain.
"""

import re
from bisect import bisect_right
from dataclasses import dataclass
from enum import StrEnum

from sqlglot.errors import TokenError
from sqlglot.tokens import Token

from sql_obfuscator.directives import comment_end, find_directives
from sql_obfuscator.script_view import QUOTE_PAIRS, ScriptView, unquoted
from sql_obfuscator.tokens import Dialect, tokenize

_NUMBER = re.compile(r"(\d[\d.]*|\.\d+)([eE][+-]?\d*)?|0[xX][0-9a-fA-F]*|\$\d+")
_LINE_COMMENT = re.compile(r"--[^\r\n]*")


class UnreadableScript(Exception):
    """The script cannot be split into tokens, for example because a quote is not closed."""


class Kind(StrEnum):
    WORD = "word"
    STRING = "string"
    SYMBOL = "symbol"
    """Punctuation or a number."""
    COMMENT = "comment"
    DIRECTIVE = "directive"
    """The word of a sqlcmd directive, which always stays."""
    VARIABLE = "variable"
    """The variable name of ``:setvar``."""
    VALUE = "value"
    """The rest of a directive line."""
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class Piece:
    kind: Kind
    start: int
    end: int
    text: str
    token_type: str = ""
    index: int | None = None
    """The position in the token list, for a token."""

    @property
    def is_quoted(self) -> bool:
        return self.kind == Kind.WORD and self.text[:1] in QUOTE_PAIRS

    @property
    def name(self) -> str:
        """The text without brackets or quotes."""
        return unquoted(self.text) if self.kind == Kind.WORD else self.text

    def quoted_like_this(self, name: str) -> str:
        """``name`` written with the quoting of this piece."""
        if not self.is_quoted:
            return name
        closing = QUOTE_PAIRS[self.text[0]]
        return f"{self.text[0]}{name.replace(closing, closing * 2)}{closing}"


@dataclass(frozen=True)
class StringParts:
    prefix: str
    """``N`` and the opening quote."""
    body: str

    @classmethod
    def of(cls, text: str) -> "StringParts":
        start = text.index("'") + 1
        return cls(text[:start], text[start:-1])

    def with_body(self, body: str) -> str:
        return f"{self.prefix}{body}'"


@dataclass(frozen=True)
class Reading:
    text: str
    code: str
    """``text`` with the directive lines blanked, which is what the tokens were read from."""
    tokens: list[Token]
    pieces: list[Piece]
    line_starts: list[int]

    def line(self, position: int) -> int:
        return bisect_right(self.line_starts, position)


def read(text: str) -> Reading:
    directives = find_directives(text)
    code = _blank(text, [(directive.start, directive.end) for directive in directives])
    try:
        tokens = tokenize(code, Dialect.TSQL)
    except TokenError:
        raise UnreadableScript(
            "the script cannot be split into tokens; look for an unclosed quote or comment"
        ) from None
    view = ScriptView(code, tokens)
    pieces = [_token_piece(view, i) for i in range(len(view))]
    pieces += [
        Piece(Kind(part.kind), part.start, part.end, text[part.start : part.end])
        for directive in directives
        for part in directive.parts
    ]
    pieces.sort(key=lambda piece: piece.start)
    line_starts = [0] + [match.end() for match in re.finditer("\n", text)]
    return Reading(text, code, tokens, _with_gaps(code, pieces), line_starts)


def _blank(text: str, spans: list[tuple[int, int]]) -> str:
    parts, done = [], 0
    for start, end in spans:
        parts += [text[done:start], " " * (end - start)]
        done = end
    return "".join(parts) + text[done:]


def _token_piece(view: ScriptView, i: int) -> Piece:
    token, text = view.tokens[i], view.raw[i]
    token_type = token.token_type.name
    if view.is_word(i):
        kind = Kind.WORD
    elif token_type.endswith("STRING") and token_type != "HEX_STRING" and "'" in text:
        kind = Kind.STRING
    elif _NUMBER.fullmatch(text) or not any(character.isalnum() for character in text):
        kind = Kind.SYMBOL
    else:
        kind = Kind.UNKNOWN
    return Piece(kind, token.start, token.end + 1, text, token_type, i)


def _with_gaps(code: str, pieces: list[Piece]) -> list[Piece]:
    """``pieces`` with the comments between them added."""
    result: list[Piece] = []
    done = 0
    for piece in pieces:
        if piece.start < done:
            raise UnreadableScript("a keyword is split by a sqlcmd directive line")
        result += _comments(code, done, piece.start)
        result.append(piece)
        done = piece.end
    return result + _comments(code, done, len(code))


def _comments(code: str, start: int, end: int) -> list[Piece]:
    found: list[Piece] = []
    position = start
    while position < end:
        if code[position].isspace():
            position += 1
            continue
        kind, stop = Kind.COMMENT, None
        if match := _LINE_COMMENT.match(code, position, end):
            stop = match.end()
        elif code.startswith("/*", position):
            stop = comment_end(code[:end], position)
        if stop is None:
            kind, stop = Kind.UNKNOWN, end
        found.append(Piece(kind, position, stop, code[position:stop]))
        position = stop
    return found
