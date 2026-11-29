"""Generated Dreamcast images for the executable flow test.

Only zero-filled tracks with a hand-written IP.BIN header and a DiscJuggler
descriptor are produced: no copyrighted payloads. They exercise the same
structural checks, header reading and copying as a real image; they do not
boot on hardware. The CDI descriptor follows the classic CDIrip layout used by
tests/cdi_fixtures.py.
"""
from __future__ import annotations

import struct
from pathlib import Path

RAW_SECTOR = 2352
MODE1_SECTOR = 2048
_SYNC = b"\x00" + b"\xff" * 10 + b"\x00"


def ip_bin(product: str, title: str, device: str = "GD-ROM1/1") -> bytes:
    """A 256-byte IP.BIN meta header (hardware id, device, product, title)."""
    fields = (
        (0x00, 16, "SEGA SEGAKATANA"),
        (0x10, 16, "SEGA ENTERPRISES"),
        (0x20, 16, device),
        (0x30, 8, "JUE"),
        (0x38, 8, "0799A10"),
        (0x40, 10, product),
        (0x4A, 6, "V1.000"),
        (0x50, 16, "20261129"),
        (0x60, 16, "1ST_READ.BIN"),
        (0x70, 16, "SEGA LC-T-000"),
        (0x80, 128, title),
    )
    header = bytearray(b" " * 0x100)
    for offset, size, text in fields:
        header[offset:offset + size] = text.encode("ascii")[:size].ljust(size)
    return bytes(header)


def _raw_track(sectors: int, first_sector_data: bytes = b"") -> bytes:
    track = bytearray(RAW_SECTOR * sectors)
    for index in range(sectors):
        track[index * RAW_SECTOR:index * RAW_SECTOR + 12] = _SYNC
    if first_sector_data:
        # Mode 1 raw sector: 12 sync + 4 header bytes, then 2048 user bytes.
        track[16:16 + len(first_sector_data)] = first_sector_data
    return bytes(track)


def write_gdi(folder: Path, product: str, title: str, *, data_sectors: int = 64, truncate_bytes: int = 0) -> Path:
    """Three-track GDI (low-density data, audio, high-density data with IP.BIN).

    truncate_bytes removes bytes from the end of track03, which leaves an
    incomplete sector: a demonstrably damaged copy the import must reject.
    """
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=False)
    (folder / "track01.bin").write_bytes(_raw_track(300))
    (folder / "track02.raw").write_bytes(bytes(RAW_SECTOR * 150))
    track03 = _raw_track(data_sectors, ip_bin(product, title))
    if truncate_bytes:
        track03 = track03[:-truncate_bytes]
    (folder / "track03.bin").write_bytes(track03)
    descriptor = folder / "disc.gdi"
    descriptor.write_text(
        "3\r\n"
        "1 0 4 2352 track01.bin 0\r\n"
        "2 450 0 2352 track02.raw 0\r\n"
        "3 45000 4 2352 track03.bin 0\r\n",
        encoding="ascii",
    )
    return descriptor


def _u16(value: int) -> bytes:
    return struct.pack("<H", value)


def _u32(value: int) -> bytes:
    return struct.pack("<I", value)


def write_cdi(path: Path, product: str, title: str, *, sectors: int = 64) -> Path:
    """Single-session, single mode-1 track DiscJuggler 3.5/4.0 image."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = bytearray(sectors * MODE1_SECTOR)
    payload[:0x100] = ip_bin(product, title, device="CD-ROM1/1")
    mark = bytes.fromhex("000001000000ffffffff")
    descriptor = bytearray(_u16(1))  # sessions
    descriptor += _u16(1)  # tracks in the session
    descriptor += _u32(0)
    descriptor += mark * 2 + bytes(4) + b"\x08disc.cdi" + bytes(19)
    descriptor += _u32(0)
    descriptor += _u16(2) + _u32(1) + _u32(sectors - 1)  # indices
    descriptor += _u32(0)  # CD-Text blocks
    descriptor += bytes(2) + _u32(1) + bytes(12) + _u32(0)  # mode 1, start LBA 0
    descriptor += _u32(sectors) + bytes(16) + _u32(0) + bytes(29)  # read mode 0: 2048 bytes
    descriptor += bytes(5) + _u32(0)
    descriptor += bytes(13)
    descriptor += bytes(32)
    position = len(descriptor) + 8
    path.write_bytes(bytes(payload) + bytes(descriptor) + _u32(0x80000006) + _u32(position))
    return path
