"""Register the Deck Preset Manager in Anki Desktop."""

import aqt

from .registration import PresetManager


__version__ = "0.2.0"

if aqt.mw is not None:
    PresetManager(aqt.mw)
