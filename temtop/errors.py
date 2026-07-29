"""Exceptions raised deliberately by this package."""

from __future__ import annotations


class TemtopError(Exception):
    """Base class for every error this package raises deliberately."""


class DeviceNotFoundError(TemtopError):
    """No BLE device matched the requested address or name."""


class FrameError(TemtopError):
    """A notification could not be decoded."""


class ReadError(TemtopError):
    """Every attempt to obtain data failed."""
