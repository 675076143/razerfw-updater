"""Build the markdown inventory that accompanies a provenance contribution.

The report is the head start for a later RE pass: which files the updater
unpacks to (with hashes, so nobody has to re-download to compare), and which
resource-key families its .NET resources carry (so a reader recognises a
known encoding at a glance). Scalar metadata values are printed verbatim --
they are exactly the `PID<N>`/`DevFWVer<N>` facts a reviewer needs.

A family's members are only worth printing individually once -- past that,
the family-count line already says everything a reader needs, and printing
a few anyway (because they happened to be short) reads as if those members
were singled out for a reason. `_MAX_SCALAR_FAMILY_SIZE` draws that line.
It cannot be "family count > 1": on a 2-device updater every genuine
per-device scalar (`PID1`/`PID2`, `DevFWVer1`/`DevFWVer2`, ...) has count
exactly 2, so that filter would delete the scalar section entirely."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable
from pathlib import Path

_TRAILING_DIGITS = re.compile(r"\d+$")

#: Above this many members, a family is bulk data (line/sector tables), not
#: scalar metadata -- even if individual members are short enough to pass
#: the length check. Verified against the real Ornata resources: every
#: genuine per-device scalar has family size <= 2; only the `Dev*FWLine`
#: tables (1229/1237 members) exceed this.
_MAX_SCALAR_FAMILY_SIZE = 8


def group_key_families(keys: Iterable[str]) -> dict[str, int]:
    """Collapse `FooLine0..FooLine1236` into {"FooLine": 1237}."""
    groups: dict[str, int] = {}
    for key in keys:
        family = _TRAILING_DIGITS.sub("", key) or key
        groups[family] = groups.get(family, 0) + 1
    return dict(sorted(groups.items()))


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while chunk := handle.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def inventory_markdown(
    extracted_dir: Path,
    resources_by_file: dict[str, dict[str, object]],
) -> str:
    lines = ["# Updater inventory", ""]

    lines.append("## Extracted files")
    lines.append("")
    for path in sorted(extracted_dir.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(extracted_dir)
        lines.append(f"- `{rel}` — {path.stat().st_size} bytes, sha256 `{_sha256(path)}`")
    lines.append("")

    for name, resources in sorted(resources_by_file.items()):
        families = group_key_families(resources.keys())

        # Sample one member's type per family, so an unfamiliar family
        # (e.g. a raw byte[] sector table) is recognisable at a glance
        # without a full type histogram.
        family_types: dict[str, str] = {}
        for key, value in resources.items():
            family = _TRAILING_DIGITS.sub("", key) or key
            family_types.setdefault(family, type(value).__name__)

        lines.append(f"## Resource key families in `{name}`")
        lines.append("")
        for family, count in families.items():
            lines.append(f"- `{family}` × {count} ({family_types[family]})")
        lines.append("")
        lines.append("### Scalar metadata (non-line values)")
        lines.append("")
        for key in sorted(resources):
            value = resources[key]
            family = _TRAILING_DIGITS.sub("", key) or key
            if (
                isinstance(value, (int, str))
                and len(str(value)) <= 40
                and families[family] <= _MAX_SCALAR_FAMILY_SIZE
            ):
                lines.append(f"- {key} = {value!r}")
        lines.append("")

    return "\n".join(lines)
