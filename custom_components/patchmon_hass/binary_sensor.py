"""Binary sensors per host: restart required, agent reporting, report problem."""

from __future__ import annotations

from typing import Any

# Moved to .const in HA 2026.10 and re-exported without __all__; the
# package import works on every supported version.
from homeassistant.components.binary_sensor import (  # type: ignore[attr-defined,unused-ignore]
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import PatchMonConfigEntry
from .api import report_problem
from .coordinator import PatchMonCoordinator
from .entity import (
    PatchMonHostDetailEntity,
    PatchMonHostEntity,
    async_add_host_entities,
)

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PatchMonConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the binary sensors of every (new) host."""
    coordinator = entry.runtime_data.coordinator

    def _host_entities(host_id: str) -> list[BinarySensorEntity]:
        return [
            RestartRequiredSensor(coordinator, host_id),
            ReportingSensor(coordinator, host_id),
            ReportProblemSensor(coordinator, host_id),
        ]

    async_add_host_entities(entry, async_add_entities, _host_entities)


class RestartRequiredSensor(PatchMonHostEntity, BinarySensorEntity):
    """On while PatchMon reports that the host needs a restart.

    The reason is a sensor of its own (``restart_reason``).
    """

    def __init__(self, coordinator: PatchMonCoordinator, host_id: str) -> None:
        """Bind to a host."""
        super().__init__(coordinator, host_id, "restart_required")

    @property
    def is_on(self) -> bool | None:
        """Restart flag from the host list."""
        return self.host.needs_reboot


class ReportingSensor(PatchMonHostEntity, BinarySensorEntity):
    """On while the agent reports in time (PatchMon's own thresholds)."""

    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY

    def __init__(self, coordinator: PatchMonCoordinator, host_id: str) -> None:
        """Bind to a host."""
        super().__init__(coordinator, host_id, "reporting")

    @property
    def is_on(self) -> bool | None:
        """``reporting`` is on; ``overdue`` and ``stale`` are off."""
        state = self.host.reporting_state
        return None if state is None else state == "reporting"

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """PatchMon's reporting state: reporting, overdue or stale."""
        state = self.host.reporting_state
        return None if state is None else {"reporting_state": state}


class ReportProblemSensor(PatchMonHostDetailEntity, BinarySensorEntity):
    """On while PatchMon rejects what the agent sends.

    Stays on until PatchMon accepts a package report again: the agent keeps
    pinging successfully in between, so the newest entry alone would hide it.
    """

    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: PatchMonCoordinator, host_id: str) -> None:
        """Bind to a host."""
        super().__init__(coordinator, host_id, "report_problem")

    @property
    def available(self) -> bool:
        """Also unavailable while PatchMon did not answer for the reports."""
        return super().available and self.details.reports is not None

    @property
    def is_on(self) -> bool:
        """Whether a report was rejected since the last accepted one."""
        return report_problem(self.details.reports or ()) is not None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """PatchMon's reason and the time of the newest rejection."""
        problem = report_problem(self.details.reports or ())
        if problem is None:
            return None
        return {
            "error_message": problem.error_message,
            "rejected_at": problem.date.isoformat() if problem.date else None,
        }
