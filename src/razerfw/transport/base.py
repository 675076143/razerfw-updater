"""Transport abstraction: how reports get to and from a device."""

from __future__ import annotations

from typing import Protocol, runtime_checkable


class TransportError(Exception):
    """Raised when a device cannot be reached or does not respond."""


@runtime_checkable
class Transport(Protocol):
    def send_feature_report(self, payload: bytes) -> None: ...
    def get_feature_report(self) -> bytes: ...
    def close(self) -> None: ...


class FakeTransport:
    """In-memory transport for tests. Records sends, replays queued responses."""

    def __init__(self, responses: list[bytes]) -> None:
        self.sent: list[bytes] = []
        self._responses = list(responses)
        self.closed = False

    def send_feature_report(self, payload: bytes) -> None:
        self.sent.append(payload)

    def get_feature_report(self) -> bytes:
        if not self._responses:
            raise TransportError("no queued response")
        return self._responses.pop(0)

    def close(self) -> None:
        self.closed = True

    def __enter__(self) -> FakeTransport:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()
