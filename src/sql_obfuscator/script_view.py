"""A script's tokens with what the word rules need to ask about their neighbours.

Everything here is worked out once per script, so that judging a word stays cheap.
"""

import re

from sqlglot.tokens import Token

from sql_obfuscator.tokens import source_text

QUOTE_PAIRS = {"[": "]", '"': '"', "`": "`"}
TOP_LEVEL = -1
"""The ``parent`` of a token that is not inside any parentheses."""

_GO_REST_OF_LINE = re.compile(r"[ \t\r]*\d*[ \t\r]*(--.*)?")


def unquoted(text: str) -> str:
    """``text`` without its brackets or quotes."""
    closing = QUOTE_PAIRS.get(text[:1])
    if closing is None:
        return text
    return text[1:-1].replace(closing * 2, closing)


def _normalized(text: str) -> str:
    """``text`` in upper case, with the white space inside ``ORDER  BY`` reduced to one space.

    White space inside quotes is part of the name and stays.
    """
    return text.upper() if text[0] in QUOTE_PAIRS else " ".join(text.upper().split())


class ScriptView:
    def __init__(self, sql: str, tokens: list[Token]) -> None:
        self.tokens = tokens
        self.raw = [source_text(sql, token) for token in tokens]
        self._upper = [_normalized(text) for text in self.raw]
        self.go_separators = frozenset(
            i for i, word in enumerate(self._upper) if word == "GO" and self._alone_on_line(sql, i)
        )
        self.parent: list[int] = []
        self.closing: dict[int, int] = {}
        self.opening: dict[int, int] = {}
        self.case_depth: list[int] = []
        self.case_ends: set[int] = set()
        self._match_parentheses()
        self._match_cases()

    def __len__(self) -> int:
        return len(self.tokens)

    def upper(self, i: int) -> str:
        """Token ``i`` in upper case, or ``""`` outside the script."""
        return self._upper[i] if 0 <= i < len(self._upper) else ""

    def last_word(self, i: int) -> str:
        """The last word of token ``i``: ``BY`` for the single token ``ORDER BY``."""
        word = self.upper(i)
        return word if self.is_quoted(i) else word.rpartition(" ")[2]

    def bare(self, i: int) -> str:
        """Token ``i`` in upper case without brackets or quotes."""
        return unquoted(self.upper(i))

    def is_quoted(self, i: int) -> bool:
        return self.upper(i)[:1] in QUOTE_PAIRS

    def is_number(self, i: int) -> bool:
        return self.upper(i)[:1].isdigit()

    def is_word(self, i: int) -> bool:
        """Whether token ``i`` is a name or a keyword rather than a value or punctuation."""
        text = self.upper(i)
        if not text:
            return False
        if text[0] in QUOTE_PAIRS:
            return True
        if text[0].isdigit() or text[-1] == "'" or (text[0] == "$" and text[1:].isdigit()):
            return False
        return any(character.isalnum() or character == "_" for character in text)

    def skip_group(self, i: int) -> int:
        """The index after token ``i``, or after the closing parenthesis if ``i`` opens one."""
        return self.closing.get(i, len(self) - 1) + 1 if self.upper(i) == "(" else i + 1

    def skip_name(self, i: int) -> int:
        """The index after the possibly qualified name that starts at ``i``."""
        while True:
            while self.upper(i) in ("@", "#", "."):
                i += 1
            # A sqlcmd variable, $(Db), can be a part of a name or the start of one.
            if self.upper(i) == "$" and self.upper(i + 1) == "(":
                i = self.skip_group(i + 1)
                if self.upper(i) != "." and not self._touches_previous(i):
                    return i
                continue
            i += 1
            if self.upper(i) != ".":
                return i

    def name_start(self, i: int) -> int:
        """The index where the possibly qualified name that ends at ``i`` starts."""
        while True:
            if self.upper(i - 1) in (".", "@", "#"):
                i -= 1
                if self.upper(i) == ".":
                    while self.upper(i - 1) == ".":
                        i -= 1
                    i = self._part_start(i - 1)
            elif self._part_start(i - 1) < i - 1:  # $(Db)_Archive
                i = self._part_start(i - 1)
            else:
                return i

    def _part_start(self, i: int) -> int:
        """``i``, or the ``$`` of the sqlcmd variable whose ``)`` is at ``i``."""
        opening = self.opening.get(i)
        if opening is not None and self.upper(opening - 1) == "$":
            return opening - 1
        return i

    def _touches_previous(self, i: int) -> bool:
        return 0 < i < len(self) and self.tokens[i - 1].end + 1 == self.tokens[i].start

    def _alone_on_line(self, sql: str, i: int) -> bool:
        token = self.tokens[i]
        before = sql[sql.rfind("\n", 0, token.start) + 1 : token.start]
        end_of_line = sql.find("\n", token.end + 1)
        after = sql[token.end + 1 : end_of_line if end_of_line >= 0 else len(sql)]
        return not before.strip() and _GO_REST_OF_LINE.fullmatch(after) is not None

    def _match_parentheses(self) -> None:
        open_parentheses: list[int] = []
        for i, word in enumerate(self._upper):
            if word == ")" and open_parentheses:
                start = open_parentheses.pop()
                self.closing[start] = i
                self.opening[i] = start
            self.parent.append(open_parentheses[-1] if open_parentheses else TOP_LEVEL)
            if word == "(":
                open_parentheses.append(i)

    def _match_cases(self) -> None:
        depth = 0
        for i, word in enumerate(self._upper):
            if word == "CASE":
                depth += 1
            self.case_depth.append(depth)
            if word == "END" and depth:
                depth -= 1
                self.case_ends.add(i)
