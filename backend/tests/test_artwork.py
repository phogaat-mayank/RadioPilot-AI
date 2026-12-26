"""Unit tests for embedded album artwork extraction and caching."""

from __future__ import annotations

from pathlib import Path
import struct

from core.config import settings
from services.artwork import (
    cache_song_artwork,
    delete_cached_artwork,
    extract_embedded_artwork,
    get_or_extract_artwork,
)

FAKE_JPEG = b"\xff\xd8\xff\xe0" + b"JPEGDATA1234567890" * 2
FAKE_PNG = b"\x89PNG\r\n\x1a\n" + b"PNGDATA1234567890" * 2


def _syncsafe(value: int) -> bytes:
    return bytes([
        (value >> 21) & 0x7F,
        (value >> 14) & 0x7F,
        (value >> 7) & 0x7F,
        value & 0x7F,
    ])


def _make_apic_frame(version: int, mime: str, pic_type: int, img: bytes, utf16: bool = False) -> bytes:
    if utf16:
        body = bytes([1]) + mime.encode("latin-1") + b"\x00" + bytes([pic_type]) + b"\xff\xfe\x63\x00\x00\x00" + img
    else:
        body = bytes([0]) + mime.encode("latin-1") + b"\x00" + bytes([pic_type]) + b"cover\x00" + img
    size_bytes = _syncsafe(len(body)) if version == 4 else struct.pack(">I", len(body))
    return b"APIC" + size_bytes + b"\x00\x00" + body


def _make_id3_mp3(version: int, frames: bytes) -> bytes:
    return b"ID3" + bytes([version, 0, 0]) + _syncsafe(len(frames)) + frames + b"\xff\xfb\x90\x00" * 4


def test_extracts_id3v23_front_cover_over_other_image(tmp_path: Path) -> None:
    mp3 = tmp_path / "song.mp3"
    frames = _make_apic_frame(3, "image/png", 0, FAKE_PNG) + _make_apic_frame(3, "image/jpeg", 3, FAKE_JPEG, utf16=True)
    mp3.write_bytes(_make_id3_mp3(3, frames))

    result = extract_embedded_artwork(mp3)
    assert result == (FAKE_JPEG, "image/jpeg")


def test_extracts_id3v24_apic_artwork(tmp_path: Path) -> None:
    mp3 = tmp_path / "song_v24.mp3"
    frames = _make_apic_frame(4, "image/png", 3, FAKE_PNG)
    mp3.write_bytes(_make_id3_mp3(4, frames))

    result = extract_embedded_artwork(mp3)
    assert result == (FAKE_PNG, "image/png")


def test_extracts_flac_picture_block(tmp_path: Path) -> None:
    flac = tmp_path / "track.flac"
    mime = b"image/png"
    block = (
        struct.pack(">II", 3, len(mime))
        + mime
        + struct.pack(">I", 0)
        + struct.pack(">IIII", 500, 500, 24, 0)
        + struct.pack(">I", len(FAKE_PNG))
        + FAKE_PNG
    )
    # Block header: last=1 (0x80) | type=6 (picture)
    header = bytes([0x86]) + len(block).to_bytes(3, "big")
    flac.write_bytes(b"fLaC" + header + block)

    result = extract_embedded_artwork(flac)
    assert result == (FAKE_PNG, "image/png")


def test_cache_negative_marker_and_cleanup(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(settings, "media_directory", str(tmp_path))
    empty_mp3 = tmp_path / "plain.mp3"
    empty_mp3.write_bytes(b"\xff\xfb\x90\x00" * 10)

    assert cache_song_artwork(9001, empty_mp3) is None
    assert (tmp_path / ".artwork" / "9001.none").is_file()
    assert get_or_extract_artwork(9001, empty_mp3) is None

    cover_mp3 = tmp_path / "cover.mp3"
    cover_mp3.write_bytes(_make_id3_mp3(3, _make_apic_frame(3, "image/jpeg", 3, FAKE_JPEG)))
    cached = cache_song_artwork(9002, cover_mp3)
    assert cached is not None
    cached_path, mime = cached
    assert mime == "image/jpeg"
    assert cached_path.read_bytes() == FAKE_JPEG

    delete_cached_artwork(9001)
    delete_cached_artwork(9002)
    assert not list((tmp_path / ".artwork").glob("900*"))
