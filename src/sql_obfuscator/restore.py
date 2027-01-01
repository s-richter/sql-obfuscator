"""Reads replacements back into real names and values (docs/adr/0010, section 9).

The text can be anything, such as what an LLM returns, and need not be valid SQL. It is
read once from left to right, so text that was put back is never looked at again.
"""

import re
from collections.abc import Iterator, Set
from dataclasses import dataclass

from sql_obfuscator.mapping import ADJECTIVES, ANIMALS, Mapping, NameEntry
from sql_obfuscator.words import load_word_set

RESERVED = load_word_set("reserved")

_MARKER = r"/\*\s*(?P<marker>c\d+)\s*\*/"
_ITEM = re.compile(rf"{_MARKER}|(?P<word>\w+)")
_REGION = re.compile(
    rf"(?P<marker>{_MARKER.replace('?P<marker>', '')})"
    r"|(?P<comment>/\*.*?\*/|--[^\r\n]*)"
    r"|(?P<string>'(?:[^']|'')*')"
    r"|(?P<bracket>\[(?:[^\]\r\n]|\]\])*\])"
    r'|(?P<double>"(?:[^"\r\n]|"")*")',
    re.DOTALL,
)
_PLACEHOLDER = re.compile(r"(?<![^\W_])text_\d{3,}(?![^\W_])", re.IGNORECASE)
_REGULAR = re.compile(r"(?:[^\W\d]|[@#])[\w@#$]*")
_NOT_ALLOWED = re.compile(r"[^\w@#$]")
_END_OF_LINE = re.compile(r"[^\S\r\n]*(?:[\r\n]|\Z)")


@dataclass(frozen=True)
class Restored:
    text: str
    unknown: list[str]
    """What looks like a replacement but is not in the mapping, in order."""


def looks_replaced(text: str, fakes: Set[str]) -> bool:
    """Whether ``text`` holds something that reads as a marker, a placeholder or one of
    ``fakes``, which are lower-case."""
    if re.search(_MARKER, text) or _PLACEHOLDER.search(text):
        return True
    for word in re.findall(r"\w+", text.lower()):
        parts = word.split("_")
        if any(f"{a}_{b}" in fakes for a, b in zip(parts, parts[1:], strict=False)):
            return True
    return False


def deobfuscate(text: str, mapping: Mapping, sql: bool = True) -> Restored:
    """``text`` with the mapping applied in reverse; ``sql`` says the whole text is SQL."""
    reader = _Reader(text, mapping, sql)
    parts = [reader.translate(start, end, region) for start, end, region in _regions(text, sql)]
    return Restored("".join(parts), reader.unknown)


def _regions(text: str, sql: bool) -> Iterator[tuple[int, int, str]]:
    """Cut ``text`` where the way a name has to be written changes."""
    done = 0
    for match in _REGION.finditer(text) if sql else ():
        region = match.lastgroup
        if region == "marker":
            continue
        yield done, match.start(), "code"
        yield match.start(), match.end(), region
        done = match.end()
    yield done, len(text), "code" if sql else "prose"


class _Reader:
    def __init__(self, text: str, mapping: Mapping, sql: bool) -> None:
        self.text = text
        self.sql = sql
        self.unknown: list[str] = []
        self.names = {entry.fake.lower(): entry for entry in mapping.names.values()}
        self.values = {placeholder: value for value, placeholder in mapping.strings.items()}
        self.comments = {number: comment for comment, number in mapping.comments.items()}

    def translate(self, start: int, end: int, region: str) -> str:
        parts, done = [], start
        for match in _ITEM.finditer(self.text, start, end):
            replacement = self._comment(match) if match["marker"] else self._word(match, region)
            parts += [self.text[done : match.start()], replacement]
            done = match.end()
        return "".join(parts) + self.text[done:end]

    def _comment(self, match: re.Match[str]) -> str:
        comment = self.comments.get(match["marker"])
        if comment is None:
            self.unknown.append(match.group())
            return match.group()
        if not comment.startswith("--") or _END_OF_LINE.match(self.text, match.end()):
            return comment
        # Code follows on the line, which a line comment would swallow.
        body = comment[2:].replace("*/", "* /").replace("/*", "/ *")
        return f"/*{body.rstrip()} */"

    def _word(self, match: re.Match[str], region: str) -> str:
        """Translate the underscore parts of one word that are replacements."""
        parts = match["word"].split("_")
        result: list[str] = []
        renamed: list[NameEntry] = []
        i = 0
        while i < len(parts):
            pair = "_".join(parts[i : i + 2])
            entry = self.names.get(pair.lower()) if i + 1 < len(parts) else None
            if entry:
                result.append(entry.spelling)
                renamed.append(entry)
                i += 2
            elif i + 1 < len(parts) and (value := self._value(pair, match)) is not None:
                result.append(value)
                i += 2
            else:
                if i + 1 < len(parts):
                    self._note_unknown(parts[i], parts[i + 1])
                result.append(parts[i])
                i += 1
        word = "_".join(result)
        return self._written(word, renamed, match, region) if renamed else word

    def _value(self, pair: str, match: re.Match[str]) -> str | None:
        value = self.values.get(pair.lower())
        if value is None:
            return None
        if not self.sql:
            return value.replace("''", "'")
        before, after = self.text[match.start() - 1 : match.start()], self.text[match.end() :]
        if before == "'" and after.startswith("'"):
            return re.sub("''?", "''", value)
        return value

    def _note_unknown(self, first: str, second: str) -> None:
        adjective, animal = first.lower(), second.lower()
        pair = f"{first}_{second}"
        plural_of_known = animal.endswith("s") and f"{adjective}_{animal[:-1]}" in self.names
        is_placeholder = _PLACEHOLDER.fullmatch(pair)
        if plural_of_known or is_placeholder or (adjective in ADJECTIVES and animal in ANIMALS):
            self.unknown.append(pair)

    def _written(
        self, word: str, renamed: list[NameEntry], match: re.Match[str], region: str
    ) -> str:
        """``word``, with its real names, as it can stand at this place."""
        if region == "bracket":
            return word.replace("]", "]]")
        if region == "double":
            return word.replace('"', '""')
        if region in ("comment", "prose"):
            return word
        if region == "string" and self.text[match.start() - 1] + self.text[match.end()] == "''":
            return word.replace("'", "''")  # the whole string is the name: a value, not SQL
        never_unquoted = not all(entry.seen_unquoted for entry in renamed)
        needs_quoting = not _REGULAR.fullmatch(word) or word.upper() in RESERVED
        if never_unquoted and needs_quoting:
            before = self.text[max(0, match.start() - 2) : match.start()]
            if before.endswith(("@", "#")) or before == "$(":
                word = _NOT_ALLOWED.sub("_", word)
            else:
                word = f"[{word.replace(']', ']]')}]"
        return word.replace("'", "''") if region == "string" else word
