"""Captured frames used across the tests.

Two sources:

* ``UPSTREAM_*`` are the published test vectors from
  github.com/georgerapeanu/Temtop-data-extractor, the upstream protocol
  reference this decoder follows.
* ``LIVE_*`` are real frames captured from a physical Temtop M10+ on 2026-07-29.
  Expected values were cross-checked against the device's own screen and against
  each other. The captured device GUID has been replaced with the synthetic
  ``12345678901234567890`` and the checksums recomputed: no decoder reads the GUID
  bytes, so every sensor value is byte-for-byte as captured.
"""

from __future__ import annotations


def _hex(text: str) -> bytes:
    """Parse spaced hex, so fixtures can be grouped by field."""
    return bytes.fromhex(text.replace(" ", ""))


#: Upstream vector: the get-history-meta request for a known GUID.
UPSTREAM_GUID = "90158797465673526885"
UPSTREAM_REQUEST = _hex("5A A5 0C 87 5A 0F 57 61 2E 38 49 34 44 55 01 31")

#: Upstream vector: a well-formed 0x87 response holding two 18-byte records.
UPSTREAM_HISTORY_META = _hex(
    "D5 C8 12 87 5A 0F 57 61 2E 38 49 34 44 55 01 00 02 00 12 0B 16 6C"
)

#: Live current reading at 11:56 - 65 %RH, 24.5 C.
LIVE_READING_A = _hex(
    "D5 C8 2B E1 0C 22 38 4E 5A 0C 22 38 4E 5A 00 07 EA 07 1D 0B 38 08"
    "00 33 00 F5 00 41 00 1D 02 62 00 1D 04 01 00 00 00 01 00 00 04 02 00 1A B5"
)
#: Live current reading at 13:29 - 59 %RH, 25.6 C, higher CO2.
LIVE_READING_B = _hex(
    "D5 C8 2B E1 0C 22 38 4E 5A 0C 22 38 4E 5A 00 07 EA 07 1D 0D 1D 07"
    "00 1C 01 00 00 3B 00 10 03 4F 00 33 04 01 00 00 00 01 00 00 03 02 00 1A 80"
)

#: Live 0x87 reply: one 18-byte record available.
LIVE_HISTORY_META = _hex(
    "D5 C8 12 87 0C 22 38 4E 5A 0C 22 38 4E 5A 01 00 01 00 12 0B 16 EA"
)
#: Live 0x88 reply carrying that single record.
LIVE_HISTORY_CHUNK = _hex(
    "D5 C8 01 88 0C 22 38 4E 5A 0C 22 38 4E 5A 00 00 12"
    "07 EA 07 1D 0E 00 00 1D 00 FC 00 3D 00 10 03 11 00 2A 7E"
)

#: Live 0x84 reply: 4 bars, Celsius, logging off, firmware 26.
LIVE_PARAMS = _hex(
    "D5 C8 17 84 0C 22 38 4E 5A 0C 22 38 4E 5A"
    "04 01 00 00 01 01 00 00 02 02 00 1A DC"
)

#: The synthetic GUID standing in for the captured device's own.
LIVE_GUID = "12345678901234567890"


def patched(frame: bytes, offset: int, value: bytes) -> bytes:
    """Return ``frame`` with ``value`` spliced in at ``offset``.

    Note this invalidates the checksum, which is fine for decoder tests: the
    decoders take already-validated frames.
    """
    out = bytearray(frame)
    out[offset : offset + len(value)] = value
    return bytes(out)
