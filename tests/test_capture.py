"""Tests for the offline half of tools/capture.py.

Only the pure parts: capture files, offset labelling, diffing two captures and
following one offset. The BLE half needs a device and is not covered, which is
why that file keeps the two apart.

Each case here stands for a way the tool could mislead someone reading a capture:
an offset labelled as the wrong field, a frame silently dropped, a diff that
buries the one byte that moved among the twenty that always move.
"""

from __future__ import annotations

import contextlib
import io
import json
import tempfile
from pathlib import Path

from tools import capture

from .fixtures import LIVE_PARAMS, LIVE_READING_A, LIVE_READING_B


def _rows(*captured: bytes) -> list[dict[str, str]]:
    return [capture.row_of(frame) for frame in captured]


def _write_capture(directory: str, name: str, *captured: bytes) -> str:
    path = Path(directory) / name
    path.write_text("".join(json.dumps(row) + "\n" for row in _rows(*captured)))
    return str(path)


# --------------------------------------------------------------------------- #
# Capture files
# --------------------------------------------------------------------------- #


def test_row_carries_the_command_and_the_whole_frame() -> None:
    row = capture.row_of(LIVE_READING_A)
    assert row["cmd"] == "0xE1"
    assert bytes.fromhex(row["hex"]) == LIVE_READING_A


def test_row_of_a_frame_too_short_to_have_a_command() -> None:
    """A truncated notification still gets recorded, rather than crashing a run."""
    assert capture.row_of(b"\xd5\xc8")["cmd"] == "unknown"


def test_load_round_trips_what_was_written() -> None:
    with tempfile.TemporaryDirectory() as directory:
        path = _write_capture(directory, "run.jsonl", LIVE_READING_A, LIVE_PARAMS)
        rows = capture.load(path)
    assert [row["cmd"] for row in rows] == ["0xE1", "0x84"]
    assert bytes.fromhex(rows[0]["hex"]) == LIVE_READING_A


def test_load_rejects_a_line_that_is_not_a_capture_row() -> None:
    """Better to stop than to analyse a file that is not a capture."""
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "bad.jsonl"
        path.write_text('{"at": "now"}\n')
        try:
            capture.load(str(path))
        except ValueError:
            return
    raise AssertionError("a row without cmd and hex should have raised ValueError")


def test_open_capture_without_a_path_yields_no_handle() -> None:
    """--out is optional: the recorder prints and writes nothing."""
    with capture.open_capture(None) as handle:
        assert handle is None


def test_open_capture_appends_rather_than_truncating() -> None:
    """A second run against the same file must not throw the first one away."""
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "run.jsonl"
        for line in ("first\n", "second\n"):
            with capture.open_capture(str(path)) as handle:
                handle.write(line)
        assert path.read_text() == "first\nsecond\n"


# --------------------------------------------------------------------------- #
# Offset labelling
# --------------------------------------------------------------------------- #


def test_field_labels_land_on_the_right_side_of_each_boundary() -> None:
    """Off-by-one here would name the wrong field in every --diff row."""
    assert capture.field_label(21, 47) == "timestamp"
    assert capture.field_label(22, 47) == "PM2.5"
    assert capture.field_label(41, 47) == "alarm lights"
    assert capture.field_label(42, 47) == "display page"
    assert capture.field_label(43, 47) == "time mode"


def test_field_label_follows_the_checksum_to_the_last_byte() -> None:
    """The checksum has no fixed offset: 46 in a reading, 26 in a params reply."""
    assert capture.field_label(46, 47) == "checksum"
    assert capture.field_label(26, 27) == "checksum"


def test_field_label_is_empty_where_nothing_is_documented() -> None:
    """Byte 14 has no known meaning, and --diff relies on saying so."""
    assert capture.field_label(14, 47) == ""


# --------------------------------------------------------------------------- #
# Diffing two captures
# --------------------------------------------------------------------------- #


def test_a_capture_diffed_against_itself_shows_nothing() -> None:
    rows = _rows(LIVE_READING_A)
    assert all(d.verdict == "same" for d in capture.diff_captures(rows, rows))


def test_diff_isolates_the_one_offset_that_carries_information() -> None:
    """The two live captures differ in the sensors, the clock, and the page.

    Only the page is worth a reader's attention, so the sensor and clock offsets
    are marked volatile and the display page is not.
    """
    results = capture.diff_captures(_rows(LIVE_READING_A), _rows(LIVE_READING_B))
    by_offset = {d.offset: d for d in results}

    moved = [d for d in results if not d.volatile and d.verdict == "DIFFERS"]
    assert [d.offset for d in moved] == [42]
    assert moved[0].label == "display page"
    assert (moved[0].left, moved[0].right) == ((4,), (3,))

    assert by_offset[30].volatile  # CO2
    assert by_offset[20].volatile  # timestamp
    assert by_offset[46].volatile  # checksum


def test_diff_against_an_empty_capture_says_no_data() -> None:
    """Half a comparison is not a difference; a run that captured nothing says so."""
    results = capture.diff_captures(_rows(LIVE_READING_A), [])
    assert results and all(d.verdict == "no data" for d in results)


def test_diff_ignores_params_replies_rather_than_comparing_across_lengths() -> None:
    """A params reply is 20 bytes shorter, so its byte 22 is a different field."""
    with_params = _rows(LIVE_READING_A, LIVE_PARAMS)
    assert capture.values_by_offset(with_params) == capture.values_by_offset(
        _rows(LIVE_READING_A)
    )


# --------------------------------------------------------------------------- #
# Following one offset
# --------------------------------------------------------------------------- #


def test_series_returns_one_value_per_sensor_frame() -> None:
    rows = _rows(LIVE_READING_A, LIVE_PARAMS, LIVE_READING_B)
    assert [value for _at, value in capture.series(rows, 42)] == [4, 3]


def test_series_skips_a_frame_that_stops_short_of_the_offset() -> None:
    assert capture.series(_rows(LIVE_READING_A[:40]), 42) == []


def test_movement_separates_a_draining_counter_from_a_fluctuating_reading() -> None:
    """This is the whole point of --watch, and how byte 42 was pinned down."""
    assert "only decreased" in capture.movement([4, 3, 2])
    assert "moved both ways" in capture.movement([4, 3, 4])
    assert capture.movement([2, 2, 2]) == "never moved"


def test_movement_counts_changes_not_frames() -> None:
    """Thirty frames holding two values are two changes, not thirty."""
    assert "2 change(s)" in capture.movement([2, 2, 3, 3, 3, 4])


# --------------------------------------------------------------------------- #
# Printing a captured frame
# --------------------------------------------------------------------------- #


def test_each_kind_of_frame_is_decoded_rather_than_shown_as_hex() -> None:
    rows = _rows(LIVE_READING_A, LIVE_PARAMS)
    lines = [
        capture.describe(row["cmd"], frame) for row, frame in capture.frames_of(rows)
    ]
    assert "PM2.5" in lines[0] and "screen TVOC" in lines[0]
    assert "firmware 26" in lines[1]


def test_an_undecodable_frame_falls_back_to_hex_rather_than_vanishing() -> None:
    """Too short for the sensor block. Hiding it would hide the actual problem."""
    row, frame = next(iter(capture.frames_of(_rows(LIVE_READING_A[:30]))))
    described = capture.describe(row["cmd"], frame)
    assert "undecodable" in described and frame.hex(" ").upper() in described


def test_watched_offsets_beyond_a_short_frame_read_as_unknown() -> None:
    """A params reply has no byte 42, and must not be reported as if it did."""
    assert "b42=  4" in capture.watched(LIVE_READING_A, [42])
    assert "b42=?? " == capture.watched(LIVE_PARAMS, [42])


# --------------------------------------------------------------------------- #
# The offline commands, end to end
# --------------------------------------------------------------------------- #


def test_replay_and_diff_work_from_files_alone() -> None:
    """Both run with no adapter present, which is what they exist for."""
    with tempfile.TemporaryDirectory() as directory:
        left = _write_capture(directory, "a.jsonl", LIVE_READING_A)
        right = _write_capture(directory, "b.jsonl", LIVE_READING_B, LIVE_PARAMS)

        printed = io.StringIO()
        with contextlib.redirect_stdout(printed):
            assert capture.replay(left, [42]) == 0
            assert capture.diff(left, right, False) == 0
        output = printed.getvalue()

    assert "screen TVOC" in output and "b42=  4" in output
    assert "display page" in output


def test_replay_of_an_empty_capture_reports_failure() -> None:
    """Exit 1, so a script cannot mistake an empty file for a clean result."""
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "empty.jsonl"
        path.write_text("")
        with contextlib.redirect_stdout(io.StringIO()):
            assert capture.replay(str(path), None) == 1
