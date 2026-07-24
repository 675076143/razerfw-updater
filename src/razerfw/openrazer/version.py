"""Parse OpenRazer firmware strings like "v1.0" into a Version.

OpenRazer renders firmware as "v%x.%x" (a leading 'v', hex/BCD components). Used
by both the sysfs and D-Bus read sources, which return the same string.
"""

from __future__ import annotations

from razerfw.core.version import Version


def parse_openrazer_version(raw: str) -> Version | None:
    text = raw.strip()
    text = text[1:] if text[:1] in ("v", "V") else text
    return Version.parse(text)
