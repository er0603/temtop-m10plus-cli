"""Command-line interface.

Readings go to stdout, progress and errors to stderr, so the JSON output can be
piped straight into another tool.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from typing import Any

from .device import (
    BLE_ERRORS,
    DEFAULTS,
    Operation,
    ReadOptions,
    looks_like_temtop,
    read_from_device,
    read_history_from_device,
    read_params_from_device,
    scan,
    with_device,
)
from .errors import TemtopError

log = logging.getLogger("temtop")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m temtop",
        description="Read Temtop M10+ air quality data over Bluetooth LE.",
        epilog="Close the Temtop phone app first: BLE allows only one client.",
    )

    selection = parser.add_argument_group("device selection")
    selection.add_argument("--mac", help="BLE MAC address of the device")
    selection.add_argument("--name", help="substring of the advertised name")
    selection.add_argument(
        "--probe-all",
        action="store_true",
        help="if nothing matches by name, try every device found (slow)",
    )

    what = parser.add_argument_group("what to read").add_mutually_exclusive_group()
    what.add_argument(
        "--scan", action="store_true", help="list nearby devices and exit"
    )
    what.add_argument(
        "--history",
        action="store_true",
        help="download the device's logged history instead of a live reading",
    )
    what.add_argument(
        "--params",
        action="store_true",
        help="read the device settings block instead of a live reading",
    )

    timing = parser.add_argument_group("timing")
    timing.add_argument(
        "--timeout",
        type=float,
        default=DEFAULTS.frame_timeout,
        metavar="SEC",
        help="wait for a reply (default: %(default)s)",
    )
    timing.add_argument(
        "--connect-timeout",
        type=float,
        default=DEFAULTS.connect_timeout,
        metavar="SEC",
        help="wait for the connection itself (default: %(default)s)",
    )
    timing.add_argument(
        "--scan-timeout",
        type=float,
        default=DEFAULTS.scan_timeout,
        metavar="SEC",
        help="scan duration (default: %(default)s)",
    )
    timing.add_argument(
        "--settle",
        type=float,
        default=DEFAULTS.settle,
        metavar="SEC",
        help="pause after connecting before writing (default: %(default)s)",
    )
    timing.add_argument(
        "--retries",
        type=int,
        default=DEFAULTS.retries,
        metavar="N",
        help="connection attempts per device (default: %(default)s)",
    )

    output = parser.add_argument_group("output")
    output.add_argument(
        "--text",
        action="store_true",
        help="print a human-readable summary instead of JSON",
    )
    output.add_argument(
        "--lenient",
        action="store_true",
        help="decode frames even if the header or checksum does not match",
    )
    output.add_argument(
        "--debug", action="store_true", help="log every raw notification"
    )
    return parser


def options_from_args(
    args: argparse.Namespace, parser: argparse.ArgumentParser
) -> ReadOptions:
    """Build ReadOptions, reporting bad values as argparse errors."""
    try:
        return ReadOptions(
            frame_timeout=args.timeout,
            connect_timeout=args.connect_timeout,
            scan_timeout=args.scan_timeout,
            settle=args.settle,
            retries=args.retries,
            probe_all=args.probe_all,
            lenient=args.lenient,
        )
    except ValueError as exc:
        parser.error(str(exc))  # exits with status 2


async def run_scan(scan_timeout: float) -> int:
    """Handle --scan: list what is nearby and flag likely Temtops."""
    found = await scan(scan_timeout)
    if not found:
        log.error("No BLE devices found at all. Is Bluetooth switched on?")
        return 1

    print("Discovered devices:")
    for device, adv in sorted(found, key=lambda pair: pair[0].address):
        marker = " <-- looks like a Temtop" if looks_like_temtop(device, adv) else ""
        print(f"- {device.address} | {device.name or 'Unknown'}{marker}")
    print("\nNo match? The M10+ may advertise without a name; try --mac <MAC>.")
    return 0


def pick_operation(args: argparse.Namespace) -> tuple[Operation[Any], str]:
    """Map the --history/--params flags onto an operation and a label.

    The three operations return different result types, all of which carry
    ``to_dict()`` and ``summary()``, which is all :func:`main` needs.
    """
    if args.history:
        return read_history_from_device, "history"
    if args.params:
        return read_params_from_device, "parameters"
    return read_from_device, "reading"


async def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.debug else logging.INFO,
        format="[%(levelname)s] %(message)s" if args.debug else "%(message)s",
        stream=sys.stderr,
    )

    if args.scan:
        return await run_scan(args.scan_timeout)

    options = options_from_args(args, parser)
    operation, label = pick_operation(args)

    try:
        result = await with_device(operation, args.mac, args.name, options)
    except TemtopError as exc:
        log.error("Error reading %s: %s", label, exc)
        return 1
    except BLE_ERRORS as exc:
        log.error("Bluetooth error: %s: %s", type(exc).__name__, exc)
        return 1

    print(
        result.summary()
        if args.text
        else json.dumps(result.to_dict(), indent=2, ensure_ascii=False)
    )
    return 0


def run() -> int:
    """Synchronous entry point for ``python -m temtop``."""
    try:
        return asyncio.run(main())
    except KeyboardInterrupt:
        return 130
