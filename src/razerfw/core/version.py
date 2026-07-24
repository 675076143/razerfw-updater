"""Dotted-numeric firmware versions (e.g. "1.02.00")."""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import total_ordering

_PATTERN = re.compile(r"^\d+(\.\d+)*$", re.ASCII)


def _pad(a: tuple[int, ...], b: tuple[int, ...]) -> tuple[tuple[int, ...], tuple[int, ...]]:
    """Right-pad the shorter tuple with zeros so both compare component-wise."""
    width = max(len(a), len(b))
    return a + (0,) * (width - len(a)), b + (0,) * (width - len(b))


@total_ordering
@dataclass(frozen=True)
class Version:
    components: tuple[int, ...]
    raw: str

    @classmethod
    def parse(cls, text: str | None) -> Version | None:
        """Parse a dotted-numeric version. Returns None if unparseable.

        Callers MUST treat None as "unknown" and never as "up to date".
        """
        if text is None:
            return None
        text = text.strip()
        if not _PATTERN.match(text):
            return None
        try:
            components = tuple(int(p) for p in text.split("."))
        except ValueError:
            # Backstop, not a replacement for the regex gate above: int()
            # rejects absurdly long digit strings (Python's integer-string
            # conversion limit). parse() must never raise.
            return None
        return cls(components=components, raw=text)

    def __str__(self) -> str:
        return self.raw

    def padded(self, width: int = 3) -> str:
        """Render zero-padded to at least `width` components (e.g. '1.0' -> '1.0.0').

        Never truncates: a longer version renders all of its components. Used for
        display so a 2-component hardware read and a 3-component index entry that
        compare equal also *look* equal.
        """
        components = list(self.components)
        while len(components) < width:
            components.append(0)
        return ".".join(str(c) for c in components)

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Version):
            return NotImplemented
        left, right = _pad(self.components, other.components)
        return left == right

    def __lt__(self, other: object) -> bool:
        if not isinstance(other, Version):
            return NotImplemented
        left, right = _pad(self.components, other.components)
        return left < right

    def __hash__(self) -> int:
        stripped = list(self.components)
        while stripped and stripped[-1] == 0:
            stripped.pop()
        return hash(tuple(stripped))
