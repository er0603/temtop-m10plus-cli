"""Decoder tests. These need no bleak and no hardware."""

from __future__ import annotations

from temtop import frames as f
from temtop.errors import FrameError

from .fixtures import (
    LIVE_GUID,
    LIVE_HISTORY_CHUNK,
    LIVE_HISTORY_META,
    LIVE_PARAMS,
    LIVE_READING_A,
    LIVE_READING_B,
    UPSTREAM_GUID,
    UPSTREAM_HISTORY_META,
    UPSTREAM_REQUEST,
    patched,
)

# --------------------------------------------------------------------------- #
# Framing
# --------------------------------------------------------------------------- #


def test_build_request_matches_upstream_vector() -> None:
    frame = f.build_request(0x87, f.guid_to_bytes(UPSTREAM_GUID), b"\x01")
    assert frame == UPSTREAM_REQUEST, frame.hex(" ")


def test_guid_roundtrip() -> None:
    assert f.guid_to_str(f.guid_to_bytes(UPSTREAM_GUID)) == UPSTREAM_GUID


def test_guid_rejects_bad_input() -> None:
    for bad in ("123", "9015879746567352688X", "9" * 19, "9" * 21):
        try:
            f.guid_to_bytes(bad)
        except ValueError:
            continue
        raise AssertionError(f"{bad!r} should have been rejected")


def test_build_request_rejects_wrong_guid_length() -> None:
    try:
        f.build_request(0x80, b"\x01\x02")
    except ValueError:
        return
    raise AssertionError("short GUID should have been rejected")


def test_valid_frame_accepted() -> None:
    assert f.is_valid_frame(UPSTREAM_HISTORY_META)
    assert f.is_valid_frame(LIVE_READING_A)
    assert f.is_valid_frame(LIVE_READING_B)
    assert f.is_valid_frame(LIVE_HISTORY_META)
    assert f.is_valid_frame(LIVE_HISTORY_CHUNK)
    assert f.is_valid_frame(LIVE_PARAMS)


def test_bad_checksum_rejected() -> None:
    corrupt = bytearray(UPSTREAM_HISTORY_META)
    corrupt[-1] ^= 0x01
    assert not f.is_valid_frame(bytes(corrupt))


def test_bad_header_rejected() -> None:
    assert not f.is_valid_frame(patched(UPSTREAM_HISTORY_META, 0, b"\x00"))


def test_truncated_frame_rejected() -> None:
    assert not f.is_valid_frame(UPSTREAM_HISTORY_META[:4])
    assert not f.is_valid_frame(b"")


def test_frame_command_and_sensor_classification() -> None:
    assert f.frame_command(LIVE_READING_A) == f.CMD_REALTIME_PUSH
    assert f.carries_sensor_block(LIVE_READING_A)
    # 0x87 is a history reply, not a current reading.
    assert not f.carries_sensor_block(UPSTREAM_HISTORY_META)
    assert f.frame_command(b"\xd5\xc8") is None


def test_requests_for_every_command_are_well_formed() -> None:
    guid = f.guid_to_bytes(UPSTREAM_GUID)
    for cmd in (
        f.CMD_GET_CURRENT,
        f.CMD_GET_PARAMS,
        f.CMD_GET_HISTORY_META,
        f.CMD_GET_HISTORY_CHUNK,
    ):
        req = f.build_request(cmd, guid)
        assert req[0:2] == f.REQUEST_MAGIC
        assert req[3] == cmd
        assert req[-1] == f.checksum(req[2:-1])
        assert req[2] == len(f.REQUEST_BODY) + 11


def test_guid_from_advertised_name() -> None:
    assert f.guid_from_name(f"M10+_{LIVE_GUID}") == f.guid_to_bytes(LIVE_GUID)
    assert f.guid_from_name("C1+_90158797465673526885") is not None


def test_guid_from_name_rejects_unusable_names() -> None:
    for name in (None, "", "M10+", "M10+_123", "M10+_abcdefghijklmnopqrst"):
        assert f.guid_from_name(name) is None, name


def test_bars_to_percent() -> None:
    assert [f.bars_to_percent(b) for b in range(5)] == [0, 25, 50, 75, 100]
    assert f.bars_to_percent(-1) == 0
    assert f.bars_to_percent(255) == 100


# --------------------------------------------------------------------------- #
# Current reading
# --------------------------------------------------------------------------- #


def test_decode_live_reading_a() -> None:
    r = f.parse_reading(LIVE_READING_A)
    assert r.pm2_5_ug_m3 == 5.1
    assert r.temperature_c == 24.5
    assert r.temperature_f == 76.1
    # Whole percent on the M10+; dividing by 10 gives an impossible 6.5 %RH.
    assert r.humidity_percent == 65
    assert r.aqi == 29
    assert r.co2_ppm == 610
    assert r.tvoc_ppb == 29
    assert r.battery_bars == 4
    assert r.battery_percent == 100
    assert r.display_unit == "C"
    assert r.display_unit_code == 1
    assert r.display_factor == "TVOC"
    assert r.display_factor_code == 4
    assert r.device_guid == LIVE_GUID
    assert r.device_time == "2026-07-29T11:56:08"
    assert r.frame_command == "0xE1"


def test_decode_live_reading_b() -> None:
    r = f.parse_reading(LIVE_READING_B)
    assert r.pm2_5_ug_m3 == 2.8
    assert r.temperature_c == 25.6
    assert r.humidity_percent == 59
    assert r.aqi == 16
    assert r.co2_ppm == 847
    assert r.tvoc_ppb == 51
    # The screen had been left on a different page than in capture A.
    assert r.display_factor == "CO2"


def test_readings_differ_between_captures() -> None:
    """Guards against decoding a constant: live values must move."""
    a, b = f.parse_reading(LIVE_READING_A), f.parse_reading(LIVE_READING_B)
    assert a.temperature_c != b.temperature_c
    assert a.humidity_percent != b.humidity_percent
    assert a.co2_ppm != b.co2_ppm


def test_temperature_is_signed() -> None:
    """Unsigned decoding would report ~6553 C for a sub-zero reading."""
    frame = patched(LIVE_READING_A, 24, (-35 & 0xFFFF).to_bytes(2, "big"))
    assert f.parse_reading(frame).temperature_c == -3.5


def test_aqi_uses_two_bytes() -> None:
    """AQI reaches 500; a single-byte read would wrap 312 to 56."""
    frame = patched(LIVE_READING_A, 28, (312).to_bytes(2, "big"))
    assert f.parse_reading(frame).aqi == 312
    assert frame[29] == 56  # what the single-byte bug would have returned


def test_fahrenheit_display_flag() -> None:
    assert f.parse_reading(patched(LIVE_READING_A, 35, b"\x02")).display_unit == "F"
    assert f.parse_reading(patched(LIVE_READING_A, 35, b"\x01")).display_unit == "C"
    # Any other code means Celsius, per the upstream `2 => F, _ => C`.
    assert f.parse_reading(patched(LIVE_READING_A, 35, b"\x00")).display_unit == "C"


def test_battery_bars_map_to_percent() -> None:
    for bars, pct in ((0, 0), (1, 25), (2, 50), (3, 75), (4, 100)):
        r = f.parse_reading(patched(LIVE_READING_A, 34, bytes([bars])))
        assert (r.battery_bars, r.battery_percent) == (bars, pct)


def test_battery_percent_clamps_out_of_range() -> None:
    assert f.parse_reading(patched(LIVE_READING_A, 34, b"\xff")).battery_percent == 100


def test_implausible_clock_becomes_none() -> None:
    assert f.parse_reading(patched(LIVE_READING_A, 15, b"\x00\x00")).device_time is None
    assert f.parse_reading(patched(LIVE_READING_A, 19, b"\x63")).device_time is None


def test_short_reading_raises_frame_error() -> None:
    for length in (0, 4, f.LAST_SENSOR_OFFSET):
        try:
            f.parse_reading(bytes(length))
        except FrameError:
            continue
        raise AssertionError(f"length {length} should have raised FrameError")


def test_minimum_length_reading_decodes() -> None:
    r = f.parse_reading(bytes(f.LAST_SENSOR_OFFSET + 1))
    assert r.alarm_mode is None  # byte 39 absent at this length


def test_reading_to_dict_includes_derived_fields() -> None:
    data = f.parse_reading(LIVE_READING_A).to_dict()
    assert data["temperature_f"] == 76.1
    assert data["battery_percent"] == 100
    assert data["humidity_percent"] == 65


def test_reading_summary_is_one_line() -> None:
    line = f.parse_reading(LIVE_READING_A).summary()
    assert "\n" not in line
    assert "PM2.5" in line and "CO2" in line
    assert "screen TVOC" in line


def test_display_factor_names_every_page() -> None:
    """No single capture held all five pages, so splice each code in turn."""
    for code, name in ((1, "PM2.5"), (2, "AQI"), (3, "CO2"), (4, "TVOC"), (5, "auto")):
        r = f.parse_reading(patched(LIVE_READING_A, 42, bytes([code])))
        assert r.display_factor == name
        assert r.display_factor_code == code


def test_display_factor_unknown_code_still_decodes() -> None:
    """A page code no M10+ produced must not raise; the raw index carries it."""
    r = f.parse_reading(patched(LIVE_READING_A, 42, b"\x09"))
    assert r.display_factor == "unknown"
    assert r.display_factor_code == 9


def test_display_factor_absent_from_a_short_frame() -> None:
    """Both fields go None on a frame that stops before offset 42."""
    r = f.parse_reading(LIVE_READING_A[:40])
    assert r.display_factor is None
    assert r.display_factor_code is None
    assert "screen ?" in r.summary()


# --------------------------------------------------------------------------- #
# History metadata (0x87)
# --------------------------------------------------------------------------- #


def test_history_meta_from_live_frame() -> None:
    meta = f.parse_history_meta(LIVE_HISTORY_META)
    assert meta.ready
    assert meta.record_count == 1
    assert meta.record_length == 18


def test_history_meta_from_upstream_vector() -> None:
    """The upstream vector reports two records of the same 18-byte size."""
    meta = f.parse_history_meta(UPSTREAM_HISTORY_META)
    assert (meta.ready, meta.record_count, meta.record_length) == (True, 2, 18)


def test_history_meta_not_ready_means_no_records() -> None:
    meta = f.parse_history_meta(patched(LIVE_HISTORY_META, 14, b"\x00"))
    assert not meta.ready
    assert meta.record_count == 0


def test_history_meta_rejects_unknown_status() -> None:
    try:
        f.parse_history_meta(patched(LIVE_HISTORY_META, 14, b"\x07"))
    except FrameError:
        return
    raise AssertionError("status 0x07 should have raised FrameError")


def test_history_meta_rejects_zero_record_length() -> None:
    try:
        f.parse_history_meta(patched(LIVE_HISTORY_META, 17, b"\x00\x00"))
    except FrameError:
        return
    raise AssertionError("record_length 0 should have raised FrameError")


def test_history_meta_rejects_short_frame() -> None:
    try:
        f.parse_history_meta(LIVE_HISTORY_META[:15])
    except FrameError:
        return
    raise AssertionError("short meta frame should have raised FrameError")


# --------------------------------------------------------------------------- #
# History records (0x88)
# --------------------------------------------------------------------------- #


def test_history_chunk_splits_into_records() -> None:
    records = f.split_history_chunk(LIVE_HISTORY_CHUNK, 18)
    assert len(records) == 1
    assert len(records[0]) == 18


def test_history_chunk_rejects_partial_record() -> None:
    try:
        f.split_history_chunk(LIVE_HISTORY_CHUNK, 7)
    except FrameError:
        return
    raise AssertionError("a payload that is not a whole number of records should raise")


def test_history_chunk_with_empty_payload() -> None:
    empty = LIVE_HISTORY_CHUNK[: f.HISTORY_PAYLOAD_START] + LIVE_HISTORY_CHUNK[-1:]
    assert f.split_history_chunk(empty, 18) == []


def test_history_chunk_rejects_non_positive_record_length() -> None:
    """A zero would otherwise reach ``% record_length`` as ZeroDivisionError.

    Unreachable from a device, since parse_history_meta rejects zero first, but
    split_history_chunk is public API and must raise FrameError like the rest.
    """
    for bad in (0, -1):
        try:
            f.split_history_chunk(LIVE_HISTORY_CHUNK, bad)
        except FrameError:
            continue
        raise AssertionError(f"record_length={bad} should have raised FrameError")


def test_decode_live_history_record() -> None:
    """Cross-checked against the current reading taken ~30 min earlier:
    25.2 C, 60 %RH, AQI 16, TVOC 41, PM2.5 2.8."""
    record = f.split_history_chunk(LIVE_HISTORY_CHUNK, 18)[0]
    r = f.parse_history_record(record)
    assert r.timestamp == "2026-07-29T14:00:00"
    assert r.pm2_5_ug_m3 == 2.9
    assert r.temperature_c == 25.2
    assert r.temperature_f == 77.4
    assert r.humidity_percent == 61
    assert r.aqi == 16
    assert r.co2_ppm == 785
    assert r.tvoc_ppb == 42


def test_history_record_temperature_is_signed() -> None:
    record = f.split_history_chunk(LIVE_HISTORY_CHUNK, 18)[0]
    patchedrec = patched(record, 8, (-52 & 0xFFFF).to_bytes(2, "big"))
    assert f.parse_history_record(patchedrec).temperature_c == -5.2


def test_history_record_rejects_short_input() -> None:
    try:
        f.parse_history_record(bytes(17))
    except FrameError:
        return
    raise AssertionError("a 17-byte record should have raised FrameError")


def test_history_record_to_dict_and_summary() -> None:
    r = f.parse_history_record(f.split_history_chunk(LIVE_HISTORY_CHUNK, 18)[0])
    assert r.to_dict()["temperature_f"] == 77.4
    assert "\n" not in r.summary()


def test_history_container_reports_progress() -> None:
    record = f.parse_history_record(f.split_history_chunk(LIVE_HISTORY_CHUNK, 18)[0])
    full = f.History([record], 1, 18, True, LIVE_GUID)
    assert full.to_dict()["record_count_read"] == 1
    assert "1/1 records" in full.summary()

    partial = f.History([record], 5, 18, False, LIVE_GUID)
    assert partial.to_dict()["complete"] is False
    assert "incomplete" in partial.summary()


# --------------------------------------------------------------------------- #
# Device parameters (0x84)
# --------------------------------------------------------------------------- #


def test_decode_live_params() -> None:
    d = f.parse_params(LIVE_PARAMS)
    assert d.battery_bars == 4
    assert d.battery_percent == 100
    assert d.display_unit == "C"
    assert d.display_unit_code == 1
    assert d.display_factor == "AQI"
    assert d.display_factor_code == 2
    assert d.log_interval_seconds == 0
    assert not d.logging_enabled
    assert d.version_code == 26
    assert d.alarm_mode == 1
    assert d.time_mode == 2


def test_params_logging_enabled_when_interval_set() -> None:
    d = f.parse_params(patched(LIVE_PARAMS, 16, (1800).to_bytes(2, "big")))
    assert d.log_interval_seconds == 1800
    assert d.logging_enabled


def test_params_fahrenheit_flag() -> None:
    assert f.parse_params(patched(LIVE_PARAMS, 15, b"\x02")).display_unit == "F"


def test_params_rejects_short_frame() -> None:
    try:
        f.parse_params(LIVE_PARAMS[:20])
    except FrameError:
        return
    raise AssertionError("short params frame should have raised FrameError")


def test_params_to_dict_and_summary() -> None:
    d = f.parse_params(LIVE_PARAMS)
    data = d.to_dict()
    assert data["battery_percent"] == 100
    assert data["logging_enabled"] is False
    assert "\n" not in d.summary()
