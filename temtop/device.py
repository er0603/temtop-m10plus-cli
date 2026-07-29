"""Bluetooth LE transport: discovery, sessions, and the device operations.

Everything that touches bleak lives here. The decoders it feeds are in
:mod:`temtop.frames`.
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from typing import TypeVar

from bleak import BleakClient, BleakScanner
from bleak.backends.device import BLEDevice
from bleak.backends.scanner import AdvertisementData
from bleak.exc import BleakError

from .errors import DeviceNotFoundError, FrameError, ReadError, TemtopError
from .frames import (
    CMD_GET_CURRENT,
    CMD_GET_HISTORY_CHUNK,
    CMD_GET_HISTORY_META,
    CMD_GET_PARAMS,
    GUID_SLICE,
    NOTIFY_UUID,
    NUDGE_BYTES,
    REQUEST_BODY,
    SERVICE_UUID,
    WRITE_UUID,
    DeviceParams,
    History,
    HistoryRecord,
    Reading,
    build_request,
    carries_sensor_block,
    frame_command,
    guid_from_name,
    guid_to_str,
    is_valid_frame,
    parse_history_meta,
    parse_history_record,
    parse_params,
    parse_reading,
    split_history_chunk,
)

log = logging.getLogger("temtop")

T = TypeVar("T")

#: Substrings that identify a Temtop in an advertised name. Matched as
#: substrings, so "m10" already covers "M10+_<guid>".
NAME_HINTS = ("m10", "c1+", "s1+", "temtop")

#: Transport-level failures worth retrying. EOFError turns up when the BlueZ
#: D-Bus socket drops mid-read; OSError covers adapter-level problems.
BLE_ERRORS = (BleakError, asyncio.TimeoutError, OSError, EOFError)

#: Consecutive empty 0x88 replies tolerated before giving up on the rest.
MAX_EMPTY_CHUNKS = 3

#: Pause between retry attempts, letting the adapter settle.
RETRY_PAUSE_SECONDS = 2.0


# --------------------------------------------------------------------------- #
# Options
# --------------------------------------------------------------------------- #


@dataclass(frozen=True, slots=True)
class ReadOptions:
    """Tunables for one read. Defaults suit a device within a few metres."""

    frame_timeout: float = 20.0
    connect_timeout: float = 30.0
    scan_timeout: float = 8.0
    settle: float = 2.0
    retries: int = 2
    probe_all: bool = False
    lenient: bool = False

    def __post_init__(self) -> None:
        if self.retries < 1:
            raise ValueError("retries must be at least 1")
        for field_name in ("frame_timeout", "connect_timeout", "scan_timeout"):
            if getattr(self, field_name) <= 0:
                raise ValueError(f"{field_name} must be positive")
        if self.settle < 0:
            raise ValueError("settle must not be negative")


#: Default option values. Note: with ``slots=True`` you cannot read defaults
#: off the class (``ReadOptions.retries`` is a member_descriptor), so callers
#: that need the defaults read them from this instance instead.
DEFAULTS = ReadOptions()


# --------------------------------------------------------------------------- #
# Discovery
# --------------------------------------------------------------------------- #


def looks_like_temtop(
    device: BLEDevice, adv: AdvertisementData | None = None
) -> bool:
    """Match on the advertised name, falling back to the vendor service UUID.

    The UUID check needs AdvertisementData: bleak 3.x removed
    ``BLEDevice.metadata``, so advertised service UUIDs are only reachable via
    ``discover(return_adv=True)``.
    """
    name = (device.name or "").lower()
    if any(hint in name for hint in NAME_HINTS):
        return True
    if adv is None:
        return False
    return SERVICE_UUID.lower() in {str(u).lower() for u in adv.service_uuids}


async def scan(timeout: float) -> list[tuple[BLEDevice, AdvertisementData]]:
    """Scan for BLE devices, returning (device, advertisement) pairs."""
    log.info("Scanning for nearby BLE devices (%.0fs)...", timeout)
    found = await BleakScanner.discover(timeout=timeout, return_adv=True)
    return list(found.values())


async def resolve_device(address: str, timeout: float) -> BLEDevice:
    """Look up one device by address.

    Raises:
        DeviceNotFoundError: if it is not advertising.
    """
    device = await BleakScanner.find_device_by_address(address, timeout=timeout)
    if device is None:
        raise DeviceNotFoundError(
            f"no BLE device with address {address} is advertising. Check that "
            "the M10+ screen is on and the Temtop phone app is closed - the "
            "app holds the BLE connection and locks out every other client"
        )
    return device


async def find_candidates(
    mac: str | None,
    name: str | None,
    scan_timeout: float,
    probe_all: bool,
) -> list[BLEDevice]:
    """Return the devices worth connecting to, best candidate first.

    Raises:
        DeviceNotFoundError: if nothing plausible turned up.
    """
    if mac:
        return [await resolve_device(mac, scan_timeout)]

    found = await scan(scan_timeout)
    if not found:
        raise DeviceNotFoundError(
            "the scan found no BLE devices at all. Check that Bluetooth is on "
            "('bluetoothctl power on') and not blocked by rfkill"
        )

    if name:
        wanted = name.lower()
        matches = [dev for dev, _ in found if wanted in (dev.name or "").lower()]
    else:
        matches = [dev for dev, adv in found if looks_like_temtop(dev, adv)]

    if matches:
        return matches

    log.info("No Temtop matched. Devices seen:")
    for dev, _ in sorted(found, key=lambda pair: pair[0].address):
        log.info("  %s | %s", dev.address, dev.name or "Unknown")

    if not probe_all:
        raise DeviceNotFoundError(
            "no device matched by name or service UUID. Pass --mac <MAC> using "
            "an address from the list above, or --probe-all to try every "
            f"device in turn (slow: {len(found)} devices found)"
        )

    log.info("--probe-all given, trying all %d devices in turn...", len(found))
    return [dev for dev, _ in found]


# --------------------------------------------------------------------------- #
# Session
# --------------------------------------------------------------------------- #


@dataclass(slots=True)
class Session:
    """A connected device plus the queue its notifications land in."""

    client: BleakClient
    frames: asyncio.Queue[bytes]
    device: BLEDevice
    guid: bytes | None

    @property
    def name(self) -> str:
        return self.device.name or "Unknown"


@contextlib.asynccontextmanager
async def connect(
    device: BLEDevice, options: ReadOptions
) -> AsyncIterator[Session]:
    """Connect, subscribe to notifications, and tear both down afterwards."""
    frames: asyncio.Queue[bytes] = asyncio.Queue()

    def on_notify(_char: object, data: bytearray) -> None:
        frames.put_nowait(bytes(data))

    log.info("Connecting to %s (%s)...", device.name or "Unknown", device.address)

    # `async with BleakClient(...)` connects on entry. Calling connect() again
    # raises BleakError("Client is already connected").
    async with BleakClient(device, timeout=options.connect_timeout) as client:
        if options.settle > 0:
            log.debug("connected, letting the link settle for %.1fs", options.settle)
            await asyncio.sleep(options.settle)

        await client.start_notify(NOTIFY_UUID, on_notify)
        try:
            yield Session(client, frames, device, guid_from_name(device.name))
        finally:
            try:
                await client.stop_notify(NOTIFY_UUID)
            except BLE_ERRORS as exc:
                log.debug("stop_notify failed during teardown: %s", exc)


async def _write(session: Session, data: bytes, what: str) -> None:
    """Write to the control characteristic.

    ``response=None`` lets bleak pick write-with or write-without-response
    from the characteristic's own properties.
    """
    await session.client.write_gatt_char(WRITE_UUID, data, response=None)
    log.debug("sent %s: %s", what, data.hex(" ").upper())


async def _write_best_effort(session: Session, data: bytes, what: str) -> None:
    """Write, tolerating rejection.

    Only for nudges: the device pushes 0xE1 frames unprompted, so a refused
    nudge must not abort a read. Real requests use :func:`_write`, because
    waiting for a reply to a write that never landed just burns the timeout.
    """
    try:
        await _write(session, data, what)
    except BLE_ERRORS as exc:
        log.debug("%s failed, listening anyway: %s", what, exc)


async def _next_frame(session: Session, deadline: float) -> bytes:
    """Pop the next notification, or raise ReadError at the deadline."""
    loop = asyncio.get_running_loop()
    remaining = deadline - loop.time()
    if remaining <= 0:
        raise ReadError("timed out waiting for a reply")
    try:
        frame = await asyncio.wait_for(session.frames.get(), timeout=remaining)
    except asyncio.TimeoutError as exc:
        raise ReadError(
            "the device connected but stopped sending notifications"
        ) from exc
    log.debug("notification (%d B): %s", len(frame), frame.hex(" ").upper())
    return frame


async def ensure_guid(session: Session, options: ReadOptions) -> bytes:
    """Return the device GUID, learning it from a pushed frame if needed.

    Nudges before waiting, though a later test showed the nudge does not start
    the stream: the M10+ pushed 0xE1 with nothing written, and produced no extra
    frame in the minute after a nudge. It is kept because this path otherwise
    waits in silence on a device whose advertised name carries no GUID, and an
    observed push interval of 30 s with skipped pushes can outlast the timeout.

    Raises:
        ReadError: if no valid frame arrives to learn it from.
    """
    if session.guid is not None:
        return session.guid
    log.debug("no GUID in the advertised name; nudging, then waiting for a push")
    await _write_best_effort(session, NUDGE_BYTES, "nudge")
    deadline = asyncio.get_running_loop().time() + options.frame_timeout
    while True:
        frame = await _next_frame(session, deadline)
        if is_valid_frame(frame) and len(frame) >= GUID_SLICE.stop:
            session.guid = frame[GUID_SLICE]
            log.debug("learned GUID %s", guid_to_str(session.guid))
            return session.guid


async def request(
    session: Session, cmd: int, options: ReadOptions, body: bytes = REQUEST_BODY
) -> bytes:
    """Send ``cmd`` and return the first reply carrying that command.

    Unsolicited 0xE1 pushes arrive mixed in with replies, so anything that is
    not the command we asked for gets skipped.

    With ``lenient``, a frame whose header or checksum does not match is still
    accepted, provided it is long enough to name a command and that command is
    the one we asked for.

    Raises:
        ReadError: if no matching reply arrives before the timeout.
    """
    guid = await ensure_guid(session, options)
    await _write(session, build_request(cmd, guid, body), f"0x{cmd:02X}")

    deadline = asyncio.get_running_loop().time() + options.frame_timeout
    while True:
        frame = await _next_frame(session, deadline)
        # Read the command first: a frame too short to have one cannot be
        # matched, even leniently, and must not reach the "%02X" below.
        got = frame_command(frame)
        if got is None:
            log.debug("frame too short to name a command, ignoring")
            continue
        if not is_valid_frame(frame):
            if not options.lenient:
                log.debug("bad header/checksum, ignoring (--lenient would accept)")
                continue
            log.debug("bad header/checksum, accepted because --lenient")
        if got != cmd:
            log.debug("skipping 0x%02X while waiting for 0x%02X", got, cmd)
            continue
        return frame


# --------------------------------------------------------------------------- #
# Device operations
# --------------------------------------------------------------------------- #


async def read_from_device(device: BLEDevice, options: ReadOptions) -> Reading:
    """Connect, wait for a current-reading frame, and decode it."""
    async with connect(device, options) as session:
        await _write_best_effort(session, NUDGE_BYTES, "nudge")
        reading = await _await_reading(session, options)
        return dataclasses.replace(
            reading, device_name=session.name, device_address=device.address
        )


async def _await_reading(session: Session, options: ReadOptions) -> Reading:
    """Consume notifications until one decodes into a Reading."""
    deadline = asyncio.get_running_loop().time() + options.frame_timeout
    asked_for_snapshot = False

    while True:
        frame = await _next_frame(session, deadline)

        # Each notification is one whole frame. Never concatenate them: that
        # shifts every offset the decoder depends on.
        if not is_valid_frame(frame):
            if not options.lenient:
                log.debug("bad header/checksum, ignoring (--lenient would accept)")
                continue
            log.debug("bad header/checksum, accepted because --lenient")
        elif not carries_sensor_block(frame):
            log.debug("non-sensor frame cmd=0x%02X", frame[3])
            if not asked_for_snapshot and len(frame) >= GUID_SLICE.stop:
                asked_for_snapshot = True
                session.guid = frame[GUID_SLICE]
                await _write_best_effort(
                    session,
                    build_request(CMD_GET_CURRENT, session.guid),
                    "snapshot request",
                )
            continue

        try:
            return parse_reading(frame)
        except FrameError as exc:
            log.debug("%s; waiting for the next frame", exc)


async def read_params_from_device(
    device: BLEDevice, options: ReadOptions
) -> DeviceParams:
    """Connect and read the 0x84 device-settings block."""
    async with connect(device, options) as session:
        params = parse_params(await request(session, CMD_GET_PARAMS, options))
        return dataclasses.replace(
            params, device_name=session.name, device_address=device.address
        )


async def read_history_from_device(
    device: BLEDevice, options: ReadOptions
) -> History:
    """Connect and download the device's logged history.

    Asks 0x87 for the record count and size, then repeats 0x88 until that many
    records have arrived. The device walks its own cursor, so every chunk
    request is identical.
    """
    async with connect(device, options) as session:
        guid = await ensure_guid(session, options)
        meta = parse_history_meta(
            await request(session, CMD_GET_HISTORY_META, options)
        )
        log.info(
            "History: %d records of %d bytes%s",
            meta.record_count,
            meta.record_length,
            "" if meta.ready else " (device reports no data)",
        )

        records: list[HistoryRecord] = []
        empty_chunks = 0
        if meta.ready:
            while (
                len(records) < meta.record_count
                and empty_chunks < MAX_EMPTY_CHUNKS
            ):
                frame = await request(session, CMD_GET_HISTORY_CHUNK, options)
                raw_records = split_history_chunk(frame, meta.record_length)
                if not raw_records:
                    empty_chunks += 1
                    log.debug("empty chunk (%d/%d)", empty_chunks, MAX_EMPTY_CHUNKS)
                    continue
                empty_chunks = 0
                records.extend(parse_history_record(r) for r in raw_records)
                log.info("  %d/%d records", len(records), meta.record_count)

        complete = len(records) >= meta.record_count
        if not complete:
            log.warning(
                "stopped after %d of %d records: the device stopped sending",
                len(records),
                meta.record_count,
            )
        return History(
            records=records[: meta.record_count],
            record_count_reported=meta.record_count,
            record_length=meta.record_length,
            complete=complete,
            device_guid=guid_to_str(guid),
            device_name=session.name,
            device_address=device.address,
        )


# --------------------------------------------------------------------------- #
# Retry wrapper
# --------------------------------------------------------------------------- #

Operation = Callable[[BLEDevice, ReadOptions], Awaitable[T]]


def _describe_failure(device: BLEDevice, exc: BaseException) -> str:
    """Render one failed attempt, filling in blank timeout messages."""
    # Exception objects are always truthy, so test the message, not the object.
    message = str(exc) or (
        "timed out with no detail - weak signal, or the phone app holds the link"
    )
    return f"{device.address}: {type(exc).__name__}: {message}"


async def with_device(
    operation: Operation[T],
    mac: str | None = None,
    name: str | None = None,
    options: ReadOptions | None = None,
) -> T:
    """Find a Temtop, run ``operation`` against it, and retry on BLE failures.

    Raises:
        DeviceNotFoundError: if no candidate device was found.
        ReadError: if every candidate and retry failed.
    """
    options = options or ReadOptions()
    candidates = await find_candidates(
        mac, name, options.scan_timeout, options.probe_all
    )
    failures: list[str] = []

    for device in candidates:
        for attempt in range(1, options.retries + 1):
            if attempt > 1:
                # A failed connect leaves BlueZ's device path stale, so reusing
                # the old BLEDevice fails with "device 'dev_XX' not found".
                # Re-resolve from a fresh scan first.
                await asyncio.sleep(RETRY_PAUSE_SECONDS)
                try:
                    device = await resolve_device(
                        device.address, options.scan_timeout
                    )
                except DeviceNotFoundError as exc:
                    failures.append(f"{device.address}: {exc}")
                    break

            try:
                return await operation(device, options)
            except (*BLE_ERRORS, TemtopError) as exc:
                detail = _describe_failure(device, exc)
                log.debug(
                    "attempt %d/%d failed: %s", attempt, options.retries, detail
                )
                if attempt == options.retries:
                    failures.append(detail)

    raise ReadError("could not talk to a Temtop.\n  " + "\n  ".join(failures))


async def read_temtop(
    mac: str | None = None,
    name: str | None = None,
    options: ReadOptions | None = None,
) -> Reading:
    """Find a Temtop M10+ and return one current reading."""
    return await with_device(read_from_device, mac, name, options)


async def read_history(
    mac: str | None = None,
    name: str | None = None,
    options: ReadOptions | None = None,
) -> History:
    """Find a Temtop M10+ and download its logged history."""
    return await with_device(read_history_from_device, mac, name, options)


async def read_params(
    mac: str | None = None,
    name: str | None = None,
    options: ReadOptions | None = None,
) -> DeviceParams:
    """Find a Temtop M10+ and read its settings block."""
    return await with_device(read_params_from_device, mac, name, options)
