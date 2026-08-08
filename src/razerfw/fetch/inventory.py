"""Build the markdown inventory that accompanies a provenance contribution.

The report is the head start for a later RE pass: which files the updater
unpacks to (with hashes, so nobody has to re-download to compare), and which
resource-key families its .NET resources carry (so a reader recognises a
known encoding at a glance). Scalar metadata values are printed verbatim --
they are exactly the `PID<N>`/`DevFWVer<N>` facts a reviewer needs."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

_TRAILING_DIGITS = re.compile(r"\d+$")


def group_key_families(keys: list[str]) -> dict[str, int]:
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
        lines.append(f"## Resource key families in `{name}`")
        lines.append("")
        for family, count in group_key_families(list(resources)).items():
            lines.append(f"- `{family}` × {count}")
        lines.append("")
        lines.append("### Scalar metadata (non-line values)")
        lines.append("")
        for key in sorted(resources):
            value = resources[key]
            if isinstance(value, (int, str)) and len(str(value)) <= 40:
                lines.append(f"- {key} = {value!r}")
        lines.append("")

    return "\n".join(lines)
