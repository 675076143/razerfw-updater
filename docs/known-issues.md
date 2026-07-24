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
