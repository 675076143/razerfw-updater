"""Map export name -> RVA for a PE, from objdump -p output."""
import re
import subprocess
import sys


def exports(path):
    out = subprocess.run(["objdump", "-p", path], capture_output=True, text=True).stdout
    addr_by_ord, name_by_ord = {}, {}
    section = None
    for line in out.splitlines():
        if "Export Address Table -- Ordinal Base" in line:
            section = "addr"
            continue
        if "Ordinal/Name Pointer] Table" in line:
            section = "name"
            continue
        m = re.match(r"\s*\[\s*\d+\]\s*\+base\[\s*(\d+)\]\s+(.*)", line)
        if not m:
            continue
        ordinal, rest = int(m.group(1)), m.group(2).strip()
        if section == "addr":
            rva = re.match(r"([0-9a-f]+)\s+Export RVA", rest)
            if rva:
                addr_by_ord[ordinal] = int(rva.group(1), 16)
        elif section == "name":
            nm = re.match(r"[0-9a-f]{4}\s+(\S+)", rest)
            if nm:
                name_by_ord[ordinal] = nm.group(1)
    return {name_by_ord[o]: addr_by_ord[o] for o in name_by_ord if o in addr_by_ord}


if __name__ == "__main__":
    for name, rva in sorted(exports(sys.argv[1]).items()):
        print(f"{name}\t{rva:#010x}")
