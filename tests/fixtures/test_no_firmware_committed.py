"""Guard: no committed fixture may hold real firmware payload (constraint 1).

Runs in CI with zero hardware. It is a no-op until Part 4 commits the real
golden trace, then it becomes the tripwire against an accidental firmware commit.
"""

import json
from pathlib import Path

from razerfw.transport.golden_trace import (
    MAX_INLINE_BYTES,
    assert_firmware_free,
    load_golden_trace,
)

FIXTURES_DIR = Path(__file__).parent


def _golden_trace_files():
    return sorted(FIXTURES_DIR.rglob("*.json"))


def test_no_golden_trace_holds_inline_firmware():
    files = _golden_trace_files()
    for path in files:
        doc = json.loads(path.read_text())
        if "transfers" not in doc:
            continue  # not a golden trace
        assert_firmware_free(load_golden_trace(path))


def test_no_oversized_binary_committed_under_fixtures():
    """A raw binary blob above the inline threshold under tests/fixtures is almost
    certainly leaked firmware -- only small text/JSON fixtures belong here."""
    offenders = []
    for path in FIXTURES_DIR.rglob("*"):
        if "__pycache__" in path.parts:
            continue  # pytest's own bytecode cache, not a committed fixture
        if not path.is_file() or path.suffix in {".json", ".py", ".md", ".txt", ".yaml"}:
            continue
        if path.stat().st_size > MAX_INLINE_BYTES:
            offenders.append(f"{path} ({path.stat().st_size} bytes)")
    assert not offenders, "unexpected large binary fixtures (possible firmware): " + ", ".join(offenders)
