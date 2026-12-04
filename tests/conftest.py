"""Pytest setup: Home Assistant tests only when pytest-homeassistant-custom-component is there."""

from __future__ import annotations

import importlib.util

import pytest

HAS_HA = importlib.util.find_spec("pytest_homeassistant_custom_component") is not None

if HAS_HA:

    @pytest.fixture(autouse=True)
    def auto_enable_custom_integrations(enable_custom_integrations):
        """Enable loading of custom integrations in every test."""
        yield

else:
    collect_ignore = ["test_integration.py"]
