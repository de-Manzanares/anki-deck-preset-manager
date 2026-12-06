"""Register the Deck Preset Manager in Anki Desktop."""

import aqt

from .dialog import PresetManager


if aqt.mw is not None:
    PresetManager(aqt.mw)
