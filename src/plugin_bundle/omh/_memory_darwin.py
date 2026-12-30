"""Optional Darwin bulk directory metadata for large memory read windows.

Use only the 64-bit getattrlistbulk(2) ABI described in sys/attr.h. A fresh
directory descriptor keeps a failed or partial scan independent of the
portable reader. No native buffer or file descriptor survives the iterator.
"""

from __future__ import annotations

from collections.abc import Iterator
import os
import struct

# Five masks: common, volume, directory, file, fork. Ask for per-entry
# errors and the actual returned masks even when invalid fields are padded.
_COMMON = (
    0x80000000 | 0x20000000  # RETURNED_ATTRS, ERROR
    | 0x00000001 | 0x00000002 | 0x00000008  # NAME, DEVID, OBJTYPE
    | 0x00000400 | 0x00000800 | 0x02000000  # MODTIME, CHGTIME, FILEID
)
_DATA_LENGTH = 0x00000200
_ATTRIBUTES = struct.pack("=HH5I", 5, 0, _COMMON, 0, 0, _DATA_LENGTH, 0)
_PACK_INVALID = 0x00000008  # FSOPT_PACK_INVAL_ATTRS
_REGULAR = 1  # VREG
# Length, returned masks, error, name reference, device, type, two
# timespecs, inode and size. Darwin packs attributes on four-byte boundaries.
_ENTRY = struct.Struct("=7IiIIIqqqqQq")
_NAME_REF = 28


def _entries(buffer: bytes, count: int) -> Iterator[tuple[bytes, int, int, int, int, int]]:
    """Yield NUL-terminated names and the same five fields as os.stat."""
    position = 0
    for _ in range(count):
        (length, common, _, _, files, _, error, offset, size, device, kind,
         modified, m_nsec, changed, c_nsec, inode, data_length) = _ENTRY.unpack_from(buffer, position)
        start = position + _NAME_REF + offset
        end = position + length
        if (
            error or common != _COMMON or end > len(buffer) or length % 8
            or start < position + _ENTRY.size or size < 2 or start + size > end
        ):
            raise ValueError("Incomplete directory metadata")
        position = end
        name = buffer[start:start + size]
        if name[-1] or b"\0" in name[:-1] or b"/" in name:
            raise ValueError("Invalid directory entry name")
        if not name.endswith(b".json\0"):
            continue
        if (
            kind != _REGULAR or files != _DATA_LENGTH or not inode or data_length < 0
            or not 0 <= m_nsec < 1_000_000_000 or not 0 <= c_nsec < 1_000_000_000
        ):
            raise ValueError("Unsupported JSON entry")
        yield name, device, inode, modified * 1_000_000_000 + m_nsec, changed * 1_000_000_000 + c_nsec, data_length


def json_entries(directory_fd: int) -> Iterator[tuple[bytes, int, int, int, int, int]]:
    """Read link metadata without following links. The caller owns directory_fd."""
    import ctypes

    read = ctypes.CDLL(None).getattrlistbulk
    read.argtypes = (ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint64)
    read.restype = ctypes.c_int
    buffer = ctypes.create_string_buffer(128 * 1024)
    fd = os.open(".", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory_fd)
    try:
        while True:
            count = read(fd, _ATTRIBUTES, buffer, len(buffer), _PACK_INVALID)
            if count == 0:
                return
            if count < 0:
                raise OSError("Bulk directory read unavailable")
            yield from _entries(buffer.raw, count)
    finally:
        os.close(fd)
