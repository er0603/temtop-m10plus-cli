"""CLI wiring tests: argument parsing and the flag-to-operation mapping."""

from __future__ import annotations

from temtop import cli, device


def test_parser_defaults_are_numbers_not_descriptors() -> None:
    """Regression: ``slots=True`` makes ``ReadOptions.retries`` on the *class*
    a member_descriptor, so defaults must be read from an instance."""
    args = cli.build_parser().parse_args([])
    for value in (
        args.timeout,
        args.connect_timeout,
        args.scan_timeout,
        args.settle,
    ):
        assert isinstance(value, float), value
    assert isinstance(args.retries, int)


def test_options_from_default_args_round_trip() -> None:
    parser = cli.build_parser()
    options = cli.options_from_args(parser.parse_args([]), parser)
    assert options == device.ReadOptions()


def test_options_from_explicit_args() -> None:
    parser = cli.build_parser()
    args = parser.parse_args(
        ["--timeout", "5", "--retries", "3", "--settle", "0", "--lenient"]
    )
    options = cli.options_from_args(args, parser)
    assert (options.frame_timeout, options.retries, options.settle) == (5.0, 3, 0.0)
    assert options.lenient


def test_bad_cli_value_exits_with_status_2() -> None:
    parser = cli.build_parser()
    try:
        cli.options_from_args(parser.parse_args(["--retries", "0"]), parser)
    except SystemExit as exc:
        assert exc.code == 2
        return
    raise AssertionError("--retries 0 should have exited with status 2")


def test_flags_select_the_right_operation() -> None:
    parser = cli.build_parser()
    cases = (
        ([], device.read_from_device, "reading"),
        (["--history"], device.read_history_from_device, "history"),
        (["--params"], device.read_params_from_device, "parameters"),
    )
    for argv, expected_op, expected_label in cases:
        operation, label = cli.pick_operation(parser.parse_args(argv))
        assert operation is expected_op, argv
        assert label == expected_label, argv


def test_read_modes_are_mutually_exclusive() -> None:
    parser = cli.build_parser()
    for argv in (
        ["--history", "--params"],
        ["--scan", "--history"],
        ["--scan", "--params"],
    ):
        try:
            parser.parse_args(argv)
        except SystemExit as exc:
            assert exc.code == 2, argv
            continue
        raise AssertionError(f"{argv} should have been rejected")
