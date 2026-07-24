import hashlib
import io

import pytest

from razerfw.fetch.download import download_firmware
from razerfw.fetch.errors import ChecksumMismatch

PAYLOAD = b"fake installer bytes"
DIGEST = hashlib.sha256(PAYLOAD).hexdigest()


def opener_for(data):
    return lambda url: io.BytesIO(data)


def test_downloads_and_returns_cached_path(tmp_path):
    path = download_firmware("https://x.invalid/a.exe", DIGEST, tmp_path, opener=opener_for(PAYLOAD))
    assert path.exists()
    assert path.read_bytes() == PAYLOAD
    assert DIGEST in path.name


def test_rejects_checksum_mismatch(tmp_path):
    with pytest.raises(ChecksumMismatch):
        download_firmware("https://x.invalid/a.exe", "00" * 32, tmp_path, opener=opener_for(PAYLOAD))


def test_mismatch_leaves_no_partial_file(tmp_path):
    with pytest.raises(ChecksumMismatch):
        download_firmware("https://x.invalid/a.exe", "00" * 32, tmp_path, opener=opener_for(PAYLOAD))
    assert list(tmp_path.iterdir()) == []


def test_cache_hit_skips_download(tmp_path):
    download_firmware("https://x.invalid/a.exe", DIGEST, tmp_path, opener=opener_for(PAYLOAD))

    def exploding_opener(url):
        raise AssertionError("should not re-download on cache hit")

    path = download_firmware("https://x.invalid/a.exe", DIGEST, tmp_path, opener=exploding_opener)
    assert path.read_bytes() == PAYLOAD


def test_case_insensitive_checksum(tmp_path):
    path = download_firmware("https://x.invalid/a.exe", DIGEST.upper(), tmp_path, opener=opener_for(PAYLOAD))
    assert path.exists()
