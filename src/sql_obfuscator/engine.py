"""Turns a T-SQL script into an obfuscated script and extends the mapping.

Names are collected first and everything is replaced afterwards, because a kept string or
comment must be replaced after all if it holds a name found further down. The result is
returned only if it passes the checks, and nothing can switch them off.
"""

import re
from collections.abc import Iterable

from sql_obfuscator.checks import Problem, find_problems
from sql_obfuscator.mapping import Mapping, OutOfFakeNames, word_pairs
from sql_obfuscator.outcome import (
    Comments,
    Obfuscation,
    Occurrence,
    Settings,
    Strings,
)
from sql_obfuscator.reading import (
    Kind,
    Piece,
    Reading,
    StringParts,
    UnreadableScript,
    read,
)
from sql_obfuscator.restore import looks_replaced
from sql_obfuscator.word_rules import Rule, Word, classify

__all__ = [
    "CheckFailed",
    "Comments",
    "Obfuscation",
    "Occurrence",
    "OutOfFakeNames",
    "Settings",
    "Strings",
    "UnreadableScript",
    "obfuscate",
]

Edit = tuple[int, int, str]
"""A stretch of the script and the text that replaces it."""


class CheckFailed(Exception):
    """A result did not pass the checks and must not be used."""

    def __init__(self, problems: list[Problem]) -> None:
        self.problems = problems
        failed = sorted({problem.check for problem in problems})
        details = "; ".join(f"{p.check}: {p.description}" for p in problems[:5])
        super().__init__(f"failed checks: {', '.join(failed)}. {details}")


def obfuscate(
    sql: str, mapping: Mapping, settings: Settings, keep: frozenset[str] = frozenset()
) -> Obfuscation:
    """Obfuscate ``sql``. ``mapping`` is not changed; the result holds the extended copy."""
    keep = frozenset(entry.lower() for entry in keep)
    mapping = mapping.copy()
    reading = read(sql)
    if settings.comments == Comments.STRIP:
        reading = read(_without_comments(reading))
    result = _Replacement(reading, mapping, settings, keep).run()
    if problems := find_problems(result):
        raise CheckFailed(problems)
    return result


def _rewrite(text: str, edits: list[Edit]) -> str:
    """``text`` with each stretch in ``edits``, given in order, replaced."""
    parts, done = [], 0
    for start, end, replacement in edits:
        parts += [text[done:start], replacement]
        done = end
    return "".join(parts) + text[done:]


def _as_in_prose(value: str) -> str:
    """``%O''Brien%`` as a comment would mention it: ``O'Brien``."""
    return re.sub(r"^\W+|\W+$", "", value.replace("''", "'"))


def whole_words(texts: Iterable[str]) -> re.Pattern[str] | None:
    """A pattern for any of ``texts`` as a whole word in any casing; ``None`` without texts."""
    alternatives = "|".join(re.escape(text) for text in sorted(texts, key=len, reverse=True))
    return re.compile(rf"(?<!\w)(?:{alternatives})(?!\w)", re.IGNORECASE) if alternatives else None


def _without_comments(reading: Reading) -> str:
    """The script without comments, with a space where two tokens would otherwise touch."""
    text = reading.text
    edits: list[Edit] = []
    comments: list[Piece] = []
    done = 0
    for piece in [*reading.pieces, None]:
        if piece is not None and piece.kind == Kind.COMMENT:
            comments.append(piece)
            continue
        end = piece.start if piece else len(text)
        if comments:
            gap = _rewrite(text[done:end], [(c.start - done, c.end - done, "") for c in comments])
            if not gap and done and piece:
                gap = " "
            edits.append((done, end, gap))
            comments = []
        if piece:
            done = piece.end
    return _rewrite(text, edits)


class _Replacement:
    """One pass over the names of a script, then one over everything to replace."""

    def __init__(
        self, reading: Reading, mapping: Mapping, settings: Settings, keep: frozenset[str]
    ) -> None:
        self.reading = reading
        self.mapping = mapping
        self.settings = settings
        self.keep = keep
        words = classify(reading.code, reading.tokens, keep)
        self.words: dict[int, Word] = {word.index: word for word in words}
        self.replaced_strings: list[str] = []
        self.replaced_comments: list[str] = []
        self.name_pattern: re.Pattern[str] | None = None
        self.value_pattern: re.Pattern[str] | None = None
        self.fakes: set[str] = set()
        """Every fake name of the mapping, once the names are collected."""

    def run(self) -> Obfuscation:
        self._collect_names()
        formatted: list[Edit] = []
        obfuscated: list[Edit] = []
        for piece in self.reading.pieces:
            if self._is_name(piece):
                entry = self.mapping.names[piece.name.lower()]
                space = " " if self._touches_number(piece) else ""
                real, fake = (piece.quoted_like_this(n) for n in (entry.spelling, entry.fake))
                formatted.append((piece.start, piece.end, space + real))
                obfuscated.append((piece.start, piece.end, space + fake))
            elif piece.kind != Kind.COMMENT:
                self._replace(piece, self._value_replacement(piece), obfuscated)
        # Comments come last: a kept one must not hold a value replaced further down.
        self.value_pattern = whole_words(
            spelling
            for value in self.mapping.strings
            if not self._is_harmless(value)
            for spelling in (value, _as_in_prose(value))
        )
        for piece in self.reading.pieces:
            if piece.kind == Kind.COMMENT:
                self._replace(piece, self._comment_replacement(piece.text), obfuscated)
        obfuscated.sort()
        return self._result(
            _rewrite(self.reading.text, formatted), _rewrite(self.reading.text, obfuscated)
        )

    @staticmethod
    def _replace(piece: Piece, replacement: str | None, edits: list[Edit]) -> None:
        if replacement is not None:
            edits.append((piece.start, piece.end, replacement))

    def _touches_number(self, piece: Piece) -> bool:
        """``SELECT 1a``: without a space, ``1Frozen_Lion`` would not read as a fake name."""
        return not piece.is_quoted and self.reading.text[: piece.start][-1:].isdigit()

    def _is_name(self, piece: Piece) -> bool:
        if piece.kind == Kind.VARIABLE:
            return piece.text.lower() not in self.keep
        if piece.kind != Kind.WORD or not piece.name:
            return False
        return self.words[piece.index].rule is None

    def _collect_names(self) -> None:
        self.mapping.avoid(word_pairs(self.reading.text))
        for piece in self.reading.pieces:
            if self._is_name(piece):
                self.mapping.add_name(piece.name, not piece.is_quoted)
        self.fakes = {entry.fake.lower() for entry in self.mapping.names.values()}
        self.name_pattern = whole_words(set(self.mapping.names) - self.keep)

    # Values and comments

    def _value_replacement(self, piece: Piece) -> str | None:
        """What replaces a string or directive value; ``None`` if it stays."""
        match piece.kind:
            case Kind.STRING:
                return self._string_replacement(piece.text)
            case Kind.VALUE:
                if self._is_harmless(piece.text):
                    return None
                return self.mapping.placeholder(piece.text)
            case _:
                return None

    def _string_replacement(self, text: str) -> str | None:
        string = StringParts.of(text)
        if self._is_harmless(string.body):
            return None
        if self.settings.strings == Strings.KEEP:
            if not self._must_replace(string.body):
                return None
            self.replaced_strings.append(text)
        return string.with_body(self.mapping.placeholder(string.body))

    def _comment_replacement(self, text: str) -> str | None:
        if self.settings.comments == Comments.KEEP:
            holds_value = self.value_pattern and self.value_pattern.search(text)
            if not holds_value and not self._must_replace(text):
                return None
            self.replaced_comments.append(text)
        return self.mapping.marker(text)

    def _is_harmless(self, value: str) -> bool:
        if not any(character.isalnum() for character in value):
            return True
        return value.lower() in self.keep or value.replace("''", "'").lower() in self.keep

    def _must_replace(self, text: str) -> bool:
        """Whether text that would be kept holds a name or reads as a replacement."""
        if looks_replaced(text, self.fakes):
            return True
        if self.name_pattern is None:
            return False
        forms = (text, text.replace("''", "'"))
        return any(self.name_pattern.search(form) for form in forms)

    # The report

    def _result(self, formatted: str, obfuscated: str) -> Obfuscation:
        kept: list[Occurrence] = []
        also_names: list[Occurrence] = []
        structural: list[Occurrence] = []
        renamed = {piece.name.lower() for piece in self.reading.pieces if self._is_name(piece)}
        for piece in self.reading.pieces:
            line = self.reading.line(piece.start)
            if piece.kind == Kind.DIRECTIVE:
                kept.append(Occurrence(piece.text, line, "directive"))
            if piece.kind != Kind.WORD:
                continue
            word = self.words[piece.index]
            if word.maybe_structural:
                structural.append(Occurrence(piece.text, line, None))
            if word.rule is None:
                continue
            # A token such as ORDER BY is two words.
            for text in [piece.name] if piece.is_quoted else piece.name.split():
                occurrence = Occurrence(text, line, word.rule.value)
                kept.append(occurrence)
                if word.rule != Rule.RESERVED and text.lower() in renamed:
                    also_names.append(occurrence)
        return Obfuscation(
            formatted=formatted,
            obfuscated=obfuscated,
            mapping=self.mapping,
            settings=self.settings,
            keep=self.keep,
            kept_words=kept,
            maybe_structural=structural,
            kept_but_also_names=also_names,
            replaced_strings=self.replaced_strings,
            replaced_comments=self.replaced_comments,
        )
