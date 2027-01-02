"""The record of which name or value was replaced by which fake name or placeholder.

A mapping only grows (docs/adr/0004): a name that has a fake name keeps it. It is as
sensitive as the original scripts.
"""

import random
import re
from collections.abc import Iterable
from dataclasses import dataclass, replace
from functools import cache

from sql_obfuscator.words import load_word_set, load_words

ADJECTIVES = load_word_set("adjectives")
ANIMALS = load_word_set("animals")


class OutOfFakeNames(Exception):
    """Every adjective and animal pair is in use."""


@dataclass
class NameEntry:
    spelling: str
    """The name as it was first seen, without quotes."""
    fake: str
    """The fake name, cased after ``spelling``."""
    seen_unquoted: bool
    """Whether the name can stand without brackets, because a script wrote it that way."""


def is_fake_name(text: str) -> bool:
    """Whether ``text`` is an adjective and an animal from the shipped lists."""
    adjective, _, animal = text.lower().partition("_")
    return adjective in ADJECTIVES and animal in ANIMALS


def word_pairs(text: str) -> set[str]:
    """Every word of ``text`` and every two neighbouring underscore parts of it, lower-case."""
    pairs: set[str] = set()
    for word in re.findall(r"\w+", text.lower()):
        parts = word.split("_")
        pairs.add(word)
        pairs.update(f"{first}_{second}" for first, second in zip(parts, parts[1:], strict=False))
    return pairs


@cache
def _shuffled_pairs(seed: int) -> tuple[str, ...]:
    pairs = [
        f"{adjective}_{animal}"
        for adjective in load_words("adjectives")
        for animal in load_words("animals")
    ]
    random.Random(seed).shuffle(pairs)
    return tuple(pairs)


def _cased_like(fake: str, spelling: str) -> str:
    if spelling.isupper():
        return fake.upper()
    if spelling.islower():
        return fake
    return "_".join(part.capitalize() for part in fake.split("_"))


class Mapping:
    def __init__(self, seed: int) -> None:
        self.seed = seed
        self.names: dict[str, NameEntry] = {}
        """Keyed by the lower-case name, in order of first appearance."""
        self.strings: dict[str, str] = {}
        """The exact text between the quotes of a value, to its placeholder."""
        self.comments: dict[str, str] = {}
        """The exact text of a comment, to its marker number such as ``c1``."""
        self._used: set[str] = set()
        self._avoid: set[str] = set()
        self._next = 0

    def copy(self) -> "Mapping":
        twin = Mapping(self.seed)
        twin.names = {key: replace(entry) for key, entry in self.names.items()}
        twin.strings = dict(self.strings)
        twin.comments = dict(self.comments)
        twin._used = set(self._used)
        twin._next = self._next
        return twin

    def avoid(self, words: Iterable[str]) -> None:
        """Never hand out a fake name that is among ``words`` (lower-case)."""
        self._avoid = set(words)

    def fake_name(self, spelling: str) -> str:
        """Take the next free fake name, cased after ``spelling``."""
        pairs = _shuffled_pairs(self.seed)
        while self._next < len(pairs):
            pair = pairs[self._next]
            self._next += 1
            if pair not in self._used and pair not in self._avoid and pair not in self.names:
                return _cased_like(pair, spelling)
        raise OutOfFakeNames(f"all {len(pairs)} fake names are in use or occur in the script")

    def add_name(self, spelling: str, unquoted: bool) -> NameEntry:
        """The entry for ``spelling``, created if the name is new."""
        key = spelling.lower()
        entry = self.names.get(key)
        if entry is None:
            fake = self.fake_name(spelling)
            entry = self.names[key] = NameEntry(spelling, fake, unquoted)
            self._used.add(fake.lower())
        entry.seen_unquoted = entry.seen_unquoted or unquoted
        return entry

    def placeholder(self, value: str) -> str:
        """The placeholder for a string or directive value."""
        return self.strings.setdefault(value, f"text_{len(self.strings) + 1:03d}")

    def marker(self, comment: str) -> str:
        """The comment that stands for ``comment``."""
        number = self.comments.setdefault(comment, f"c{len(self.comments) + 1}")
        return f"/* {number} */"
