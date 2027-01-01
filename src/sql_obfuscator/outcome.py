"""The settings of an obfuscation run and what it returns."""

from dataclasses import dataclass, field
from enum import StrEnum

from sql_obfuscator.mapping import Mapping


class Strings(StrEnum):
    REPLACE = "replace"
    KEEP = "keep"


class Comments(StrEnum):
    MARKER = "marker"
    STRIP = "strip"
    KEEP = "keep"


@dataclass(frozen=True)
class Settings:
    strings: Strings = Strings.REPLACE
    comments: Comments = Comments.MARKER


@dataclass(frozen=True)
class Occurrence:
    """A word the report points at."""

    text: str
    line: int
    rule: str | None
    """Why the word is kept, or ``None`` if it was renamed."""


@dataclass(frozen=True)
class Obfuscation:
    formatted: str
    obfuscated: str
    mapping: Mapping
    settings: Settings
    keep: frozenset[str]
    kept_words: list[Occurrence] = field(default_factory=list)
    maybe_structural: list[Occurrence] = field(default_factory=list)
    kept_but_also_names: list[Occurrence] = field(default_factory=list)
    replaced_strings: list[str] = field(default_factory=list)
    """Strings replaced although the setting keeps strings."""
    replaced_comments: list[str] = field(default_factory=list)
    """Comments replaced although the setting keeps comments."""
