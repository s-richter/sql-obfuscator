"""The word lists shipped in ``wordlists/``."""

from importlib.resources import files


def load_words(name: str) -> tuple[str, ...]:
    """The words of ``wordlists/<name>.txt``, in file order."""
    text = files("sql_obfuscator.wordlists").joinpath(f"{name}.txt").read_text(encoding="utf-8")
    return tuple(text.split())


def load_word_set(name: str) -> frozenset[str]:
    return frozenset(load_words(name))


ADJECTIVES: tuple[str, ...] = load_words("adjectives")
"""Fake names are built from these two lists, such as ``frozen_lion``."""
ANIMALS: tuple[str, ...] = load_words("animals")
