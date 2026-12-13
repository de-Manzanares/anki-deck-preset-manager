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


ADDON = "anki_deck_preset_manager"


def text_rows(table, column=0):
    return [table.item(row, column).text() for row in range(table.rowCount())]


def basic_note(col, front):
    note = col.new_note(col.models.by_name("Basic"))
    note["Front"] = front
    return note
