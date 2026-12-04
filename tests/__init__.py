"""Tests.

Without Home Assistant installed (e.g. on a Mac), the package is registered as
a namespace so the pure modules import without running ``__init__.py``:

    python3 -m unittest discover -s tests -t .
"""

from __future__ import annotations

import importlib.util
import sys
import types
from pathlib import Path

if importlib.util.find_spec("homeassistant") is None:
    _root = Path(__file__).resolve().parent.parent / "custom_components"
    for _name, _path in (
        ("custom_components", _root),
        ("custom_components.tuya_heat_pump", _root / "tuya_heat_pump"),
    ):
        _module = types.ModuleType(_name)
        _module.__path__ = [str(_path)]
        sys.modules.setdefault(_name, _module)
