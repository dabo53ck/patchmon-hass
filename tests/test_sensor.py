"""Tests for the PatchMon sensors."""

from __future__ import annotations

import pytest
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from syrupy.assertion import SnapshotAssertion

from custom_components.patchmon_hass.const import DOMAIN

from .conftest import (
    API,
    host_id,
    load_fixture,
    mock_details,
    platform_snapshot,
    setup_entry,
)
from .ha_testing import AiohttpClientMocker, MockConfigEntry


@pytest.mark.usefixtures("enable_all_entities")
async def test_sensors(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_hosts: AiohttpClientMocker,
    snapshot: SnapshotAssertion,
) -> None:
    """All sensors of the four fixture hosts and the server totals."""
    await setup_entry(hass, mock_config_entry)

    assert platform_snapshot(hass, mock_config_entry, "sensor") == snapshot


async def test_defaults(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_hosts: AiohttpClientMocker,
) -> None:
    """Kernel and package sensors are off by default, the counters on."""
    await setup_entry(hass, mock_config_entry)

    assert hass.states.get("sensor.host_01_pending_updates") is not None
    assert hass.states.get("sensor.host_01_running_kernel") is None
    assert hass.states.get("sensor.host_01_installed_packages") is None


async def test_detail_sensors_unavailable_without_details(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """Missing details only affect the detail sensors of that host."""
    aioclient_mock.get(f"{API}/hosts", json=load_fixture("hosts.json"))
    aioclient_mock.get(f"{API}/hosts/{host_id(2)}/info", status=500)
    mock_details(aioclient_mock)

    await setup_entry(hass, mock_config_entry)

    assert hass.states.get("sensor.host_02_agent_version").state == STATE_UNAVAILABLE
    assert hass.states.get("sensor.host_02_pending_updates").state == "16"
    assert hass.states.get("sensor.host_01_agent_version").state != STATE_UNAVAILABLE


async def test_containers_only_for_docker_hosts(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_hosts: AiohttpClientMocker,
) -> None:
    """Hosts with Docker monitoring get the sensor, disabled by default."""
    await setup_entry(hass, mock_config_entry)
    registry = er.async_get(hass)

    entity_ids = sorted(
        entity.entity_id
        for entity in er.async_entries_for_config_entry(
            registry, mock_config_entry.entry_id
        )
        if entity.unique_id.endswith("_containers")
    )
    assert entity_ids == ["sensor.host_01_containers", "sensor.host_04_containers"]
    assert registry.async_get("sensor.host_01_containers").disabled_by is (
        er.RegistryEntryDisabler.INTEGRATION
    )


@pytest.mark.usefixtures("enable_all_entities")
async def test_containers_when_docker_changes(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_hosts: AiohttpClientMocker,
) -> None:
    """Turning Docker on adds the sensor; turning it off makes it unavailable."""
    await setup_entry(hass, mock_config_entry)
    coordinator = mock_config_entry.runtime_data.coordinator
    assert hass.states.get("sensor.host_01_containers").state == "10"
    assert hass.states.get("sensor.host_02_containers") is None

    on = load_fixture("host_01_integrations.json")
    mock_hosts.clear_requests()
    mock_hosts.get(f"{API}/hosts", json=load_fixture("hosts.json"))
    mock_hosts.get(f"{API}/hosts/{host_id(2)}/integrations", json=on)
    mock_hosts.get(
        f"{API}/hosts/{host_id(1)}/integrations",
        json=load_fixture("host_02_integrations.json"),
    )
    mock_details(mock_hosts)
    await coordinator.async_refresh_now()
    await hass.async_block_till_done()

    assert hass.states.get("sensor.host_02_containers").state == "10"
    assert hass.states.get("sensor.host_01_containers").state == STATE_UNAVAILABLE


async def test_new_and_returning_hosts(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_hosts: AiohttpClientMocker,
) -> None:
    """New hosts get entities; a removed host gets them again when it returns."""
    hosts = load_fixture("hosts.json")
    first, rest = hosts["hosts"][0], hosts["hosts"][1:]
    mock_hosts.clear_requests()
    mock_hosts.get(f"{API}/hosts", json={"hosts": rest})
    mock_details(mock_hosts)
    await setup_entry(hass, mock_config_entry)
    coordinator = mock_config_entry.runtime_data.coordinator
    assert hass.states.get("sensor.host_01_pending_updates") is None

    mock_hosts.clear_requests()
    mock_hosts.get(f"{API}/hosts", json={"hosts": [first, *rest]})
    mock_details(mock_hosts)
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get("sensor.host_01_pending_updates").state == "0"

    mock_hosts.clear_requests()
    mock_hosts.get(f"{API}/hosts", json={"hosts": rest})
    mock_details(mock_hosts)
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get("sensor.host_01_pending_updates") is None

    mock_hosts.clear_requests()
    mock_hosts.get(f"{API}/hosts", json={"hosts": [first, *rest]})
    mock_details(mock_hosts)
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get("sensor.host_01_pending_updates").state == "0"


async def test_host_missing_while_incomplete(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_hosts: AiohttpClientMocker,
) -> None:
    """Hosts of a suddenly empty list stay, but unavailable."""
    await setup_entry(hass, mock_config_entry)
    mock_hosts.clear_requests()
    mock_hosts.get(f"{API}/hosts", json={"hosts": []})
    await mock_config_entry.runtime_data.coordinator.async_refresh()
    await hass.async_block_till_done()

    state = hass.states.get("sensor.host_01_pending_updates")
    assert state.state == STATE_UNAVAILABLE


async def test_restart_reason(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """The reason shows only while a restart is needed, cut to 255 characters."""
    long_reason = load_fixture("host_01_system.json")
    long_reason["reboot_reason"] = "x" * 300
    no_reason = load_fixture("host_02_system.json")
    no_reason["reboot_reason"] = None
    aioclient_mock.get(f"{API}/hosts", json=load_fixture("hosts.json"))
    aioclient_mock.get(f"{API}/hosts/{host_id(1)}/system", json=long_reason)
    aioclient_mock.get(f"{API}/hosts/{host_id(2)}/system", json=no_reason)
    mock_details(aioclient_mock)

    await setup_entry(hass, mock_config_entry)

    assert hass.states.get("sensor.host_01_restart_reason").state == "x" * 255
    assert hass.states.get("sensor.host_02_restart_reason").state == STATE_UNKNOWN
    assert hass.states.get("sensor.host_03_restart_reason").state == STATE_UNKNOWN


def _total(hass: HomeAssistant, key: str) -> str:
    return hass.states.get(f"sensor.patchmon_{key}").state


@pytest.mark.parametrize(
    ("entity_id", "totals"),
    [
        (
            "binary_sensor.host_01_restart_required",
            {"hosts_requiring_restart": ("2", "1"), "hosts": ("4", "4")},
        ),
        (
            "binary_sensor.host_03_reporting",
            {"hosts_not_reporting": ("1", "0")},
        ),
        (
            "sensor.host_02_pending_updates",
            {"hosts_with_updates": ("3", "2"), "total_pending_updates": ("24", "8")},
        ),
        (
            "sensor.host_04_security_updates",
            {
                "hosts_with_security_updates": ("2", "1"),
                "total_security_updates": ("2", "1"),
            },
        ),
    ],
)
async def test_totals_skip_disabled_entities(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    entity_registry: er.EntityRegistry,
    entity_id: str,
    totals: dict[str, tuple[str, str]],
) -> None:
    """A host leaves a total at once while its entity behind it is disabled."""
    hosts = load_fixture("hosts.json")
    hosts["hosts"][2]["reporting_state"] = "stale"
    aioclient_mock.get(f"{API}/hosts", json=hosts)
    mock_details(aioclient_mock)
    await setup_entry(hass, mock_config_entry)
    assert {key: _total(hass, key) for key in totals} == {
        key: before for key, (before, _) in totals.items()
    }

    entity_registry.async_update_entity(
        entity_id, disabled_by=er.RegistryEntryDisabler.USER
    )
    await hass.async_block_till_done()
    assert {key: _total(hass, key) for key in totals} == {
        key: after for key, (_, after) in totals.items()
    }

    entity_registry.async_update_entity(entity_id, disabled_by=None)
    await hass.async_block_till_done()
    assert {key: _total(hass, key) for key in totals} == {
        key: before for key, (before, _) in totals.items()
    }


async def test_totals_skip_disabled_device(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_hosts: AiohttpClientMocker,
    device_registry: dr.DeviceRegistry,
) -> None:
    """A host with a disabled device counts in no total, not even Hosts."""
    await setup_entry(hass, mock_config_entry)
    device = device_registry.async_get_device_by_identifier(
        (DOMAIN, host_id(2)), mock_config_entry.entry_id
    )
    assert device is not None

    device_registry.async_update_device(
        device.id, disabled_by=dr.DeviceEntryDisabler.USER
    )
    await hass.async_block_till_done()

    assert _total(hass, "hosts") == "3"
    assert _total(hass, "hosts_requiring_restart") == "1"
    assert _total(hass, "total_pending_updates") == "8"
    assert _total(hass, "total_security_updates") == "1"


async def test_totals_count_unregistered_entities(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_hosts: AiohttpClientMocker,
    entity_registry: er.EntityRegistry,
) -> None:
    """A host counts while the entity behind a total is not registered."""
    await setup_entry(hass, mock_config_entry)
    entity_registry.async_remove("binary_sensor.host_01_restart_required")
    await mock_config_entry.runtime_data.coordinator.async_refresh()
    await hass.async_block_till_done()

    assert _total(hass, "hosts_requiring_restart") == "2"
