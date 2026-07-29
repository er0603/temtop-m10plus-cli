"""Standalone test runner, so pytest is optional.

    python -m tests

Collects every ``test_*`` function from the test modules, runs them, and exits
non-zero if any failed.
"""

from __future__ import annotations

import importlib
import pathlib
import sys
import traceback


def module_names() -> list[str]:
    """Every test module in this package, in a stable order.

    Discovered rather than listed: a hand-maintained list silently skips any
    module missing from it, which is the one failure mode a test runner must
    not have. This also matches what pytest collects, so the two runners cannot
    disagree about what the suite is.
    """
    return sorted(path.stem for path in pathlib.Path(__file__).parent.glob("test_*.py"))


def main() -> int:
    failures: list[str] = []
    total = 0

    for module_name in module_names():
        module = importlib.import_module(f"{__package__}.{module_name}")
        tests = sorted(
            (name, obj)
            for name, obj in vars(module).items()
            if name.startswith("test_") and callable(obj)
        )
        print(f"\n{module_name} ({len(tests)} tests)")
        for name, test in tests:
            total += 1
            try:
                test()
            except Exception:  # noqa: BLE001 - this is the runner boundary
                failures.append(f"{module_name}.{name}")
                print(f"  FAIL {name}")
                traceback.print_exc()
            else:
                print(f"  ok   {name}")

    print(f"\n{total - len(failures)}/{total} passed")
    for failure in failures:
        print(f"  failed: {failure}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
