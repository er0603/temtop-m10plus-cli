#!/usr/bin/env python3
"""Record Temtop BLE frames to a file, and read captures back without a device.

A debugging tool, not part of the package and not imported by it. It exists for
the two things ``python -m temtop --debug`` cannot do: keep a timestamped log of
every frame across hours and reconnects, and answer questions about those frames
afterwards on a machine with no Bluetooth adapter.

Capture files are JSON Lines, one object per frame::

    {"at": "2026-07-29T18:06:58", "cmd": "0xE1", "hex": "d5c82be1..."}

Read-only against the device apart from the requests the vendor app also sends:
it subscribes to notifications and may ask 0x84 or 0x80. It never writes to the
vendor's second characteristic, because an unknown write there could change a
setting.

Modes::

    # record until --seconds runs out, reconnecting as needed
    python tools/capture.py --mac <ADDR> --seconds 3600 --out run.jsonl

    # read a capture back, no adapter needed
    python tools/capture.py --replay run.jsonl --watch 42

    # which offsets differ between two captures
    python tools/capture.py --diff before.jsonl after.jsonl

    # GATT table and the vendor's second characteristic, read-only
    python tools/capture.py --mac <ADDR> --probe

    # write nothing for SEC, then nudge: does the device push unprompted?
    python tools/capture.py --mac <ADDR> --silent-listen 120
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import itertools
import json
import logging
import os
import sys
import time
from collections import Counter
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from typing import TextIO

# Runnable as a plain script (``python tools/capture.py``), which puts tools/ on
# sys.path rather than the repo root, so put the repo root there too. That is why
# the imports below sit after a statement instead of at the top of the file.
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from bleak.backends.device import BLEDevice

from temtop import frames
from temtop.device import (
    BLE_ERRORS,
    ReadOptions,
    Session,
    connect,
    ensure_guid,
    find_candidates,
    request,
)
from temtop.errors import FrameError, TemtopError

log = logging.getLogger("temtop")

#: One row of a capture file. Plain strings throughout, so a capture stays
#: readable with `jq` and its diffs stay legible.
Row = dict[str, str]
#: The keys every row carries.
ROW_KEYS = ("at", "cmd", "hex")
#: Commands whose frames carry a sensor block, as they appear in a capture file.
SENSOR_CMDS = (f"0x{frames.CMD_GET_CURRENT:02X}", f"0x{frames.CMD_REALTIME_PUSH:02X}")
#: The command of a params reply, likewise.
PARAMS_CMD = f"0x{frames.CMD_GET_PARAMS:02X}"
#: The vendor's second characteristic. --probe reads and subscribes; nothing here
#: ever writes to it.
SECOND_CHAR = "00010203-0405-0607-0809-0a0b0c0d2b12"

#: Wait after a dropped link. Long on purpose: a long recording is after slow
#: change, and reconnecting in a hurry only adds traffic.
RECONNECT_PAUSE = 30.0
#: How long --probe listens on the second characteristic.
PROBE_LISTEN_SECONDS = 15.0
#: How long --silent-listen listens after the nudge. Two frames are due inside
#: this at the 30 s interval the tested unit pushes at.
NUDGE_CONFIRM_SECONDS = 60.0
#: How long to block on the notification queue before re-checking the clocks.
QUEUE_POLL_SECONDS = 5.0

#: What each offset of a current-reading frame holds, as (first, last, field)
#: with both ends inclusive. A table rather than one constant per field: its job
#: is to name the offsets `temtop.frames` deliberately skips, so anything missing
#: from it is undocumented, which is what --diff surfaces. The checksum is absent
#: because it has no fixed offset; see :func:`field_label`.
FIELD_SPANS = (
    (0, 1, "header"),
    (2, 2, "length"),
    (3, 3, "command"),
    (4, 13, "GUID"),
    (15, 21, "timestamp"),
    (22, 23, "PM2.5"),
    (24, 25, "temperature"),
    (26, 27, "humidity"),
    (28, 29, "AQI"),
    (30, 31, "CO2"),
    (32, 33, "TVOC"),
    (34, 34, "battery"),
    (35, 35, "display unit"),
    (36, 37, "log interval"),
    (38, 38, "AQI standard?"),
    (39, 39, "alarm mode"),
    (40, 41, "alarm lights"),
    (42, 42, "display page"),
    (43, 43, "time mode"),
    (44, 45, "firmware"),
)
#: Fields holding a reading or a clock, so they differ between any two captures
#: and say nothing on their own. --diff hides them unless --all.
VOLATILE_FIELDS = frozenset(
    {"timestamp", "PM2.5", "temperature", "humidity", "AQI", "CO2", "TVOC", "checksum"}
)


# --------------------------------------------------------------------------- #
# Capture files
# --------------------------------------------------------------------------- #


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def _hex_values(values: Iterable[int]) -> str:
    return ",".join(f"{value:02X}" for value in values) or "-"


def row_of(frame: bytes) -> Row:
    """One capture-file row for ``frame``, stamped with the wall clock."""
    cmd = frames.frame_command(frame)
    return {
        "at": _now(),
        "cmd": "unknown" if cmd is None else f"0x{cmd:02X}",
        "hex": frame.hex(),
    }


def load(path: str) -> list[Row]:
    """Read a capture file.

    Raises:
        OSError: if the file cannot be read.
        ValueError: if a line is not JSON, or not a capture row.
    """
    rows: list[Row] = []
    with open(path) as handle:
        for number, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            row = json.loads(line)
            if not all(key in row for key in ROW_KEYS):
                raise ValueError(f"{path}:{number}: not a capture row: {line!r}")
            rows.append(row)
    return rows


@contextlib.contextmanager
def open_capture(path: str | None) -> Iterator[TextIO | None]:
    """Open ``path`` for appending, or yield None when there is nothing to write.

    Line-buffered, so a recording lasting hours can be read while it is still
    going and a dropped link loses nothing.
    """
    if path is None:
        yield None
        return
    with open(path, "a", buffering=1) as handle:
        yield handle


def frames_of(
    rows: list[Row], commands: tuple[str, ...] | None = None
) -> Iterator[tuple[Row, bytes]]:
    """Yield each row with its frame decoded from hex, optionally by command."""
    for row in rows:
        if commands is None or row["cmd"] in commands:
            yield row, bytes.fromhex(row["hex"])


def field_label(offset: int, frame_len: int) -> str:
    """What sits at ``offset``, or "" where nothing is documented.

    The checksum is the last byte of a frame, so its offset follows the frame's
    length: 46 in a 47-byte reading, 26 in a 27-byte params reply.
    """
    if offset == frame_len - 1:
        return "checksum"
    for first, last, label in FIELD_SPANS:
        if first <= offset <= last:
            return label
    return ""


# --------------------------------------------------------------------------- #
# Offline analysis
# --------------------------------------------------------------------------- #


@dataclass(frozen=True, slots=True)
class OffsetDiff:
    """One offset's values across two captures."""

    offset: int
    label: str
    left: tuple[int, ...]
    right: tuple[int, ...]

    @property
    def volatile(self) -> bool:
        """True where a difference is expected and carries no information."""
        return self.label in VOLATILE_FIELDS

    @property
    def verdict(self) -> str:
        if not self.left or not self.right:
            return "no data"
        if self.left == self.right:
            return "same"
        if set(self.left).isdisjoint(self.right):
            return "DIFFERS"
        return "overlaps"

    def summary(self) -> str:
        """One table row: offset, field, both value sets, verdict."""
        return (
            f"{self.offset:>4}  {self.label or '?':<14} "
            f"{_hex_values(self.left):<20} {_hex_values(self.right):<20} "
            f"{self.verdict}"
        )


def values_by_offset(rows: list[Row]) -> dict[int, set[int]]:
    """Every value each offset took across the sensor frames of one capture.

    Sensor frames only: a params reply is 20 bytes shorter, so mixing the two
    would compare unrelated fields at the same offset.
    """
    seen: dict[int, set[int]] = {}
    for _row, frame in frames_of(rows, SENSOR_CMDS):
        for offset, value in enumerate(frame):
            seen.setdefault(offset, set()).add(value)
    return seen


def diff_captures(left: list[Row], right: list[Row]) -> list[OffsetDiff]:
    """Compare two captures offset by offset."""
    a, b = values_by_offset(left), values_by_offset(right)
    # As far as the shorter capture reaches, but still report every offset of the
    # longer one when the other holds no sensor frame at all.
    length = min(len(a), len(b)) or max(len(a), len(b))
    return [
        OffsetDiff(
            offset=offset,
            label=field_label(offset, length),
            left=tuple(sorted(a.get(offset, ()))),
            right=tuple(sorted(b.get(offset, ()))),
        )
        for offset in range(length)
    ]


def series(rows: list[Row], offset: int) -> list[tuple[str, int]]:
    """One offset's value at every sensor frame long enough to reach it."""
    return [
        (row["at"], frame[offset])
        for row, frame in frames_of(rows, SENSOR_CMDS)
        if offset < len(frame)
    ]


def movement(values: list[int]) -> str:
    """How a series moved, which is what separates a counter from a reading."""
    steps = [b - a for a, b in itertools.pairwise(values) if a != b]
    if not steps:
        return "never moved"
    if all(step < 0 for step in steps):
        return f"{len(steps)} change(s), only decreased"
    if all(step > 0 for step in steps):
        return f"{len(steps)} change(s), only increased"
    return f"{len(steps)} change(s), moved both ways"


def describe(cmd: str, frame: bytes) -> str:
    """One line for a captured frame, decoded where a decoder applies.

    Anything else, or anything that fails to decode, falls back to hex, so a
    replay never silently drops a frame it could not read.
    """
    try:
        if cmd in SENSOR_CMDS:
            return frames.parse_reading(frame).summary()
        if cmd == PARAMS_CMD:
            return frames.parse_params(frame).summary()
    except FrameError as exc:
        return f"undecodable ({exc}): {frame.hex(' ').upper()}"
    return frame.hex(" ").upper()


def watched(frame: bytes, offsets: list[int] | None) -> str:
    """The value at each --watch offset, or ``??`` where the frame is too short."""
    return "".join(
        f"b{offset}={frame[offset]:>3} " if offset < len(frame) else f"b{offset}=?? "
        for offset in offsets or ()
    )


# --------------------------------------------------------------------------- #
# Offline commands
# --------------------------------------------------------------------------- #


def replay(path: str, watch: list[int] | None) -> int:
    """Print a capture back, with the value at each ``--watch`` offset.

    Raises:
        OSError, ValueError: if the capture file cannot be read.
    """
    rows = load(path)
    if not rows:
        print(f"{path} holds no frames")
        return 1

    for row, frame in frames_of(rows):
        print(
            f"{row['at']}  {row['cmd']}  {watched(frame, watch)}"
            f"{describe(row['cmd'], frame)}"
        )

    counts = Counter(row["cmd"] for row in rows)
    tally = ", ".join(f"{cmd} x{count}" for cmd, count in sorted(counts.items()))
    print(f"\n{len(rows)} frames: {tally}")

    # Label against a frame this capture actually holds, since the checksum sits
    # at the end and a params reply is shorter than a reading.
    frame_len = max(
        (len(frame) for _row, frame in frames_of(rows, SENSOR_CMDS)), default=0
    )
    for offset in watch or ():
        values = [value for _at, value in series(rows, offset)]
        if not values:
            print(f"byte {offset}: not present in any sensor frame")
            continue
        label = field_label(offset, frame_len) or "undocumented"
        print(
            f"byte {offset} ({label}): values {sorted(set(values))}, {movement(values)}"
        )
    return 0


def diff(left: str, right: str, show_volatile: bool) -> int:
    """Report which offsets differ between two captures.

    Raises:
        OSError, ValueError: if either capture file cannot be read.
    """
    results = diff_captures(load(left), load(right))
    if not results:
        print("neither capture holds a sensor frame")
        return 1

    print(
        f"{'off':>4}  {'field':<14} {os.path.basename(left):<20} "
        f"{os.path.basename(right):<20} verdict"
    )
    hidden = 0
    for result in results:
        if result.volatile and not show_volatile:
            hidden += 1
            continue
        print(result.summary())

    moved = [r for r in results if not r.volatile and r.verdict == "DIFFERS"]
    note = f"; {hidden} volatile offset(s) hidden, --all shows them" if hidden else ""
    print(f"\n{len(moved)} offset(s) differ outside the volatile fields{note}")
    for result in moved:
        print(f"  byte {result.offset}: {result.label or 'undocumented'}")
    return 0


# --------------------------------------------------------------------------- #
# Device commands
# --------------------------------------------------------------------------- #


def _log_frame(handle: TextIO | None, frame: bytes, watch: list[int] | None) -> None:
    """Append one frame to the capture file, if any, and print a line for it."""
    row = row_of(frame)
    if handle is not None:
        handle.write(json.dumps(row) + "\n")
        handle.flush()
    if not frames.is_valid_frame(frame):
        print(f"  {row['at']}  (bad frame) {frame.hex(' ').upper()}", flush=True)
        return
    print(
        f"  {row['at']}  {row['cmd']}  {watched(frame, watch)}"
        f"{describe(row['cmd'], frame)}",
        flush=True,
    )


async def _nudge(session: Session) -> None:
    """Write the ESPHome nudge bytes, tolerating rejection.

    Not what starts the stream: under --silent-listen the tested M10+ pushed
    0xE1 with nothing written, and answered the nudge with no extra frame. Sent
    at the top of a recording anyway, because the ESPHome config sends it and no
    observed frame is worse for it.
    """
    try:
        await session.client.write_gatt_char(
            frames.WRITE_UUID, frames.NUDGE_BYTES, response=None
        )
    except BLE_ERRORS as exc:
        log.debug("nudge failed, listening anyway: %s", exc)


async def _next_frame(session: Session, timeout: float) -> bytes | None:
    """The next pushed frame, or None if none arrived within ``timeout``."""
    try:
        return await asyncio.wait_for(session.frames.get(), timeout=timeout)
    except asyncio.TimeoutError:
        return None


async def _find_device(args: argparse.Namespace, options: ReadOptions) -> BLEDevice:
    """The first device matching --mac or --name.

    Raises:
        DeviceNotFoundError: if none is found.
    """
    found = await find_candidates(args.mac, args.name, options.scan_timeout, False)
    return found[0]


async def _record_session(
    args: argparse.Namespace, options: ReadOptions, handle: TextIO | None, end: float
) -> None:
    """One connected stretch: log frames until ``end`` or a dropped link.

    Raises:
        BleakError, OSError, TemtopError: whatever the link or a request raises,
            for :func:`record` to absorb and reconnect from.
    """
    loop = asyncio.get_running_loop()
    async with connect(await _find_device(args, options), options) as session:
        await ensure_guid(session, options)
        await _nudge(session)

        next_params = loop.time() if args.params_every else float("inf")
        last_sensor = loop.time()

        while loop.time() < end:
            if loop.time() >= next_params:
                next_params = loop.time() + args.params_every
                reply = await request(session, frames.CMD_GET_PARAMS, options)
                _log_frame(handle, reply, args.watch)
                continue

            if args.poll_idle and loop.time() - last_sensor > args.poll_idle:
                # Nothing pushed for a while: ask once rather than sit idle.
                frame = await request(session, frames.CMD_GET_CURRENT, options)
            else:
                frame = await _next_frame(session, QUEUE_POLL_SECONDS)
                if frame is None:
                    continue  # just re-check the clocks; not a dropped link

            _log_frame(handle, frame, args.watch)
            if frames.carries_sensor_block(frame):
                last_sensor = loop.time()


async def record(args: argparse.Namespace, handle: TextIO | None) -> int:
    """Record for --seconds, reconnecting for as long as that lasts.

    A single BLE link does not reliably survive tens of minutes, and the point of
    a long recording is what changes slowly, so a dropped link must not end it.
    """
    options = ReadOptions(scan_timeout=args.scan_timeout, retries=1)
    loop = asyncio.get_running_loop()
    end = loop.time() + args.seconds
    drops = 0

    while loop.time() < end:
        try:
            await _record_session(args, options, handle, end)
        except (*BLE_ERRORS, TemtopError) as exc:
            remaining = end - loop.time()
            if remaining <= 0:
                break
            drops += 1
            log.warning(
                "link dropped (%s: %s); reconnecting, %.0fs left",
                type(exc).__name__,
                exc,
                remaining,
            )
            await asyncio.sleep(min(RECONNECT_PAUSE, remaining))

    written = f", wrote {args.out}" if args.out else ""
    print(f"recording finished, {drops} reconnect(s){written}")
    return 0


async def probe(args: argparse.Namespace) -> int:
    """Dump the GATT table, then read and subscribe to the second characteristic.

    Read-only. That characteristic accepts writes, but what they do is unknown,
    so this only reads and listens.
    """
    options = ReadOptions(scan_timeout=args.scan_timeout, retries=1)
    pushed: list[bytes] = []

    def on_push(_char: object, data: bytearray) -> None:
        pushed.append(bytes(data))

    async with connect(await _find_device(args, options), options) as session:
        client = session.client
        target = None
        print("GATT table:")
        for service in client.services:
            print(f"  service {service.uuid}")
            for char in service.characteristics:
                print(f"    char {char.uuid}  {','.join(char.properties)}")
                if str(char.uuid).lower() == SECOND_CHAR:
                    target = char

        if target is None:
            print(f"\n{SECOND_CHAR} is not present on this device")
            return 0

        print(f"\n{SECOND_CHAR}:")
        if "read" in target.properties:
            try:
                value = await client.read_gatt_char(target)
                print(f"  read -> {value.hex(' ').upper()}")
            except (*BLE_ERRORS, ValueError) as exc:
                print(f"  read failed: {exc}")
        if "notify" in target.properties:
            try:
                await client.start_notify(target, on_push)
                await asyncio.sleep(PROBE_LISTEN_SECONDS)
                await client.stop_notify(target)
            except (*BLE_ERRORS, ValueError) as exc:
                print(f"  notify failed: {exc}")
            print(f"  pushed {len(pushed)} frames in {PROBE_LISTEN_SECONDS:.0f}s")
            for raw in pushed:
                print(f"    {raw.hex(' ').upper()}")
    return 0


async def silent_listen(args: argparse.Namespace, handle: TextIO | None) -> int:
    """Listen with no writes at all, then nudge, on one connection.

    Tests whether the device pushes unprompted. Nothing goes out during the
    silent half except the subscription itself: no nudge, no 0x84, and not the
    GUID request either, since any write would invalidate the result. Both halves
    share one connection, so the contrast does not rest on two links behaving
    alike.
    """
    options = ReadOptions(scan_timeout=args.scan_timeout, retries=1)
    async with connect(await _find_device(args, options), options) as session:
        print(f"listening {args.silent_listen:.0f}s, writing nothing", flush=True)
        silent = await _listen(session, args.silent_listen, handle, args.watch)
        print(f"  -> {silent} frame(s) with no write", flush=True)

        print(f"nudging, then listening {NUDGE_CONFIRM_SECONDS:.0f}s", flush=True)
        await _nudge(session)
        after = await _listen(session, NUDGE_CONFIRM_SECONDS, handle, args.watch)
        print(f"  -> {after} frame(s) after the nudge", flush=True)

    if silent:
        print("the device pushed unprompted: the nudge is optional")
    elif after:
        print("the nudge is required on this unit: silence until it was sent")
    else:
        print("nothing arrived either way: inconclusive, check the link")
    return 0


async def _listen(
    session: Session, seconds: float, handle: TextIO | None, watch: list[int] | None
) -> int:
    """Log every frame arriving over ``seconds``, writing nothing, and count them.

    Raises:
        BleakError, OSError: if the link drops while waiting.
    """
    loop = asyncio.get_running_loop()
    end = loop.time() + seconds
    count = 0
    while True:
        left = end - loop.time()
        if left <= 0:
            return count
        frame = await _next_frame(session, min(QUEUE_POLL_SECONDS, left))
        if frame is None:
            continue
        count += 1
        _log_frame(handle, frame, watch)


# --------------------------------------------------------------------------- #
# Entry point
# --------------------------------------------------------------------------- #


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python tools/capture.py",
        description="Record Temtop BLE frames, and read captures back offline.",
    )
    parser.add_argument("--mac", help="BLE MAC address of the device")
    parser.add_argument("--name", help="substring of the advertised name")
    parser.add_argument(
        "--seconds",
        type=float,
        default=600.0,
        metavar="SEC",
        help="how long to record, reconnecting as needed (default: %(default)s)",
    )
    parser.add_argument(
        "--scan-timeout",
        type=float,
        default=8.0,
        metavar="SEC",
        help="scan duration (default: %(default)s)",
    )
    parser.add_argument(
        "--params-every",
        type=float,
        default=0.0,
        metavar="SEC",
        help="also ask 0x84 this often, to record the settings block; "
        "0 disables (default: %(default)s)",
    )
    parser.add_argument(
        "--poll-idle",
        type=float,
        default=120.0,
        metavar="SEC",
        help="ask 0x80 once if nothing was pushed for this long; 0 disables "
        "(default: %(default)s)",
    )
    parser.add_argument("--out", metavar="FILE", help="write frames as JSONL")
    parser.add_argument(
        "--watch",
        type=int,
        action="append",
        metavar="N",
        help="print the value at this offset beside every frame; repeatable",
    )
    parser.add_argument(
        "--replay", metavar="FILE", help="read a capture file back, no device needed"
    )
    parser.add_argument(
        "--diff",
        nargs=2,
        metavar=("A", "B"),
        help="report which offsets differ between two captures",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="with --diff, include the timestamp, sensor and checksum offsets",
    )
    parser.add_argument(
        "--probe",
        action="store_true",
        help=f"dump the GATT table and read {SECOND_CHAR[-4:]}, the vendor's "
        f"second characteristic",
    )
    parser.add_argument(
        "--silent-listen",
        type=float,
        metavar="SEC",
        help="write nothing for SEC, then nudge and listen "
        f"{NUDGE_CONFIRM_SECONDS:.0f}s more",
    )
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    logging.basicConfig(
        level=logging.INFO, format="[%(levelname)s] %(message)s", stream=sys.stderr
    )

    if args.diff:
        return diff(args.diff[0], args.diff[1], args.all)
    if args.replay:
        return replay(args.replay, args.watch)
    if not (args.mac or args.name):
        parser.error("need --mac or --name, or an offline mode: --replay, --diff")
    if args.probe and args.silent_listen:
        # --probe subscribes to the second characteristic, the one thing that
        # could disturb the stream --silent-listen is measuring.
        parser.error("--probe cannot be used with --silent-listen")
    if args.probe:
        return asyncio.run(probe(args))

    with open_capture(args.out) as handle:
        if args.silent_listen:
            return asyncio.run(silent_listen(args, handle))
        return asyncio.run(record(args, handle))


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        raise SystemExit(130) from None
    except (TemtopError, OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        raise SystemExit(1) from None
