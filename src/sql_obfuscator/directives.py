"""The sqlcmd directive lines of a script (docs/adr/0010, section 6).

They are found before tokenizing, because the rest of a directive line is free text that
can hold an unmatched quote. A directive starts a line and stands outside strings, quoted
names and comments.
"""

import re
from dataclasses import dataclass

_WORDS = (
    "setvar|r|connect|on[ \\t]+error|out|error|listvar|list|reset|quit|exit|help|ed|perftrace|"
    "serverlist|xml"
)
_DIRECTIVE = re.compile(rf"[^\S\r\n]*(?P<word>!!|:(?:{_WORDS})(?!\w))", re.IGNORECASE)
_INTERESTING = re.compile(r"--|/\*|['\"\[\r\n]")
_END_OF_LINE = re.compile(r"[\r\n]")
_COMMENT_EDGE = re.compile(r"/\*|\*/")
_CLOSERS = {
    "'": re.compile(r"(?:[^']|'')*'"),
    '"': re.compile(r'(?:[^"]|"")*"'),
    "[": re.compile(r"(?:[^\]]|\]\])*\]"),
}


@dataclass(frozen=True)
class Part:
    kind: str
    """``directive``, ``variable``, ``value`` or ``symbol``."""
    start: int
    end: int


@dataclass(frozen=True)
class Directive:
    start: int
    end: int
    """The end of the line, excluding the line ending."""
    parts: tuple[Part, ...]


def comment_end(text: str, start: int) -> int | None:
    """The index after the block comment that opens at ``start``, or ``None`` if unclosed."""
    depth = 0
    position = start
    while edge := _COMMENT_EDGE.search(text, position):
        depth += 1 if edge.group() == "/*" else -1
        position = edge.end()
        if not depth:
            return position
    return None


def find_directives(text: str) -> list[Directive]:
    found: list[Directive] = []
    position = 0
    at_line_start = True
    while position < len(text):
        if at_line_start and (match := _DIRECTIVE.match(text, position)):
            line_end = _END_OF_LINE.search(text, position)
            end = line_end.start() if line_end else len(text)
            start = match.start("word")
            found.append(Directive(start, end, _parts(text, match, end)))
            position = end
        at_line_start = False
        interesting = _INTERESTING.search(text, position)
        if not interesting:
            break
        opener, position = interesting.group(), interesting.end()
        if opener in ("\r", "\n"):
            at_line_start = True
        elif opener == "--":
            line_end = _END_OF_LINE.search(text, position)
            position = line_end.start() if line_end else len(text)
        elif opener == "/*":
            position = comment_end(text, interesting.start()) or len(text)
        else:
            closed = _CLOSERS[opener].match(text, position)
            position = closed.end() if closed else len(text)
    return found


def _parts(text: str, match: re.Match[str], end: int) -> tuple[Part, ...]:
    parts = [Part("directive", match.start("word"), match.end("word"))]
    word = " ".join(match.group("word").lower().split())
    position = match.end("word")
    if word == ":setvar" and (name := re.compile(r"[ \t]*([^\s\"]+)").match(text, position, end)):
        parts.append(Part("variable", name.start(1), name.end(1)))
        position = name.end()
    rest = text[position:end]
    value = rest.strip()
    if not value:
        return tuple(parts)
    start = position + len(rest) - len(rest.lstrip())
    stop = start + len(value)
    if word == ":on error" and value.lower() in ("exit", "ignore"):
        parts.append(Part("directive", start, stop))
    elif len(value) > 1 and value[0] + value[-1] in ('""', "()"):
        # The quotes, or the parentheses of :exit(query), stay around the placeholder.
        parts.append(Part("symbol", start, start + 1))
        if stop - start > 2:
            parts.append(Part("value", start + 1, stop - 1))
        parts.append(Part("symbol", stop - 1, stop))
    else:
        parts.append(Part("value", start, stop))
    return tuple(parts)
