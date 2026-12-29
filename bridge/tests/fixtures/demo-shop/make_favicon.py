"""Writes the demo shop's favicon, so an exploratory run reports no spurious 404."""
import io
import struct
from pathlib import Path

HERE = Path(__file__).resolve().parent

def png(size: int, rgba: tuple[int, int, int, int]) -> bytes:
    """A flat colour PNG, written without Pillow so the fixture stays dependency free."""
    raw = b"".join(b"\x00" + bytes(rgba) * size for _ in range(size))
    import zlib

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    header = struct.pack(">2I5B", size, size, 8, 6, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(raw, 9))
            + chunk(b"IEND", b""))

def icon(png_bytes: bytes) -> bytes:
    """A one-image .ico wrapping a PNG, which every browser reads."""
    return (struct.pack("<HHH", 0, 1, 1) + struct.pack("<BBBBHHII", 16, 16, 0, 0, 1, 32, len(png_bytes), 22)
            + png_bytes)

(HERE / "favicon.ico").write_bytes(icon(png(16, (28, 30, 36, 255))))
print("wrote", HERE / "favicon.ico", (HERE / "favicon.ico").stat().st_size, "bytes")
