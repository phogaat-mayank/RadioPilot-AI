"""Embedded album artwork extraction and disk caching for audio library files."""

from __future__ import annotations

from pathlib import Path
import struct

from core.config import settings

_ARTWORK_DIR_NAME = ".artwork"
_MAX_SCAN_BYTES = 10_000_000
_MAX_ARTWORK_BYTES = 5_000_000

_MIME_TO_EXT = {
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
}
_EXT_TO_MIME = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".gif": "image/gif",
}


def artwork_cache_dir() -> Path:
    """Return the hidden artwork cache directory inside media storage."""
    path = settings.media_path / _ARTWORK_DIR_NAME
    path.mkdir(parents=True, exist_ok=True)
    return path


def _syncsafe_int(raw: bytes) -> int:
    return sum((byte & 0x7F) << (7 * (3 - idx)) for idx, byte in enumerate(raw))


def _remove_unsync(data: bytes) -> bytes:
    """Decode ID3 unsynchronization (0xFF 0x00 -> 0xFF)."""
    return data.replace(b"\xff\x00", b"\xff")


def _detect_image_mime(data: bytes, declared_mime: str = "") -> str | None:
    """Detect real image MIME type from magic bytes with declared-MIME fallback."""
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    normalized = declared_mime.strip().lower()
    if normalized in _MIME_TO_EXT:
        return "image/jpeg" if normalized == "image/jpg" else normalized
    return None


def _parse_apic_frame(frame: bytes) -> tuple[bytes, str, int] | None:
    """Parse an ID3v2.3/v2.4 APIC frame into (image_bytes, mime, picture_type)."""
    if len(frame) < 5:
        return None
    encoding = frame[0]
    mime_end = frame.find(b"\x00", 1)
    if mime_end == -1:
        return None
    declared_mime = frame[1:mime_end].decode("latin-1", errors="ignore").strip().lower()
    if mime_end + 1 >= len(frame):
        return None
    pic_type = frame[mime_end + 1]
    desc_start = mime_end + 2
    if encoding in (1, 2):
        # UTF-16 null terminator is 0x00 0x00 aligned on 2-byte boundary
        pos = desc_start
        img_start = -1
        while pos + 1 < len(frame):
            if frame[pos] == 0 and frame[pos + 1] == 0:
                img_start = pos + 2
                break
            pos += 2
        if img_start == -1:
            return None
    else:
        desc_end = frame.find(b"\x00", desc_start)
        if desc_end == -1:
            return None
        img_start = desc_end + 1

    img_bytes = frame[img_start:]
    if len(img_bytes) < 16 or len(img_bytes) > _MAX_ARTWORK_BYTES:
        return None
    # Guard against declared image/jpg/jpeg URL links ("-->")
    if declared_mime == "-->":
        return None
    mime = _detect_image_mime(img_bytes, declared_mime)
    if not mime:
        return None
    return img_bytes, mime, pic_type


def _parse_pic_frame(frame: bytes) -> tuple[bytes, str, int] | None:
    """Parse an ID3v2.2 PIC frame into (image_bytes, mime, picture_type)."""
    if len(frame) < 7:
        return None
    encoding = frame[0]
    fmt = frame[1:4].decode("latin-1", errors="ignore").upper()
    declared_mime = {"JPG": "image/jpeg", "PNG": "image/png", "GIF": "image/gif"}.get(fmt, "")
    pic_type = frame[4]
    desc_start = 5
    if encoding in (1, 2):
        pos = desc_start
        img_start = -1
        while pos + 1 < len(frame):
            if frame[pos] == 0 and frame[pos + 1] == 0:
                img_start = pos + 2
                break
            pos += 2
        if img_start == -1:
            return None
    else:
        desc_end = frame.find(b"\x00", desc_start)
        if desc_end == -1:
            return None
        img_start = desc_end + 1
    img_bytes = frame[img_start:]
    if len(img_bytes) < 16 or len(img_bytes) > _MAX_ARTWORK_BYTES:
        return None
    mime = _detect_image_mime(img_bytes, declared_mime)
    if not mime:
        return None
    return img_bytes, mime, pic_type


def _extract_id3_artwork(path: Path) -> tuple[bytes, str] | None:
    """Extract embedded front cover (or first valid image) from an ID3v2 tag."""
    try:
        with path.open("rb") as f:
            header = f.read(10)
            if len(header) != 10 or header[:3] != b"ID3":
                return None
            version = header[3]
            flags = header[5]
            tag_size = _syncsafe_int(header[6:10])
            payload = f.read(min(tag_size, _MAX_SCAN_BYTES))
    except OSError:
        return None

    tag_unsync = bool(flags & 0x80)
    if tag_unsync and version in (2, 3):
        payload = _remove_unsync(payload)

    offset = 0
    if flags & 0x40 and len(payload) >= 4:
        # Skip extended header
        if version == 4:
            ext_size = _syncsafe_int(payload[:4])
            offset = ext_size
        elif version == 3:
            ext_size = int.from_bytes(payload[:4], "big")
            offset = 4 + ext_size

    best: tuple[bytes, str] | None = None
    while offset < len(payload):
        if version == 2:
            if offset + 6 > len(payload):
                break
            frame_id = payload[offset:offset + 3].decode("ascii", errors="ignore")
            if not frame_id.strip("\x00"):
                break
            frame_size = int.from_bytes(payload[offset + 3:offset + 6], "big")
            frame_end = offset + 6 + frame_size
            if frame_size <= 0 or frame_end > len(payload):
                break
            if frame_id == "PIC":
                parsed = _parse_pic_frame(payload[offset + 6:frame_end])
                if parsed:
                    img, mime, pic_type = parsed
                    if pic_type == 3:
                        return img, mime
                    if best is None:
                        best = (img, mime)
            offset = frame_end
        else:
            if offset + 10 > len(payload):
                break
            frame_id = payload[offset:offset + 4].decode("ascii", errors="ignore")
            if not frame_id.strip("\x00"):
                break
            size_bytes = payload[offset + 4:offset + 8]
            frame_size = _syncsafe_int(size_bytes) if version == 4 else int.from_bytes(size_bytes, "big")
            frame_flags = int.from_bytes(payload[offset + 8:offset + 10], "big")
            frame_end = offset + 10 + frame_size
            if frame_size <= 0 or frame_end > len(payload):
                break
            if frame_id == "APIC":
                frame_data = payload[offset + 10:frame_end]
                if version == 4:
                    # Bit 0 (0x0001): data length indicator present (4 syncsafe bytes)
                    if frame_flags & 0x0001 and len(frame_data) >= 4:
                        frame_data = frame_data[4:]
                    # Bit 1 (0x0002): frame-level unsynchronization
                    if (frame_flags & 0x0002) or tag_unsync:
                        frame_data = _remove_unsync(frame_data)
                parsed = _parse_apic_frame(frame_data)
                if parsed:
                    img, mime, pic_type = parsed
                    if pic_type == 3:
                        return img, mime
                    if best is None:
                        best = (img, mime)
            offset = frame_end

    return best


def _extract_flac_artwork(path: Path) -> tuple[bytes, str] | None:
    """Extract embedded cover art from a FLAC METADATA_BLOCK_PICTURE block."""
    try:
        with path.open("rb") as f:
            if f.read(4) != b"fLaC":
                return None
            best: tuple[bytes, str] | None = None
            while True:
                hdr = f.read(4)
                if len(hdr) < 4:
                    break
                is_last = bool(hdr[0] & 0x80)
                block_type = hdr[0] & 0x7F
                length = int.from_bytes(hdr[1:4], "big")
                if block_type == 6 and length <= _MAX_ARTWORK_BYTES:
                    block = f.read(length)
                    if len(block) >= 32:
                        pic_type = struct.unpack(">I", block[0:4])[0]
                        mime_len = struct.unpack(">I", block[4:8])[0]
                        pos = 8 + mime_len
                        if pos + 4 <= len(block):
                            declared_mime = block[8:pos].decode("latin-1", errors="ignore")
                            desc_len = struct.unpack(">I", block[pos:pos + 4])[0]
                            pos += 4 + desc_len + 16
                            if pos + 4 <= len(block):
                                data_len = struct.unpack(">I", block[pos:pos + 4])[0]
                                img_bytes = block[pos + 4:pos + 4 + data_len]
                                mime = _detect_image_mime(img_bytes, declared_mime)
                                if mime:
                                    if pic_type == 3:
                                        return img_bytes, mime
                                    if best is None:
                                        best = (img_bytes, mime)
                else:
                    f.seek(length, 1)
                if is_last:
                    break
            return best
    except OSError:
        return None


def _extract_mp4_artwork(path: Path) -> tuple[bytes, str] | None:
    """Extract embedded cover art from MP4/M4A moov/udta/meta/ilst/covr/data atoms."""
    try:
        data = path.read_bytes()
    except OSError:
        return None
    if len(data) > _MAX_SCAN_BYTES:
        return None

    def find_child(buf: bytes, start: int, end: int, target: bytes) -> tuple[int, int] | None:
        pos = start
        while pos + 8 <= end:
            bsize = struct.unpack(">I", buf[pos:pos + 4])[0]
            btype = buf[pos + 4:pos + 8]
            hdr_len = 8
            if bsize == 1:
                if pos + 16 > end:
                    break
                bsize = struct.unpack(">Q", buf[pos + 8:pos + 16])[0]
                hdr_len = 16
            elif bsize == 0:
                bsize = end - pos
            if bsize < hdr_len or pos + bsize > end:
                break
            if btype == target:
                return pos + hdr_len, pos + bsize
            pos += bsize
        return None

    moov = find_child(data, 0, len(data), b"moov")
    if not moov:
        return None
    udta = find_child(data, moov[0], moov[1], b"udta")
    if not udta:
        return None
    meta = find_child(data, udta[0], udta[1], b"meta")
    if not meta or meta[0] + 4 > meta[1]:
        return None
    ilst = find_child(data, meta[0] + 4, meta[1], b"ilst")
    if not ilst:
        return None
    covr = find_child(data, ilst[0], ilst[1], b"covr")
    if not covr:
        return None
    atom = find_child(data, covr[0], covr[1], b"data")
    if not atom or atom[0] + 8 > atom[1]:
        return None
    img_bytes = data[atom[0] + 8:atom[1]]
    if len(img_bytes) < 16 or len(img_bytes) > _MAX_ARTWORK_BYTES:
        return None
    mime = _detect_image_mime(img_bytes)
    return (img_bytes, mime) if mime else None


def extract_embedded_artwork(audio_path: Path) -> tuple[bytes, str] | None:
    """Extract embedded cover art bytes and MIME type from MP3, FLAC, or M4A/MP4."""
    if not audio_path.is_file():
        return None
    ext = audio_path.suffix.lower()
    if ext == ".flac":
        return _extract_flac_artwork(audio_path)
    if ext in {".m4a", ".mp4", ".aac"}:
        return _extract_mp4_artwork(audio_path)
    return _extract_id3_artwork(audio_path)


def find_cached_artwork(song_id: int) -> tuple[Path, str] | None:
    """Return existing cached artwork file and MIME type if present."""
    cache_dir = artwork_cache_dir()
    for ext, mime in _EXT_TO_MIME.items():
        candidate = cache_dir / f"{song_id}{ext}"
        if candidate.is_file():
            return candidate, mime
    return None


def cache_song_artwork(song_id: int, audio_path: Path) -> tuple[Path, str] | None:
    """Extract and cache embedded artwork on disk, writing a .none marker if absent."""
    delete_cached_artwork(song_id)
    cache_dir = artwork_cache_dir()
    extracted = extract_embedded_artwork(audio_path)
    if not extracted:
        (cache_dir / f"{song_id}.none").write_text("", encoding="utf-8")
        return None
    img_bytes, mime = extracted
    ext = _MIME_TO_EXT.get(mime, ".jpg")
    out_path = cache_dir / f"{song_id}{ext}"
    out_path.write_bytes(img_bytes)
    return out_path, mime


def get_or_extract_artwork(song_id: int, audio_path: Path) -> tuple[Path, str] | None:
    """Return cached artwork, extracting lazily on first access for existing songs."""
    cached = find_cached_artwork(song_id)
    if cached:
        return cached
    cache_dir = artwork_cache_dir()
    if (cache_dir / f"{song_id}.none").is_file():
        return None
    return cache_song_artwork(song_id, audio_path)


def delete_cached_artwork(song_id: int) -> None:
    """Remove any cached artwork or negative marker for a song ID."""
    cache_dir = artwork_cache_dir()
    for match in cache_dir.glob(f"{song_id}.*"):
        match.unlink(missing_ok=True)


def clear_all_cached_artwork() -> None:
    """Remove all cached artwork files when the library is cleared."""
    cache_dir = artwork_cache_dir()
    for match in cache_dir.iterdir():
        if match.is_file():
            match.unlink(missing_ok=True)
