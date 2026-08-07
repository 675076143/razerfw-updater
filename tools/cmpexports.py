"""Compare shared exports between two builds of a vendor PE (e.g. FWUpdaterDLL).

    python3 tools/cmpexports.py <new.dll> <old.dll>

For each shared export, disassemble from its RVA to the next export's RVA and
diff the instruction streams with absolute addresses masked out. Absolute
operands must differ (different link layout); anything else is a real change.

⚠ Function extents are approximated as "this export's RVA to the next export's
RVA", so any function followed by non-exported helpers reads as much larger than
it is. Treat the line counts as a same/differs signal ONLY -- confirm real sizes
by disassembling to the actual `ret`. Getting this wrong once made
EnterDeviceMode look 14x bigger than it is; see docs/re/ornata-v3-x-updater.md.

Written for the Ornata V3 X (2025) vs DeathAdder V2 X (2022) FWUpdaterDLL
comparison. objdump is authoritative for these binaries -- Ghidra silently drops
code in them (see CLAUDE.md).
"""
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from expmap import exports

BASE = 0x10000000
if len(sys.argv) != 3:
    sys.exit(__doc__)
ORN, DA = sys.argv[1], sys.argv[2]

ABS = re.compile(r"0x[0-9a-f]{7,}")


def disasm(path, start, stop):
    out = subprocess.run(
        ["objdump", "-d", "--no-show-raw-insn",
         f"--start-address={start:#x}", f"--stop-address={stop:#x}", path],
        capture_output=True, text=True).stdout
    lines = []
    for line in out.splitlines():
        m = re.match(r"^[0-9a-f]+:\t(.*)", line)
        if m:
            text = m.group(1).strip()
            if text in ("int3", "nop") or text.startswith("nop"):
                continue  # inter-function alignment padding
            lines.append(ABS.sub("ABS", text))
    return lines


def bounds(exp):
    """name -> (start_va, stop_va) using the next export as the end marker."""
    rvas = sorted(set(exp.values()))
    nxt = {r: (rvas[i + 1] if i + 1 < len(rvas) else r + 0x400)
           for i, r in enumerate(rvas)}
    return {n: (BASE + r, BASE + nxt[r]) for n, r in exp.items()}


orn_e, da_e = exports(ORN), exports(DA)
orn_b, da_b = bounds(orn_e), bounds(da_e)

shared = sorted(set(orn_e) & set(da_e))
same = diff = 0
print(f"{'export':<26} {'2025':>7} {'2022':>7}  verdict")
print("-" * 60)
for name in shared:
    a = disasm(ORN, *orn_b[name])
    b = disasm(DA, *da_b[name])
    if a == b:
        verdict, mark = "identical", "="
        same += 1
    else:
        # count differing lines among the common prefix length
        n = min(len(a), len(b))
        d = sum(1 for i in range(n) if a[i] != b[i]) + abs(len(a) - len(b))
        verdict, mark = f"DIFFERS ({d} line(s))", "!"
        diff += 1
    print(f"{mark} {name:<24} {len(a):>7} {len(b):>7}  {verdict}")

print("-" * 60)
print(f"{same} identical, {diff} differing, of {len(shared)} shared exports")
