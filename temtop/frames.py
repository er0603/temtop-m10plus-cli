"""Temtop BLE wire protocol: framing and decoders.

Pure functions over bytes. This module does no I/O and does not import bleak,
so every decoder here is testable from captured frames alone.

Frame format
------------
    request:   5A A5 <len>    <cmd> <guid[10]> <body...> <checksum>
    response:  D5 C8 <status> <cmd> <guid[10]> <payload...> <checksum>
    len      = len(body) + 11
    checksum = sum(frame[2:-1]) & 0xFF

See docs/protocol.md for the offset tables and where they came from.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass

from .errors import FrameError

# --------------------------------------------------------------------------- #
# Transport identifiers
# --------------------------------------------------------------------------- #

SERVICE_UUID = "00010203-0405-0607-0809-0a0b0c0d1910"
NOTIFY_UUID = "00010203-0405-0607-0809-0a0b0c0d2b10"
WRITE_UUID = "00010203-0405-0607-0809-0a0b0c0d2b11"

# --------------------------------------------------------------------------- #
# Framing
# --------------------------------------------------------------------------- #

REQUEST_MAGIC = b"\x5a\xa5"
RESPONSE_MAGIC = b"\xd5\xc8"

CMD_GET_CURRENT = 0x80
CMD_GET_PARAMS = 0x84
CMD_GET_HISTORY_META = 0x87
CMD_GET_HISTORY_CHUNK = 0x88
CMD_REALTIME_PUSH = 0xE1
#: Commands whose frames carry a current-reading block we can decode.
SENSOR_COMMANDS = frozenset({CMD_GET_CURRENT, CMD_REALTIME_PUSH})

#: Body byte every request in this package sends. The vendor's app uses 0x01.
REQUEST_BODY = b"\x01"
#: The byte pair the ESPHome M10+/C1+ configs write to trigger a reading.
NUDGE_BYTES = bytes([0x01, 0x01])

#: Where the echoed 10-byte device GUID sits inside every frame.
GUID_SLICE = slice(4, 14)
#: Advertised names look like "M10+_<20 decimal digits>".
GUID_DIGITS = 20

# --------------------------------------------------------------------------- #
# Field offsets and scales
# --------------------------------------------------------------------------- #

#: Highest offset the current-reading decoder reads, so a frame needs len > this.
LAST_SENSOR_OFFSET = 35
#: Offset of the optional alarm-mode byte in a current-reading frame.
ALARM_MODE_OFFSET = 39
#: Highest offset the params decoder reads, so a frame needs len > this.
LAST_PARAMS_OFFSET = 25
#: Value of the temperature-unit byte that means Fahrenheit.
UNIT_CODE_FAHRENHEIT = 2
#: Full-scale value of the battery gauge.
BATTERY_BARS_MAX = 4

#: Offset of the display-page byte in a current-reading frame.
DISPLAY_FACTOR_OFFSET = 42
#: The same field in a 0x84 params reply, 20 bytes earlier.
PARAMS_DISPLAY_FACTOR_OFFSET = 22
#: Which reading each display-page code puts on screen. Code 5 is a mode rather
#: than a page: the display rotates through the other four on its own, and the
#: device enters it from the vendor app or a double press of the button.
DISPLAY_FACTOR_NAMES = {1: "PM2.5", 2: "AQI", 3: "CO2", 4: "TVOC", 5: "auto"}
#: Reported for a code outside that map, so a page some other firmware adds
#: still decodes instead of raising.
DISPLAY_FACTOR_UNKNOWN = "unknown"

#: History records start here inside a 0x88 chunk frame, running to the checksum.
HISTORY_PAYLOAD_START = 17
#: Bytes per history record on every model seen so far. The device reports its
#: own value in the 0x87 meta reply, which is what we actually use.
HISTORY_RECORD_LEN = 18
#: Ready flag in a 0x87 meta reply that means "records are available".
HISTORY_READY = 0x01


# --------------------------------------------------------------------------- #
# Framing helpers
# --------------------------------------------------------------------------- #


def checksum(data: bytes) -> int:
    """The protocol's checksum: a plain 8-bit sum."""
    return sum(data) & 0xFF


def guid_to_bytes(guid: str) -> bytes:
    """Encode a 20-digit decimal GUID into its 10 wire bytes.

    The vendor encodes each byte as two *decimal* digits, so "9015..." becomes
    90, 15, ... - not hex.
    """
    if len(guid) != GUID_DIGITS or not guid.isdigit():
        raise ValueError(f"GUID must be exactly 20 decimal digits, got {guid!r}")
    return bytes(int(guid[i : i + 2]) for i in range(0, GUID_DIGITS, 2))


def guid_to_str(raw: bytes) -> str:
    """Decode 10 GUID bytes back into their 20-digit decimal form."""
    return "".join(f"{b:02d}" for b in raw)


def guid_from_name(name: str | None) -> bytes | None:
    """Pull the GUID out of an advertised name like ``M10+_9021…``.

    Returns None when the name is missing or does not carry one.
    """
    if not name or "_" not in name:
        return None
    try:
        return guid_to_bytes(name.rsplit("_", 1)[1])
    except ValueError:
        return None


def build_request(cmd: int, guid: bytes, body: bytes = REQUEST_BODY) -> bytes:
    """Build a 5AA5 request frame for ``cmd``."""
    if len(guid) != 10:
        raise ValueError(f"GUID must be exactly 10 bytes, got {len(guid)}")
    frame = bytearray(REQUEST_MAGIC)
    frame.append((len(body) + 11) & 0xFF)
    frame.append(cmd)
    frame += guid
    frame += body
    frame.append(checksum(frame[2:]))
    return bytes(frame)


def is_valid_frame(frame: bytes) -> bool:
    """True if ``frame`` has the D5C8 header and a matching checksum."""
    return (
        len(frame) >= 5
        and frame[0:2] == RESPONSE_MAGIC
        and checksum(frame[2:-1]) == frame[-1]
    )


def frame_command(frame: bytes) -> int | None:
    """The command byte of ``frame``, or None if it is too short to have one."""
    return frame[3] if len(frame) > 3 else None


def carries_sensor_block(frame: bytes) -> bool:
    """True if ``frame``'s command marks it as carrying current readings."""
    return frame_command(frame) in SENSOR_COMMANDS


def bars_to_percent(bars: int) -> int:
    """Map a 0-4 battery gauge onto 0-100, clamping out-of-range values."""
    return round(min(max(bars, 0), BATTERY_BARS_MAX) * 100 / BATTERY_BARS_MAX)


def _timestamp(
    year: int, month: int, day: int, hour: int, minute: int, second: int = 0
) -> str | None:
    """Format a device timestamp, or None when the values are implausible."""
    if not (2020 <= year <= 2099 and 1 <= month <= 12 and 1 <= day <= 31):
        return None
    if hour > 23 or minute > 59 or second > 59:
        return None
    return f"{year:04d}-{month:02d}-{day:02d}T{hour:02d}:{minute:02d}:{second:02d}"


def _u16(buf: bytes, offset: int) -> int:
    return int.from_bytes(buf[offset : offset + 2], "big")


def _s16(buf: bytes, offset: int) -> int:
    return int.from_bytes(buf[offset : offset + 2], "big", signed=True)


def _celsius_to_fahrenheit(celsius: float) -> float:
    return round(celsius * 9 / 5 + 32, 1)


def _unit_name(unit_code: int) -> str:
    """The display unit a unit-code byte selects."""
    return "F" if unit_code == UNIT_CODE_FAHRENHEIT else "C"


def _display_factor_name(code: int) -> str:
    """The reading a display-page code puts on screen."""
    return DISPLAY_FACTOR_NAMES.get(code, DISPLAY_FACTOR_UNKNOWN)


# --------------------------------------------------------------------------- #
# Current reading (0x80 / 0xE1)
# --------------------------------------------------------------------------- #


@dataclass(frozen=True, slots=True)
class Reading:
    """One decoded sensor snapshot from a Temtop M10+."""

    pm2_5_ug_m3: float
    temperature_c: float
    humidity_percent: int
    aqi: int
    co2_ppm: int
    tvoc_ppb: int
    battery_bars: int
    display_unit: str
    display_unit_code: int
    display_factor: str | None
    display_factor_code: int | None
    alarm_mode: int | None
    device_guid: str
    device_time: str | None
    frame_command: str
    raw_hex: str
    device_name: str = ""
    device_address: str = ""

    @property
    def temperature_f(self) -> float:
        return _celsius_to_fahrenheit(self.temperature_c)

    @property
    def battery_percent(self) -> int:
        """Bars mapped onto 0-100. The device only reports whole bars."""
        return bars_to_percent(self.battery_bars)

    def to_dict(self) -> dict[str, object]:
        """Flat, JSON-ready mapping that also includes the derived fields."""
        data = dataclasses.asdict(self)
        data["temperature_f"] = self.temperature_f
        data["battery_percent"] = self.battery_percent
        return data

    def summary(self) -> str:
        """One-line human-readable form."""
        return (
            f"PM2.5 {self.pm2_5_ug_m3} ug/m3 | AQI {self.aqi} | "
            f"CO2 {self.co2_ppm} ppm | TVOC {self.tvoc_ppb} ppb | "
            f"{self.temperature_c} C | {self.humidity_percent} % | "
            f"battery {self.battery_bars}/{BATTERY_BARS_MAX} | "
            f"screen {self.display_factor or '?'}"
        )


def parse_reading(frame: bytes) -> Reading:
    """Decode a current-reading frame.

    Raises:
        FrameError: if the frame is too short to hold the sensor block.
    """
    if len(frame) <= LAST_SENSOR_OFFSET:
        raise FrameError(
            f"frame too short: {len(frame)} bytes, "
            f"need at least {LAST_SENSOR_OFFSET + 1}"
        )

    unit_code = frame[35]
    command = frame_command(frame)

    return Reading(
        pm2_5_ug_m3=round(_u16(frame, 22) / 10.0, 1),
        # Signed: sub-zero temperatures would otherwise read as ~6553 C.
        temperature_c=round(_s16(frame, 24) / 10.0, 1),
        # Whole percent on the M10+, NOT tenths. Verified against a live M10+:
        # 0x0041 = 65 -> 65 %RH. The C1+/S1+ firmwares do use tenths here
        # (0x01FC = 508 -> 50.8 %), so do not reuse this line for them.
        humidity_percent=_u16(frame, 26),
        # Two bytes: AQI reaches 500, so a single byte would wrap.
        aqi=_u16(frame, 28),
        co2_ppm=_u16(frame, 30),
        tvoc_ppb=_u16(frame, 32),
        battery_bars=frame[34],
        # Only the device's display preference; the wire value at 24-25 is
        # always Celsius.
        display_unit=_unit_name(unit_code),
        display_unit_code=unit_code,
        # Which reading is on screen, not a sensor value: the button steps it
        # 1 -> 2 -> 3 -> 4 -> 1, and 5 rotates through those four. The same
        # field is at offset 22 of a 0x84 reply. None on a frame that stops
        # before this offset, as alarm_mode does below.
        display_factor=(
            _display_factor_name(frame[DISPLAY_FACTOR_OFFSET])
            if len(frame) > DISPLAY_FACTOR_OFFSET
            else None
        ),
        display_factor_code=(
            frame[DISPLAY_FACTOR_OFFSET] if len(frame) > DISPLAY_FACTOR_OFFSET else None
        ),
        # UNVERIFIED. The upstream reference reads a single byte here and calls
        # it alarm_mode; the C1+ ESPHome write-up instead reads u16 at 38-39 and
        # calls it "sound alarm enabled". Both yield 1 on the tested M10+, so
        # the width and meaning are still unresolved. Treat as a raw byte.
        alarm_mode=(
            frame[ALARM_MODE_OFFSET] if len(frame) > ALARM_MODE_OFFSET else None
        ),
        device_guid=guid_to_str(frame[GUID_SLICE]),
        device_time=_timestamp(
            _u16(frame, 15), frame[17], frame[18], frame[19], frame[20], frame[21]
        ),
        frame_command="unknown" if command is None else f"0x{command:02X}",
        raw_hex=frame.hex(" ").upper(),
    )


# --------------------------------------------------------------------------- #
# Device parameters (0x84)
# --------------------------------------------------------------------------- #


@dataclass(frozen=True, slots=True)
class DeviceParams:
    """Settings block from a 0x84 reply."""

    battery_bars: int
    display_unit: str
    display_unit_code: int
    display_factor: str
    display_factor_code: int
    log_interval_seconds: int
    aqi_standard: int
    alarm_mode: int
    alarm_light_yellow: int
    alarm_light_red: int
    time_mode: int
    version_code: int
    raw_hex: str
    device_name: str = ""
    device_address: str = ""

    @property
    def battery_percent(self) -> int:
        return bars_to_percent(self.battery_bars)

    @property
    def logging_enabled(self) -> bool:
        """A zero interval means the device is not recording history."""
        return self.log_interval_seconds > 0

    def to_dict(self) -> dict[str, object]:
        data = dataclasses.asdict(self)
        data["battery_percent"] = self.battery_percent
        data["logging_enabled"] = self.logging_enabled
        return data

    def summary(self) -> str:
        interval = f"{self.log_interval_seconds}s" if self.logging_enabled else "off"
        return (
            f"battery {self.battery_bars}/{BATTERY_BARS_MAX} | "
            f"display {self.display_unit} | screen {self.display_factor} | "
            f"logging {interval} | firmware {self.version_code}"
        )


def parse_params(frame: bytes) -> DeviceParams:
    """Decode a 0x84 device-parameters frame.

    Note: the upstream reference also reads a ``work_mode`` byte at offset 26,
    but on the tested M10+ the frame is only 27 bytes long, which puts the
    checksum at that offset. It is left out rather than reported as garbage.

    Raises:
        FrameError: if the frame is too short.
    """
    if len(frame) <= LAST_PARAMS_OFFSET:
        raise FrameError(
            f"params frame too short: {len(frame)} bytes, "
            f"need at least {LAST_PARAMS_OFFSET + 1}"
        )
    unit_code = frame[15]
    return DeviceParams(
        battery_bars=frame[14],
        display_unit=_unit_name(unit_code),
        display_unit_code=unit_code,
        # Offset 22, which no upstream source names: the display page, the same
        # field as offset 42 of a current-reading frame.
        display_factor=_display_factor_name(frame[PARAMS_DISPLAY_FACTOR_OFFSET]),
        display_factor_code=frame[PARAMS_DISPLAY_FACTOR_OFFSET],
        log_interval_seconds=_u16(frame, 16),
        aqi_standard=frame[18],
        alarm_mode=frame[19],
        alarm_light_yellow=frame[20],
        alarm_light_red=frame[21],
        time_mode=frame[23],
        version_code=_u16(frame, 24),
        raw_hex=frame.hex(" ").upper(),
    )


# --------------------------------------------------------------------------- #
# History (0x87 metadata, 0x88 chunks)
# --------------------------------------------------------------------------- #


@dataclass(frozen=True, slots=True)
class HistoryMeta:
    """Reply to 0x87: how much logged data the device is holding."""

    ready: bool
    record_count: int
    record_length: int
    raw_hex: str


def parse_history_meta(frame: bytes) -> HistoryMeta:
    """Decode a 0x87 history-metadata frame.

    Raises:
        FrameError: if the frame is too short or reports an unknown status.
    """
    if len(frame) < 19:
        raise FrameError(f"history meta frame too short: {len(frame)} bytes")
    status = frame[14]
    if status == 0x00:
        return HistoryMeta(False, 0, 0, frame.hex(" ").upper())
    if status != HISTORY_READY:
        raise FrameError(f"history meta reported status 0x{status:02X}")
    record_length = _u16(frame, 17)
    if record_length == 0:
        raise FrameError("history meta reported a record length of 0")
    return HistoryMeta(
        ready=True,
        record_count=_u16(frame, 15),
        record_length=record_length,
        raw_hex=frame.hex(" ").upper(),
    )


@dataclass(frozen=True, slots=True)
class HistoryRecord:
    """One logged sample from the device's internal history."""

    timestamp: str | None
    pm2_5_ug_m3: float
    temperature_c: float
    humidity_percent: int
    aqi: int
    co2_ppm: int
    tvoc_ppb: int
    raw_hex: str

    @property
    def temperature_f(self) -> float:
        return _celsius_to_fahrenheit(self.temperature_c)

    def to_dict(self) -> dict[str, object]:
        data = dataclasses.asdict(self)
        data["temperature_f"] = self.temperature_f
        return data

    def summary(self) -> str:
        return (
            f"{self.timestamp or '(no timestamp)'}  "
            f"PM2.5 {self.pm2_5_ug_m3:>5} | AQI {self.aqi:>3} | "
            f"CO2 {self.co2_ppm:>5} ppm | TVOC {self.tvoc_ppb:>4} ppb | "
            f"{self.temperature_c:>5} C | {self.humidity_percent:>3} %"
        )


def parse_history_record(record: bytes) -> HistoryRecord:
    """Decode one history record.

    Layout, confirmed against a live M10+ by cross-checking a logged sample
    against the current reading taken minutes earlier:

        0-1  year      6-7   PM2.5 / 10      12-13  AQI
        2    month     8-9   temperature/10  14-15  CO2 ppm
        3    day             (signed)        16-17  TVOC ppb
        4    hour      10-11 humidity %
        5    minute

    The upstream reference documents 6-7, 12-13 and 16-17 as unknown because
    the C1+ it was built against has no PM2.5, AQI or TVOC sensor and leaves
    them zero.

    Raises:
        FrameError: if the record is shorter than the known layout.
    """
    if len(record) < HISTORY_RECORD_LEN:
        raise FrameError(
            f"history record too short: {len(record)} bytes, "
            f"need at least {HISTORY_RECORD_LEN}"
        )
    return HistoryRecord(
        timestamp=_timestamp(
            _u16(record, 0), record[2], record[3], record[4], record[5]
        ),
        pm2_5_ug_m3=round(_u16(record, 6) / 10.0, 1),
        temperature_c=round(_s16(record, 8) / 10.0, 1),
        # Whole percent, matching the M10+ current-reading encoding.
        humidity_percent=_u16(record, 10),
        aqi=_u16(record, 12),
        co2_ppm=_u16(record, 14),
        tvoc_ppb=_u16(record, 16),
        raw_hex=record.hex(" ").upper(),
    )


def split_history_chunk(frame: bytes, record_length: int) -> list[bytes]:
    """Split a 0x88 chunk frame into whole records.

    ``record_length`` comes from the device's own 0x87 reply, where
    :func:`parse_history_meta` already rejects zero. It is re-checked here
    because this function is part of the public API and a zero would otherwise
    surface as ZeroDivisionError rather than FrameError.

    Raises:
        FrameError: if ``record_length`` is not positive, or if the payload is
            not a whole number of records.
    """
    if record_length <= 0:
        raise FrameError(f"record length must be positive, got {record_length}")
    payload = frame[HISTORY_PAYLOAD_START:-1]
    if not payload:
        return []
    if len(payload) % record_length:
        raise FrameError(
            f"history payload of {len(payload)} bytes is not a multiple of "
            f"the {record_length}-byte record length"
        )
    return [
        payload[i : i + record_length]
        for i in range(0, len(payload), record_length)
    ]


@dataclass(frozen=True, slots=True)
class History:
    """Everything a history download produced."""

    records: list[HistoryRecord]
    record_count_reported: int
    record_length: int
    complete: bool
    device_guid: str
    device_name: str = ""
    device_address: str = ""

    def to_dict(self) -> dict[str, object]:
        return {
            "device_name": self.device_name,
            "device_address": self.device_address,
            "device_guid": self.device_guid,
            "record_count_reported": self.record_count_reported,
            "record_count_read": len(self.records),
            "record_length": self.record_length,
            "complete": self.complete,
            "records": [r.to_dict() for r in self.records],
        }

    def summary(self) -> str:
        lines = [
            f"{len(self.records)}/{self.record_count_reported} records, "
            f"{self.record_length} bytes each"
            + ("" if self.complete else "  (incomplete)")
        ]
        lines.extend(r.summary() for r in self.records)
        return "\n".join(lines)
