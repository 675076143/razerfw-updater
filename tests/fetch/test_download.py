import hashlib
import io

import pytest

from razerfw.fetch.download import download_firmware, download_unpinned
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


def test_download_unpinned_returns_path_and_hash(tmp_path):
    payload = b"exe bytes"
    expected = hashlib.sha256(payload).hexdigest()
    path, digest = download_unpinned(
        "https://example.invalid/u.exe", cache_dir=tmp_path,
        opener=lambda url: io.BytesIO(payload),
    )
    assert digest == expected
    assert path == tmp_path / f"{expected}.exe"
    assert path.read_bytes() == payload


def test_download_unpinned_reuses_existing_file(tmp_path):
    payload = b"exe bytes"
    expected = hashlib.sha256(payload).hexdigest()
    (tmp_path / f"{expected}.exe").write_bytes(payload)

    def explode(url):
        raise AssertionError("network touched despite cache hit")

    # A second call cannot know the hash beforehand -- so unpinned always
    # downloads unless the caller passes the hash it learned last time.
    path, digest = download_unpinned(
        "https://example.invalid/u.exe", cache_dir=tmp_path,
        opener=explode, known_sha256=expected,
    )
    assert digest == expected


def test_download_unpinned_known_sha256_mismatch_redownloads(tmp_path):
    known = "aa" * 32
    (tmp_path / f"{known}.exe").write_bytes(b"stale garbage")

    payload = b"fresh real bytes"
    real_digest = hashlib.sha256(payload).hexdigest()

    path, digest = download_unpinned(
        "https://example.invalid/u.exe", cache_dir=tmp_path,
        opener=lambda url: io.BytesIO(payload), known_sha256=known,
    )
    assert digest == real_digest
    assert path == tmp_path / f"{real_digest}.exe"
    assert path.read_bytes() == payload
