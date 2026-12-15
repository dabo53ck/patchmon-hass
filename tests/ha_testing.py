"""The parts of Home Assistant's test package that the tests use.

Home Assistant ships its own test package from 2026.11 on. The declared
minimum (2026.9, hacs.json) is only covered by the older community package,
so CI installs one or the other (tests.yml) and the tests import from here.
Drop the fallback once the minimum reaches 2026.11.
"""

from __future__ import annotations

try:
    from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed
    from pytest_homeassistant.components.diagnostics import (
        get_diagnostics_for_config_entry,
        get_diagnostics_for_device,
    )
    from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker
    from pytest_homeassistant.typing import (
        ClientSessionGenerator,
        WebSocketGenerator,
    )
except ImportError:
    from pytest_homeassistant_custom_component.common import (
        MockConfigEntry,
        async_fire_time_changed,
    )
    from pytest_homeassistant_custom_component.components.diagnostics import (
        get_diagnostics_for_config_entry,
        get_diagnostics_for_device,
    )
    from pytest_homeassistant_custom_component.test_util.aiohttp import (
        AiohttpClientMocker,
    )
    from pytest_homeassistant_custom_component.typing import (
        ClientSessionGenerator,
        WebSocketGenerator,
    )

__all__ = [
    "AiohttpClientMocker",
    "ClientSessionGenerator",
    "MockConfigEntry",
    "WebSocketGenerator",
    "async_fire_time_changed",
    "get_diagnostics_for_config_entry",
    "get_diagnostics_for_device",
]
