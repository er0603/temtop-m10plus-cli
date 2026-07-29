"""Read Temtop M10+ air-quality data over Bluetooth LE.

Runs on any ordinary computer with a Bluetooth adapter. No vendor app and no
cloud account needed.

The three things the device will tell you::

    import asyncio
    from temtop import read_temtop, read_history, read_params

    reading = asyncio.run(read_temtop(mac="AA:BB:CC:DD:EE:FF"))
    print(reading.co2_ppm, reading.temperature_c)

Layout:

* :mod:`temtop.frames` decodes frames. Pure functions, no I/O, no bleak.
* :mod:`temtop.device` handles discovery, connections and retries.
* :mod:`temtop.cli` is the command line front end.

Protocol details and their provenance are in docs/protocol.md.
"""

from __future__ import annotations

from .errors import DeviceNotFoundError, FrameError, ReadError, TemtopError
from .frames import (
    BATTERY_BARS_MAX,
    CMD_GET_CURRENT,
    CMD_GET_HISTORY_CHUNK,
    CMD_GET_HISTORY_META,
    CMD_GET_PARAMS,
    CMD_REALTIME_PUSH,
    NOTIFY_UUID,
    SERVICE_UUID,
    WRITE_UUID,
    DeviceParams,
    History,
    HistoryMeta,
    HistoryRecord,
    Reading,
    build_request,
    guid_from_name,
    guid_to_bytes,
    guid_to_str,
    is_valid_frame,
    parse_history_meta,
    parse_history_record,
    parse_params,
    parse_reading,
    split_history_chunk,
)

__all__ = [
    # errors
    "TemtopError",
    "DeviceNotFoundError",
    "FrameError",
    "ReadError",
    # protocol identifiers
    "SERVICE_UUID",
    "NOTIFY_UUID",
    "WRITE_UUID",
    "BATTERY_BARS_MAX",
    "CMD_GET_CURRENT",
    "CMD_GET_PARAMS",
    "CMD_GET_HISTORY_META",
    "CMD_GET_HISTORY_CHUNK",
    "CMD_REALTIME_PUSH",
    # decoded data
    "Reading",
    "DeviceParams",
    "HistoryMeta",
    "HistoryRecord",
    "History",
    # decoders
    "parse_reading",
    "parse_params",
    "parse_history_meta",
    "parse_history_record",
    "split_history_chunk",
    "build_request",
    "is_valid_frame",
    "guid_to_bytes",
    "guid_to_str",
    "guid_from_name",
    # transport (imported lazily so `import temtop` works without bleak)
    "ReadOptions",
    "read_temtop",
    "read_history",
    "read_params",
    "with_device",
    "scan",
    "looks_like_temtop",
]

#: Names served from :mod:`temtop.device`, which needs bleak installed.
_TRANSPORT_EXPORTS = frozenset(
    {
        "ReadOptions",
        "read_temtop",
        "read_history",
        "read_params",
        "with_device",
        "scan",
        "looks_like_temtop",
    }
)


def __getattr__(name: str) -> object:
    """Import the transport lazily.

    Keeps ``import temtop`` and the pure decoders usable when bleak is missing,
    which is what lets the decoder tests run anywhere.
    """
    if name in _TRANSPORT_EXPORTS:
        from . import device

        return getattr(device, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
