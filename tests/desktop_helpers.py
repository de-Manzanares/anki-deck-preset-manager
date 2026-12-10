"""Shared helpers for Anki Desktop scenarios."""

import time

import aqt


def wait_until(condition, description):
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        aqt.mw.app.processEvents()
        if value := condition():
            return value
        time.sleep(0.02)
    raise AssertionError(f"Timed out waiting for {description}")
