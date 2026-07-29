"""Debugging tools that ship with the repo but are not part of the package.

Nothing in `temtop` imports this. The package must stay usable without it.
Making `tools/` importable is what lets `tests/test_capture.py` exercise the
offline half of `capture.py`, which is pure and needs no adapter.
"""
