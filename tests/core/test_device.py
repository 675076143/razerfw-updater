from pathlib import Path

from razerfw.core.device import DetectedDevice


def make(vid=0x1532, pid=0x0576):
    return DetectedDevice(
        vendor_id=vid, product_id=pid, name="Razer Test", hidraw_path=Path("/dev/hidraw6")
    )


def test_usb_id_is_lowercase_zero_padded():
    assert make().usb_id == "1532:0576"


def test_usb_id_pads_small_product_ids():
    assert make(pid=0x0001).usb_id == "1532:0001"
