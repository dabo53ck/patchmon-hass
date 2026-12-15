"""Tests for the PatchMon binary sensors."""

from __future__ import annotations

from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from syrupy.assertion import SnapshotAssertion

from .conftest import (
    API,
    host_id,
    load_fixture,
    mock_details,
    platform_snapshot,
    setup_entry,
)
from .ha_testing import AiohttpClientMocker, MockConfigEntry


async def test_binary_sensors(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_hosts: AiohttpClientMocker,
    snapshot: SnapshotAssertion,
) -> None:
    """Restart flag and the reporting state of every host."""
    await setup_entry(hass, mock_config_entry)

    assert platform_snapshot(hass, mock_config_entry, "binary_sensor") == snapshot


async def test_old_server_and_overdue(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """Missing fields give unknown; overdue is off with the state attribute."""
    hosts = load_fixture("hosts.json")
    del hosts["hosts"][0]["reporting_state"]
    del hosts["hosts"][0]["needs_reboot"]
    hosts["hosts"][1]["reporting_state"] = "overdue"
    aioclient_mock.get(f"{API}/hosts", json=hosts)
    mock_details(aioclient_mock)

    await setup_entry(hass, mock_config_entry)

    assert hass.states.get("binary_sensor.host_01_reporting").state == STATE_UNKNOWN
    assert (
        hass.states.get("binary_sensor.host_01_restart_required").state == STATE_UNKNOWN
    )
    overdue = hass.states.get("binary_sensor.host_02_reporting")
    assert overdue.state == "off"
    assert overdue.attributes["reporting_state"] == "overdue"


async def test_report_problem(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_hosts: AiohttpClientMocker,
) -> None:
    """On after rejected reports, even with a successful ping after them."""
    await setup_entry(hass, mock_config_entry)

    problem = hass.states.get("binary_sensor.host_03_report_problem")
    assert problem.state == "on"
    assert problem.attributes["error_message"] == (
        "sections claims 'packages' but packages array is empty"
    )
    assert problem.attributes["rejected_at"] == "2026-11-16T18:53:24+00:00"
    ok = hass.states.get("binary_sensor.host_01_report_problem")
    assert ok.state == "off"
    assert "error_message" not in ok.attributes
    # No entries yet: nothing was rejected.
    assert hass.states.get("binary_sensor.host_04_report_problem").state == "off"


async def test_report_problem_unavailable_without_reports(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """Without an answer for the reports the sensor is unavailable."""
    aioclient_mock.get(f"{API}/hosts", json=load_fixture("hosts.json"))
    aioclient_mock.get(f"{API}/hosts/{host_id(3)}/package_reports", status=500)
    mock_details(aioclient_mock)

    await setup_entry(hass, mock_config_entry)

    assert (
        hass.states.get("binary_sensor.host_03_report_problem").state
        == STATE_UNAVAILABLE
    )
    assert hass.states.get("binary_sensor.host_03_restart_required").state != (
        STATE_UNAVAILABLE
    )
