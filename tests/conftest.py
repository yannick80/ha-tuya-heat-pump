"""Pytest setup: Home Assistant tests only when pytest-homeassistant-custom-component is there.

pytest-homeassistant-custom-component blocks sockets in every test. The pure
protocol and discovery tests talk to a fake heat pump on localhost, so they get
sockets back; the Home Assistant tests stay blocked.
"""

from __future__ import annotations

import importlib.util

import pytest

HAS_HA = importlib.util.find_spec("pytest_homeassistant_custom_component") is not None

if HAS_HA:
    import pytest_socket

    @pytest.fixture(autouse=True)
    def auto_enable_custom_integrations(request: pytest.FixtureRequest, enable_custom_integrations):
        """Enable custom integrations everywhere; sockets only for the pure tests."""
        if not request.module.__name__.endswith("test_integration"):
            pytest_socket.enable_socket()
        yield

else:
    collect_ignore = ["test_integration.py"]
