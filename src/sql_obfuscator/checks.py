"""The three checks every obfuscation has to pass before its result is returned.

The leak check and the structure check read the formatted and the obfuscated script again
and compare them piece by piece. They use nothing the engine noted while it replaced.
"""

import re
from collections.abc import Iterator
from dataclasses import dataclass

from sql_obfuscator.mapping import is_fake_name
from sql_obfuscator.outcome import Comments, Obfuscation, Strings
from sql_obfuscator.reading import Kind, Piece, Reading, StringParts, UnreadableScript, read
from sql_obfuscator.restore import deobfuscate, looks_replaced
from sql_obfuscator.word_rules import classify

_PLACEHOLDER = re.compile(r"text_\d{3,}")
_MARKER = re.compile(r"/\* c\d+ \*/")


@dataclass(frozen=True)
class Problem:
    check: str
    """``round-trip``, ``leak`` or ``structure``."""
    description: str


def find_problems(result: Obfuscation) -> list[Problem]:
    problems = list(_round_trip(result))
    formatted = read(result.formatted)
    try:
        obfuscated = read(result.obfuscated)
    except UnreadableScript:
        unreadable = "the obfuscated script cannot be split into tokens"
        return [*problems, Problem("leak", unreadable), Problem("structure", unreadable)]
    names = _name_positions(formatted, result.keep)
    problems += _LeakCheck(result, formatted, names).problems(obfuscated)
    problems += _structure(formatted, obfuscated, names)
    return problems


def _name_positions(formatted: Reading, keep: frozenset[str]) -> set[int]:
    """Where the formatted script has a name that must be replaced."""
    words = classify(formatted.code, formatted.tokens, keep)
    indexes = {word.index for word in words if word.rule is None}
    return {
        piece.start
        for piece in formatted.pieces
        if (piece.kind == Kind.WORD and piece.index in indexes and piece.name)
        or (piece.kind == Kind.VARIABLE and piece.text.lower() not in keep)
    }


def _round_trip(result: Obfuscation) -> Iterator[Problem]:
    restored = deobfuscate(result.obfuscated, result.mapping).text
    if restored == result.formatted:
        return
    pairs = zip(restored, result.formatted, strict=False)
    first = next((i for i, (a, b) in enumerate(pairs) if a != b), len(restored))
    line = result.formatted.count("\n", 0, first) + 1
    yield Problem("round-trip", f"deobfuscating does not give the formatted script, line {line}")


class _LeakCheck:
    """Demands an explanation for every piece of the obfuscated script."""

    def __init__(self, result: Obfuscation, formatted: Reading, names: set[int]) -> None:
        self.result = result
        self.mapping = result.mapping
        self.formatted = formatted
        self.names = names
        self.fakes = {entry.fake.lower() for entry in self.mapping.names.values()}
        protected = sorted(set(self.mapping.names) - result.keep, key=len, reverse=True)
        alternatives = "|".join(map(re.escape, protected))
        self.any_name = re.compile(rf"(?<!\w)(?:{alternatives})(?!\w)") if protected else None

    def problems(self, obfuscated: Reading) -> Iterator[Problem]:
        if len(obfuscated.pieces) != len(self.formatted.pieces):
            yield Problem(
                "leak",
                "the obfuscated script cannot be lined up, so nothing in it is explained (line 1)",
            )
            return
        for source, output in zip(self.formatted.pieces, obfuscated.pieces, strict=True):
            if source.kind != output.kind or not self._is_explained(source, output):
                line = obfuscated.line(output.start)
                yield Problem("leak", f"unexplained {output.kind} on line {line}")

    def _is_explained(self, source: Piece, output: Piece) -> bool:
        same = output.text == source.text
        match source.kind:
            case Kind.WORD | Kind.VARIABLE if source.start in self.names:
                return self._is_fake_of(source, output)
            case Kind.WORD | Kind.VARIABLE | Kind.DIRECTIVE:
                return same
            case Kind.SYMBOL:
                return same or not any(character.isalnum() for character in output.text)
            case Kind.STRING:
                return self._is_string_explained(source, output)
            case Kind.VALUE:
                if self._is_placeholder_of(source.text, output.text):
                    return True
                return same and self._is_harmless(source.text)
            case Kind.COMMENT:
                if self._is_marker_of(source.text, output.text):
                    return True
                return same and self._may_stay_comment(source.text)
            case _:
                return False

    def _is_fake_of(self, source: Piece, output: Piece) -> bool:
        entry = self.mapping.names.get(source.name.lower())
        if entry is None or not is_fake_name(entry.fake):
            return False
        return entry.fake.lower() != source.name.lower() and output.text == (
            source.quoted_like_this(entry.fake)
        )

    def _is_string_explained(self, source: Piece, output: Piece) -> bool:
        original, new = StringParts.of(source.text), StringParts.of(output.text)
        if new.prefix == original.prefix and self._is_placeholder_of(original.body, new.body):
            return True
        if output.text != source.text:
            return False
        if self._is_harmless(original.body):
            return True
        return self.result.settings.strings == Strings.KEEP and self._is_clean(original.body)

    def _is_placeholder_of(self, value: str, output: str) -> bool:
        placeholder = self.mapping.strings.get(value)
        return output == placeholder and bool(_PLACEHOLDER.fullmatch(output))

    def _is_marker_of(self, comment: str, output: str) -> bool:
        marker = f"/* {self.mapping.comments.get(comment)} */"
        return output == marker and bool(_MARKER.fullmatch(output))

    def _is_harmless(self, value: str) -> bool:
        """A value with no letter or digit, or one the user listed."""
        if not any(character.isalnum() for character in value):
            return True
        return bool({value.lower(), value.replace("''", "'").lower()} & self.result.keep)

    def _may_stay_comment(self, comment: str) -> bool:
        if self.result.settings.comments != Comments.KEEP or not self._is_clean(comment):
            return False
        lower = comment.lower()
        for value in self.mapping.strings:
            if self._is_harmless(value):
                continue
            # A comment mentions '%O''Brien%' as O'Brien.
            core = value.lower().replace("''", "'")
            while not (core[0].isalnum() or core[0] == "_"):
                core = core[1:]
            while not (core[-1].isalnum() or core[-1] == "_"):
                core = core[:-1]
            for spelling in (value.lower(), core):
                if spelling in lower and re.search(rf"(?<!\w){re.escape(spelling)}(?!\w)", lower):
                    return False
        return True

    def _is_clean(self, text: str) -> bool:
        """Whether kept text holds no name and nothing that reads as a replacement."""
        if looks_replaced(text, self.fakes):
            return False
        forms = (text.lower(), text.replace("''", "'").lower())
        return not (self.any_name and any(self.any_name.search(form) for form in forms))


def _structure(formatted: Reading, obfuscated: Reading, names: set[int]) -> Iterator[Problem]:
    """The same token types in the same order, with every renamed word counted as a name."""
    before = [piece for piece in formatted.pieces if piece.kind != Kind.COMMENT]
    after = [piece for piece in obfuscated.pieces if piece.kind != Kind.COMMENT]
    for source, output in zip(before, after, strict=False):
        renamed = source.start in names and output.kind == source.kind
        if renamed and source.is_quoted == output.is_quoted:
            continue
        if (source.kind, source.token_type) != (output.kind, output.token_type):
            line = obfuscated.line(output.start)
            yield Problem("structure", f"a different kind of token on line {line}")
            return
    if len(before) != len(after):
        line = obfuscated.line(after[min(len(before), len(after) - 1)].start) if after else 1
        yield Problem(
            "structure", f"{len(after)} tokens instead of {len(before)}, near line {line}"
        )
