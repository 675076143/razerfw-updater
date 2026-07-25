import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))

from scrub_capture import parse_tshark_fields  # noqa: E402

# Fields, in order, matching the tshark -T fields -e … invocation:
#   direction | transfer_type | bmRequestType | bRequest | wValue | wIndex | wLength | capdata
CANNED = "\n".join([
    # a control OUT with a 2-byte payload
    "0|0x02|0x21|0x09|0x0300|0x0005|0x0002|01:02",
    # an interrupt IN with no data
    "1|0x01||||||",
    # a bulk OUT firmware-ish chunk
    "0|0x03||||||de:ad:be:ef",
])


def test_parse_maps_direction_type_setup_and_data():
    transfers = parse_tshark_fields(CANNED)
    assert transfers[0]["dir"] == "OUT"
    assert transfers[0]["transfer_type"] == "control"
    assert transfers[0]["setup"] == {
        "bmRequestType": "0x21", "bRequest": "0x09",
        "wValue": "0x0300", "wIndex": "0x0005", "wLength": "0x0002",
    }
    assert transfers[0]["data"] == b"\x01\x02"

    assert transfers[1]["dir"] == "IN"
    assert transfers[1]["transfer_type"] == "interrupt"
    assert transfers[1]["setup"] is None
    assert transfers[1]["data"] == b""

    assert transfers[2]["transfer_type"] == "bulk"
    assert transfers[2]["data"] == b"\xde\xad\xbe\xef"
