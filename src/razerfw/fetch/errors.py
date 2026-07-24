"""Errors raised by the fetch layer."""

from __future__ import annotations


class FetchError(Exception):
    """Base class for download/extract failures."""


class ChecksumMismatch(FetchError):
    """A downloaded file or extracted blob did not match its expected sha256.

    There is deliberately no flag anywhere that bypasses this. See CLAUDE.md.
    """


class ExtractError(FetchError):
    """The SFX could not be unpacked, or an expected blob was absent."""
