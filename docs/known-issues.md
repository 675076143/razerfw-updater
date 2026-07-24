# Known issues

Deferred defects with a decision attached. Each entry says why it is safe to
defer and what would force it to be fixed.

## `sha256: null` coerces to the string `"None"` (index loader)

**Where:** `src/razerfw/index/schema.py`, `_require_str`.

**What:** A field written with an explicit null value, e.g. `sha256:` with no
value or `sha256: null`, is not treated as missing. `key not in raw` is `False`
when the key is present with a `None` value, so the field coerces to the string
`"None"` instead of raising `missing required field`.

**Why deferred:** Not reachable from the shipped `devices.yaml` today, and it does
not crash — every malformed-input path still raises `IndexError_` rather than an
unhandled exception, which is the invariant Task 4 was commissioned to guarantee.
Surfaced as informational during Task 4 review.

**What forces a fix:** Phase 2's `fetch`/`extract` verifies downloaded blobs
against the `sha256` values in the index. A checksum of `"None"` would fail every
comparison with a confusing message far from the actual cause (a null in the
index). Fix before, or as part of, the checksum-verification work: `_require_str`
should treat a present-but-`None` value the same as a missing key.

## Version rendering: 2-component hardware reads vs 3-component index entries

**Where:** `src/razerfw/drivers/kraken.py` renders a hardware read as
`f"{major}.{minor:02d}"` (e.g. `"2.05"`); `devices.yaml`'s convention is three
components (e.g. `"1.04.00"`).

**What:** `Version` comparison zero-pads, so ordering/equality is always correct
(`2.05` vs `2.05.00` compare equal — tested). But once phase 2 populates real
`firmware:` entries, an up-to-date device's table row could show `CURRENT 2.05`
next to `LATEST 2.05.00`, which reads as a mismatch to a human even though the tool
is right.

**Why deferred:** Both shipped index entries have `firmware: []`, so `LATEST` is
always `-` today — this cannot manifest yet.

**What forces a fix:** Adding the first real `firmware:` entry. Either render both
sides through a common formatter, or have `format_table` display `str(version)`
consistently. Surfaced during the phase-1 final holistic review.
