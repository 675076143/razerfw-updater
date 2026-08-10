"""Read-only ladder probe: rung 1 (0x1C07) -> rung 2 (0x1C00) -> rung 4 (0x0431).

Beside race_probe.py, not inside KrakenDriver, so the Task-1 safety pin keeps its
meaning. Structurally read-only: it can only build READ_ONLY_OPCODES, re-checked by
RaceTransport.send. Every rung failure is a terminal, recorded result -- a cold
rejection of a flash-plane command (the vendor never inquires without opening a
session with 0x1C08) is EXPECTED and ACCEPTABLE. Nothing here ever sends 0x1C08 or
any other destructive command; there is no escalation path, by construction.

Every failure path records whatever bytes the device actually sent, not just
whether it answered: an ack (0x5B) arriving alone ahead of -- or instead of -- the
0x5D event it should carry is exactly the shape Gap 35 exists to investigate, and a
bare timeout with zero recorded bytes would answer nothing about it. That is why
``read_reply``'s ``TransportError`` (see ``transport/race.py``) carries the last
polled report as ``last_report``, and every rung here reads it back out.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from razerfw.drivers import race_probe
from razerfw.transport import race_frame as rf
from razerfw.transport.base import TransportError

#: Region size for the rung-4 self-consistency reads (host-image-free): one 4 KB
#: block, or half the reported length if the partition is smaller than two blocks.
_PROBE_BLOCK = 0x1000
#: Role for the rung-4 reads. Agent only -- distinguishing the partner/slave image
#: is Gap 30 and out of scope for this read-only cycle.
_RUNG4_ROLE = rf.ROLE_AGENT


@dataclass(frozen=True)
class RungResult:
    rung: int
    name: str
    ok: bool
    fields: dict = field(default_factory=dict)
    raw: bytes | None = None
    frames: tuple = ()
    error: str | None = None


@dataclass(frozen=True)
class LadderResult:
    product_id: int
    rung1: list  # list[race_probe.RoleResult]
    rung2: RungResult
    rung4: RungResult | None

    @property
    def any_answered(self) -> bool:
        return any(r.ok for r in self.rung1) or self.rung2.ok


def _frame_list(raw: bytes | None) -> tuple:
    if not raw or len(raw) < 3:
        return ()
    return tuple(rf.walk_frames(raw[3 : 3 + raw[1]]))


def run_inquiry(transport) -> RungResult:
    """Rung 2. All four 'did not cleanly answer' shapes stop the ladder here."""
    report = rf.build_inquiry_report()
    try:
        transport.send(report)
        raw = transport.read_reply(is_complete=rf.looks_like_inquiry_reply)
    except (TransportError, rf.RaceFrameError) as exc:
        # Record whatever the device actually sent, even though it did not satisfy
        # the predicate -- an ack arriving alone is exactly the Gap 35 shape, and a
        # bare timeout with no bytes would answer nothing.
        seen = getattr(exc, "last_report", None)
        return RungResult(2, "inquiry", ok=False, raw=seen,
                          frames=_frame_list(seen), error=str(exc))
    frames = _frame_list(raw)
    try:
        reply = rf.parse_inquiry_reply(raw)
    except rf.RaceFrameError as exc:
        return RungResult(2, "inquiry", ok=False, raw=raw, frames=frames, error=str(exc))
    fields = {
        "byte1_partition_id_or_count": reply.byte1_partition_id_or_count,
        "storage_type": reply.storage_type,
        "address": reply.address,
        "length": reply.length,
    }
    if not reply.ok:
        return RungResult(2, "inquiry", ok=False, raw=raw, frames=frames,
                          fields=fields, error=f"non-zero status {reply.status:#04x}")
    return RungResult(2, "inquiry", ok=True, raw=raw, frames=frames, fields=fields)


def _read_sha256(transport, *, storage_type, address, length):
    report = rf.build_sha256_report(
        storage_type=storage_type, role=_RUNG4_ROLE, address=address, length=length)
    transport.send(report)
    raw = transport.read_reply(is_complete=rf.looks_like_sha256_reply)
    return rf.parse_sha256_reply(raw), raw


def run_sha256_checks(transport, *, storage_type, address, length) -> RungResult:
    """Rung 4: determinism (same region twice) + discrimination (two regions)."""
    block = max(1, min(_PROBE_BLOCK, length // 2)) if length else _PROBE_BLOCK
    region_a = (address, block)
    region_b = (address + block, block)
    try:
        a1, raw1 = _read_sha256(transport, storage_type=storage_type,
                                address=region_a[0], length=region_a[1])
        a2, _ = _read_sha256(transport, storage_type=storage_type,
                             address=region_a[0], length=region_a[1])
        b1, _ = _read_sha256(transport, storage_type=storage_type,
                             address=region_b[0], length=region_b[1])
    except (TransportError, rf.RaceFrameError) as exc:
        seen = getattr(exc, "last_report", None)
        return RungResult(4, "sha256", ok=False, raw=seen,
                          frames=_frame_list(seen), error=str(exc))
    determinism = a1.digest == a2.digest
    discrimination = b1.digest != a1.digest
    fields = {
        "region_a": region_a,
        "region_b": region_b,
        "digest_a": a1.digest.hex(),
        "digest_b": b1.digest.hex(),
        "address_echo": a1.address_echo,
        "determinism": determinism,
        "discrimination": discrimination,
    }
    return RungResult(4, "sha256", ok=(determinism and discrimination),
                      raw=raw1, frames=_frame_list(raw1), fields=fields,
                      error=None if (determinism and discrimination)
                      else "determinism/discrimination check failed")


def run_ladder(transport, *, product_id: int) -> LadderResult:
    rung1 = race_probe.probe_device(transport, product_id=product_id)
    rung2 = run_inquiry(transport)
    if not rung2.ok:
        return LadderResult(product_id, rung1, rung2, None)
    rung4 = run_sha256_checks(
        transport,
        storage_type=rung2.fields["storage_type"],
        address=rung2.fields["address"],
        length=rung2.fields["length"],
    )
    return LadderResult(product_id, rung1, rung2, rung4)


# --- runnable entry point ------------------------------------------------------

def _format_rung(r: RungResult) -> str:
    head = f"  rung {r.rung} ({r.name}): {'OK' if r.ok else 'FAILED'}"
    if r.fields:
        head += "  " + " ".join(f"{k}={v}" for k, v in r.fields.items())
    if r.error:
        head += f"  [{r.error}]"
    if r.raw:
        head += f"\n    raw={r.raw.hex(' ')}"
        head += f"\n    frames={[(hex(f.race_type), f.packet_len) for f in r.frames]}"
    return head


def main(argv: list[str] | None = None) -> int:
    """Run the read-only ladder against the connected BlackShark(s). Needs sudo.

    Dongle (0x0577) is probed first when present. Read-only throughout; a clean
    documented refusal is a valid outcome. Returns 0 if anything answered at all.
    """
    from razerfw.core.detect import detect_devices
    from razerfw.transport.race import RaceTransport

    pids = (race_probe.PID_DONGLE, race_probe.PID_HEADSET)
    devices = [d for d in detect_devices()
               if d.product_id in pids and d.hidraw_path is not None]
    # Dongle first.
    devices.sort(key=lambda d: 0 if d.product_id == race_probe.PID_DONGLE else 1)
    if not devices:
        print("no connected BlackShark (1532:0576 / 1532:0577) with a hidraw node")
        return 1

    any_answered = False
    for device in devices:
        print(f"{device.usb_id} @ {device.hidraw_path}")
        try:
            transport = RaceTransport(device.hidraw_path)
        except TransportError as exc:
            print(f"  could not open: {exc}")
            continue
        try:
            result = run_ladder(transport, product_id=device.product_id)
            for role in result.rung1:
                print(race_probe._format(role))
            print(_format_rung(result.rung2))
            if result.rung4 is not None:
                print(_format_rung(result.rung4))
            any_answered = any_answered or result.any_answered
        finally:
            transport.close()
    return 0 if any_answered else 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
