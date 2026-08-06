"""Parse OpenRazer firmware strings like "v1.0" into a Version.

Used by both the sysfs and D-Bus read sources, which return the same string.

The rendering is **driver-dependent**, so do not assume a base:

- ``razerkraken_driver.c`` (BlackShark and siblings) uses ``"v%x.%x"`` — the two
  EEPROM bytes are BCD, so hex formatting is what reproduces them.
- ``razermouse_driver.c`` (the DeathAdder V2 X HyperSpeed, and mice generally)
  uses ``"v%d.%d"`` over ``response.arguments[0..1]`` — plain decimal.

We parse **decimal only** (``Version.parse``), which is deliberate and safe in
both cases: for components 0x0-0x9 the two renderings are identical; a BCD byte
like 0x13 prints "13" under ``%x`` and decimal 13 is the intended reading; and a
non-BCD byte >= 0x0A prints a hex letter that the parser rejects, yielding
``None``. ``None`` means "unknown" and callers must never treat it as up to date
(see ``core.version.Version.parse`` and docs/known-issues).
"""

from __future__ import annotations

from razerfw.core.version import Version


def parse_openrazer_version(raw: str) -> Version | None:
    text = raw.strip()
    text = text[1:] if text[:1] in ("v", "V") else text
    return Version.parse(text)
