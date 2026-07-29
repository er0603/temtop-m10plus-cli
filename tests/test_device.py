"""Transport-layer tests that need no hardware: matching, options, request()."""

from __future__ import annotations

import asyncio
from typing import Any

from temtop import device
from temtop.errors import ReadError
from temtop.frames import (
    CMD_GET_PARAMS,
    NUDGE_BYTES,
    SERVICE_UUID,
    guid_to_bytes,
)

from .fixtures import LIVE_GUID, LIVE_PARAMS, LIVE_READING_A


class _Device:
    """Minimal stand-in for BLEDevice, which has __slots__."""

    def __init__(self, name: str | None) -> None:
        self.name = name
        self.address = "AA:BB:CC:DD:EE:FF"


class _Adv:
    def __init__(self, uuids: list[str]) -> None:
        self.service_uuids = uuids


class _Client:
    """Stand-in for BleakClient that records what was written."""

    def __init__(self) -> None:
        self.written: list[bytes] = []

    async def write_gatt_char(
        self, uuid: str, data: bytes, response: bool | None = None
    ) -> None:
        self.written.append(bytes(data))


def _session(frames: list[bytes]) -> device.Session:
    """A Session pre-loaded with the notifications the device would push."""
    queue: asyncio.Queue[bytes] = asyncio.Queue()
    for frame in frames:
        queue.put_nowait(frame)
    client: Any = _Client()
    dev: Any = _Device(f"M10+_{LIVE_GUID}")
    return device.Session(client, queue, dev, guid_to_bytes(LIVE_GUID))


def _request(
    frames: list[bytes], *, lenient: bool = False, timeout: float = 5.0
) -> bytes:
    """Run :func:`device.request` for 0x84 against a canned notification queue."""

    async def run() -> bytes:
        return await device.request(
            _session(frames),
            CMD_GET_PARAMS,
            device.ReadOptions(lenient=lenient, frame_timeout=timeout),
        )

    return asyncio.run(run())


# --------------------------------------------------------------------------- #
# Device matching
# --------------------------------------------------------------------------- #


def test_matches_by_advertised_name() -> None:
    assert device.looks_like_temtop(_Device("M10+_12345678901234567890"))
    assert device.looks_like_temtop(_Device("C1+_123"))
    assert device.looks_like_temtop(_Device("S1+_123"))
    assert not device.looks_like_temtop(_Device("Some Bluetooth Earbuds"))
    assert not device.looks_like_temtop(_Device(None))


def test_matches_nameless_device_by_service_uuid() -> None:
    """bleak 3.x dropped BLEDevice.metadata, so this needs AdvertisementData."""
    nameless = _Device(None)
    assert device.looks_like_temtop(nameless, _Adv([SERVICE_UUID]))
    assert device.looks_like_temtop(nameless, _Adv([SERVICE_UUID.upper()]))
    assert not device.looks_like_temtop(
        nameless, _Adv(["0000180a-0000-1000-8000-00805f9b34fb"])
    )
    assert not device.looks_like_temtop(nameless, _Adv([]))


# --------------------------------------------------------------------------- #
# Options
# --------------------------------------------------------------------------- #


def test_read_options_validation() -> None:
    for kwargs in (
        {"retries": 0},
        {"frame_timeout": 0},
        {"connect_timeout": -1},
        {"scan_timeout": 0},
        {"settle": -1},
    ):
        try:
            device.ReadOptions(**kwargs)
        except ValueError:
            continue
        raise AssertionError(f"ReadOptions({kwargs}) should have been rejected")


def test_read_options_accepts_zero_settle() -> None:
    """Zero is allowed: the pause is precautionary, not required."""
    assert device.ReadOptions(settle=0).settle == 0


def test_defaults_instance_exposes_real_values() -> None:
    """Regression: with slots=True the class attributes are descriptors."""
    assert isinstance(device.DEFAULTS.frame_timeout, float)
    assert isinstance(device.DEFAULTS.retries, int)
    assert device.DEFAULTS.retries >= 1


def test_lazy_transport_exports_resolve() -> None:
    """Regression: the package __getattr__ must return real objects.

    A rename once left it doing getattr(ble, name) after importing the module
    as `device`, which raised NameError on first access.
    """
    import temtop

    for name in (
        "ReadOptions",
        "read_temtop",
        "read_history",
        "read_params",
        "with_device",
        "scan",
        "looks_like_temtop",
    ):
        assert getattr(temtop, name) is not None, name


def test_unknown_package_attribute_raises_attribute_error() -> None:
    import temtop

    try:
        temtop.definitely_not_a_thing
    except AttributeError:
        return
    raise AssertionError("unknown attributes should raise AttributeError")


# --------------------------------------------------------------------------- #
# ensure_guid()
# --------------------------------------------------------------------------- #


def _ensure_guid(session: device.Session) -> bytes:
    async def run() -> bytes:
        return await device.ensure_guid(
            session, device.ReadOptions(frame_timeout=5.0)
        )

    return asyncio.run(run())


def test_ensure_guid_nudges_only_when_it_has_to_wait() -> None:
    """A live M10+ pushed nothing until nudged, so learning the GUID from a
    pushed frame must send the nudge first rather than wait in silence. When the
    advertised name already carried the GUID there is nothing to wait for, and
    the nudge would be traffic for nothing."""
    waiting = _session([LIVE_READING_A])
    waiting.guid = None
    assert _ensure_guid(waiting) == guid_to_bytes(LIVE_GUID)
    assert waiting.client.written == [NUDGE_BYTES]

    known = _session([])
    assert _ensure_guid(known) == guid_to_bytes(LIVE_GUID)
    assert known.client.written == []


# --------------------------------------------------------------------------- #
# request(): reply matching
# --------------------------------------------------------------------------- #

#: LIVE_PARAMS with its checksum broken, so only --lenient should accept it.
_CORRUPT_PARAMS = LIVE_PARAMS[:-1] + bytes([LIVE_PARAMS[-1] ^ 0xFF])
#: A 0xE1 push, the kind of unsolicited frame that arrives mixed in with replies.
_OTHER_COMMAND = bytes([0xD5, 0xC8, 0x03, 0xE1, 0x00, 0xA8])


def test_request_returns_the_reply_for_the_requested_command() -> None:
    assert _request([_OTHER_COMMAND, LIVE_PARAMS]) == LIVE_PARAMS


def test_request_skips_a_bad_checksum_by_default() -> None:
    """The corrupt frame carries 0x84, but only the intact one may be returned."""
    assert _request([_CORRUPT_PARAMS, LIVE_PARAMS]) == LIVE_PARAMS


def test_request_accepts_a_bad_checksum_when_lenient() -> None:
    """Regression: --lenient used to apply to live readings only, so --params
    and --history silently ignored it."""
    assert _request([_CORRUPT_PARAMS], lenient=True) == _CORRUPT_PARAMS


def test_request_ignores_frames_too_short_to_name_a_command() -> None:
    """Even leniently: a 2-byte notification has no command byte to match."""
    try:
        _request([b"\xd5\xc8"], lenient=True, timeout=0.05)
    except ReadError:
        return
    raise AssertionError("a frame with no command byte should never be returned")
