"""Pytest setup: Home Assistant tests only when pytest-homeassistant-custom-component is there.

pytest-homeassistant-custom-component blocks sockets in every test. The pure
protocol and discovery tests talk to a fake heat pump on localhost, so they get
sockets back; the Home Assistant tests stay blocked.
"""

from __future__ import annotations

import importlib.util

import pytest

HAS_HA = importlib.util.find_spec("pytest_homeassistant_custom_component") is not None


def _is_ha_test(request: pytest.FixtureRequest) -> bool:
    return request.module.__name__.endswith("test_integration")


if HAS_HA:
    import pytest_socket

    @pytest.fixture(autouse=True)
    def ha_or_sockets(request: pytest.FixtureRequest):
        """Custom integrations for HA tests, sockets for the pure tests."""
        if _is_ha_test(request):
            request.getfixturevalue("enable_custom_integrations")
        else:
            pytest_socket.enable_socket()
        yield

else:
    collect_ignore = ["test_integration.py"]
