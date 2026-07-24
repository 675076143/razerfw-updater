"""Dotted-numeric firmware versions (e.g. "1.02.00")."""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import total_ordering

_PATTERN = re.compile(r"^\d+(\.\d+)*$")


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
        return cls(components=tuple(int(p) for p in text.split(".")), raw=text)

    def __str__(self) -> str:
        return self.raw

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Version):
            return NotImplemented
        left, right = _pad(self.components, other.components)
        return left == right

    def __lt__(self, other: Version) -> bool:
        if not isinstance(other, Version):
            return NotImplemented
        left, right = _pad(self.components, other.components)
        return left < right

    def __hash__(self) -> int:
        stripped = list(self.components)
        while stripped and stripped[-1] == 0:
            stripped.pop()
        return hash(tuple(stripped))
