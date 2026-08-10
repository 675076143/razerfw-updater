"""Read-only rung-1 probe: the Airoha ``0x1C07`` version read.

This lives beside the drivers rather than inside ``KrakenDriver`` on purpose. The
Task-1 safety pin asserts ``KrakenDriver`` inherits ``RazerDriver``'s
``NotImplementedError`` flash stubs and grows no new method; putting the probe in a
separate module keeps that pin meaning exactly what it means today.

The probe is structurally read-only: the ``race_frame`` allowlist (re-checked by
``RaceTransport.send``) bounds every send to a read-only opcode, and this module
only ever calls ``build_version_read_report``, so in practice it sends nothing
but ``0x1C07``. A device rejection, a non-zero status, or a timeout is a
**terminal, reported result** -- never a reason to send ``0x1C08`` or escalate. A
clean documented failure is an acceptable outcome.

``0x1C07`` is per role: ``role 0x00`` = agent (``RACE_FW_VERSION_AGENT``),
``role 0x01`` = partner (``RACE_FW_VERSION_PARTNER``) -- both values confirmed in
``docs/re/airoha-flash-protocol.md`` (*Version read*). The headset gates its flash
on the partner version, so the headset is probed for both roles; the dongle for
agent only.
"""

from __future__ import annotations

from dataclasses import dataclass

from razerfw.transport import race_frame as rf
from razerfw.transport.base import TransportError

#: BlackShark USB PIDs.
PID_HEADSET = 0x0576
PID_DONGLE = 0x0577


@dataclass(frozen=True)
class RoleResult:
    """The outcome of one role's version read. ``ok`` means a status-0 reply."""

    role: int
    ok: bool
    text: str | None = None
    status: int | None = None
    raw: bytes | None = None
    error: str | None = None

    @property
    def role_name(self) -> str:
        return {rf.ROLE_AGENT: "agent", rf.ROLE_PARTNER: "partner"}.get(
            self.role, f"role-{self.role:#04x}"
        )


def probe_role(transport, role: int) -> RoleResult:
    """Send one ``0x1C07`` read for ``role`` and parse the reply.

    Never raises for a device-side condition: a transport error, a bad wrapper or
    a non-zero status all come back as a failed ``RoleResult`` so the caller can
    report them verbatim and stop.
    """
    report = rf.build_version_read_report(role)
    try:
        transport.send(report)
        raw = transport.read_reply(is_complete=rf.looks_like_version_reply)
    except (TransportError, rf.RaceFrameError) as exc:
        return RoleResult(role=role, ok=False, error=str(exc))

    try:
        reply = rf.parse_version_reply(raw)
    except rf.RaceFrameError as exc:
        return RoleResult(role=role, ok=False, raw=raw, error=str(exc))

    if not reply.ok:
        return RoleResult(
            role=role,
            ok=False,
            text=reply.text,
            status=reply.status,
            raw=raw,
            error=f"device returned non-zero status {reply.status:#04x}",
        )
    return RoleResult(
        role=role, ok=True, text=reply.text, status=reply.status, raw=raw
    )


def roles_for(product_id: int) -> tuple[int, ...]:
    """Which roles to probe for a given BlackShark PID."""
    if product_id == PID_HEADSET:
        return (rf.ROLE_AGENT, rf.ROLE_PARTNER)
    return (rf.ROLE_AGENT,)


def probe_device(transport, *, product_id: int) -> list[RoleResult]:
    """Probe every role appropriate for ``product_id``; failures do not cascade."""
    return [probe_role(transport, role) for role in roles_for(product_id)]


# --- runnable entry point ------------------------------------------------------


def _format(result: RoleResult) -> str:
    if result.ok:
        return f"  {result.role_name}: OK  version={result.text!r}"
    detail = result.error or "unknown failure"
    extra = f" (raw={result.raw.hex(' ')})" if result.raw else ""
    return f"  {result.role_name}: FAILED  {detail}{extra}"


def main(argv: list[str] | None = None) -> int:
    """Run rung 1 against the connected BlackShark (needs sudo for the node).

    Read-only. Prints each role's result verbatim and returns 0 if any role
    answered, 1 otherwise -- a clean documented failure is a valid outcome.
    """
    from razerfw.core.detect import detect_devices
    from razerfw.transport.race import RaceTransport

    devices = [
        d
        for d in detect_devices()
        if d.product_id in (PID_HEADSET, PID_DONGLE) and d.hidraw_path is not None
    ]
    if not devices:
        print("no connected BlackShark (1532:0576 / 1532:0577) with a hidraw node")
        return 1

    any_ok = False
    for device in devices:
        print(f"{device.usb_id} @ {device.hidraw_path}")
        try:
            transport = RaceTransport(device.hidraw_path)
        except TransportError as exc:
            print(f"  could not open: {exc}")
            continue
        try:
            for result in probe_device(transport, product_id=device.product_id):
                print(_format(result))
                any_ok = any_ok or result.ok
        finally:
            transport.close()
    return 0 if any_ok else 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
