"""Metadata index: what firmware exists, for which device.

The index ships inside the installed package and is never fetched over the
network. Updating it means updating razerfw.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

import yaml

from razerfw.core.version import Version

SCHEMA_VERSION = 1
_USB_ID = re.compile(r"^[0-9a-fA-F]{4}:[0-9a-fA-F]{4}$")


class IndexError_(Exception):
    """Raised when the index file is malformed. Named with a trailing underscore
    to avoid shadowing the builtin IndexError."""


def _require_str(raw: dict, key: str, path: Path, context: str) -> str:
    """Fetch a required string field, naming what is missing and where.

    devices.yaml is community-maintained, so a contributor who omits a field
    must get an actionable message. Direct indexing would raise a bare
    KeyError, which the CLI does not catch — it only handles IndexError_.
    """
    if key not in raw:
        raise IndexError_(f"{path}: {context}: missing required field {key!r}")
    return str(raw[key])


class Trust(Enum):
    UNTESTED = "untested"
    COMMUNITY_TESTED = "community-tested"
    MAINTAINER_VERIFIED = "maintainer-verified"


@dataclass(frozen=True)
class Blob:
    role: str
    path: str
    sha256: str


@dataclass(frozen=True)
class FirmwareRelease:
    version: Version
    url: str
    sha256: str
    blobs: tuple[Blob, ...]


@dataclass(frozen=True)
class IndexEntry:
    name: str
    usb_id: str          # normalised lowercase "1532:0576"
    driver: str
    trust: Trust
    bootloader_usb_id: str | None
    notes: str
    firmware: tuple[FirmwareRelease, ...]

    @property
    def latest(self) -> FirmwareRelease | None:
        """Highest version, not last listed — ordering in the file is not trusted."""
        if not self.firmware:
            return None
        return max(self.firmware, key=lambda release: release.version)


@dataclass(frozen=True)
class Index:
    devices: tuple[IndexEntry, ...]

    @classmethod
    def load(cls, path: Path) -> Index:
        try:
            data = yaml.safe_load(path.read_text()) or {}
        except yaml.YAMLError as exc:
            raise IndexError_(f"{path}: invalid YAML: {exc}") from exc

        if not isinstance(data, dict):
            raise IndexError_(
                f"{path}: top-level document must be a mapping, got {type(data).__name__}"
            )

        version = data.get("schema_version")
        if version != SCHEMA_VERSION:
            raise IndexError_(
                f"{path}: unsupported schema_version {version!r}, expected {SCHEMA_VERSION}"
            )

        devices = data.get("devices")
        if devices is None:
            raise IndexError_(f"{path}: missing required top-level 'devices' key")
        if not isinstance(devices, list):
            raise IndexError_(
                f"{path}: 'devices' must be a list, got {type(devices).__name__}"
            )

        return cls(devices=tuple(cls._entry(raw, path) for raw in devices))

    @staticmethod
    def _entry(raw: object, path: Path) -> IndexEntry:
        if not isinstance(raw, dict):
            raise IndexError_(
                f"{path}: each device entry must be a mapping, got {type(raw).__name__}"
            )

        usb_id = str(raw.get("usb_id", ""))
        if not _USB_ID.match(usb_id):
            raise IndexError_(f"{path}: malformed usb_id {usb_id!r}, expected 'vvvv:pppp'")

        try:
            trust = Trust(raw.get("trust"))
        except ValueError as exc:
            valid = ", ".join(t.value for t in Trust)
            raise IndexError_(
                f"{path}: {usb_id}: unknown trust {raw.get('trust')!r}, expected one of: {valid}"
            ) from exc

        releases = []
        for entry in raw.get("firmware") or []:
            if not isinstance(entry, dict):
                raise IndexError_(
                    f"{path}: {usb_id}: each firmware entry must be a mapping, "
                    f"got {type(entry).__name__}"
                )
            parsed = Version.parse(entry.get("version"))
            if parsed is None:
                raise IndexError_(
                    f"{path}: {usb_id}: unparseable firmware version {entry.get('version')!r}"
                )
            where = f"{usb_id} firmware {parsed}"
            releases.append(
                FirmwareRelease(
                    version=parsed,
                    url=_require_str(entry, "url", path, where),
                    sha256=_require_str(entry, "sha256", path, where),
                    blobs=tuple(
                        Blob(
                            role=_require_str(b, "role", path, where),
                            path=_require_str(b, "path", path, where),
                            sha256=_require_str(b, "sha256", path, where),
                        )
                        for b in entry.get("blobs") or []
                    ),
                )
            )

        return IndexEntry(
            name=_require_str(raw, "name", path, usb_id),
            usb_id=usb_id.lower(),
            driver=_require_str(raw, "driver", path, usb_id),
            trust=trust,
            bootloader_usb_id=raw.get("bootloader_usb_id"),
            notes=raw.get("notes", ""),
            firmware=tuple(releases),
        )
