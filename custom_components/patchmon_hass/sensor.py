"""Sensors: update counters and status per host, totals for the server."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import EntityCategory, Platform
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.typing import StateType
from homeassistant.util.event_type import EventType

from . import PatchMonConfigEntry
from .api import Host
from .const import DOMAIN, UPDATE_STATES
from .coordinator import HostDetails, PatchMonCoordinator, PatchMonData
from .entity import (
    PatchMonHostDetailEntity,
    PatchMonHostEntity,
    PatchMonServerEntity,
    async_add_host_entities,
)

PARALLEL_UPDATES = 0

# Longest state Home Assistant accepts.
MAX_STATE_LENGTH = 255


@dataclass(frozen=True, kw_only=True)
class HostSensorDescription(SensorEntityDescription):
    """A sensor fed from the host list."""

    value_fn: Callable[[Host], StateType | datetime]


@dataclass(frozen=True, kw_only=True)
class DetailSensorDescription(SensorEntityDescription):
    """A sensor fed from ``/system`` or ``/info`` (and the host list)."""

    value_fn: Callable[[Host, HostDetails], StateType | datetime]


@dataclass(frozen=True, kw_only=True)
class ServerSensorDescription(SensorEntityDescription):
    """A total over the hosts of the entry that count for it.

    A host does not count while the user has disabled its device or, if
    ``host_entity`` is set, its entity behind the total (platform and key).
    """

    value_fn: Callable[[list[Host]], int]
    host_entity: tuple[Platform, str] | None = None


HOST_SENSORS: tuple[HostSensorDescription, ...] = (
    HostSensorDescription(
        key="updates",
        translation_key="updates",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda host: host.updates_count,
    ),
    HostSensorDescription(
        key="security_updates",
        translation_key="security_updates",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda host: host.security_updates_count,
    ),
    HostSensorDescription(
        key="update_status",
        translation_key="update_status",
        device_class=SensorDeviceClass.ENUM,
        options=UPDATE_STATES,
        value_fn=lambda host: (
            host.update_state if host.update_state in UPDATE_STATES else None
        ),
    ),
    HostSensorDescription(
        key="last_check_in",
        translation_key="last_check_in",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda host: host.last_update,
    ),
    HostSensorDescription(
        key="installed_packages",
        translation_key="installed_packages",
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda host: host.total_packages,
    ),
)


def _restart_reason(host: Host, details: HostDetails) -> str | None:
    """PatchMon's reason while a restart is needed; unknown otherwise.

    The flag comes from the host list, which is newer than the details.
    """
    if not host.needs_reboot or not (reason := details.system.reboot_reason):
        return None
    return reason[:MAX_STATE_LENGTH]


DETAIL_SENSORS: tuple[DetailSensorDescription, ...] = (
    DetailSensorDescription(
        key="restart_reason",
        translation_key="restart_reason",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=_restart_reason,
    ),
    DetailSensorDescription(
        key="agent_version",
        translation_key="agent_version",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda _, details: details.info.agent_version,
    ),
    DetailSensorDescription(
        key="last_boot",
        translation_key="last_boot",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda _, details: details.system.boot_time,
    ),
    DetailSensorDescription(
        key="running_kernel",
        translation_key="running_kernel",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda _, details: details.system.kernel_version,
    ),
    DetailSensorDescription(
        key="installed_kernel",
        translation_key="installed_kernel",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda _, details: details.system.installed_kernel_version,
    ),
)


# Only for hosts with Docker monitoring in PatchMon; see _has_docker.
CONTAINERS_SENSOR = DetailSensorDescription(
    key="containers",
    translation_key="containers",
    state_class=SensorStateClass.MEASUREMENT,
    entity_registry_enabled_default=False,
    value_fn=lambda _, details: details.docker.containers if details.docker else None,
)


def _has_docker(data: PatchMonData, host_id: str) -> bool:
    """Whether PatchMon monitors Docker on the host (as of its details)."""
    details = data.details.get(host_id)
    return bool(details and details.docker and details.docker.enabled)


def _count(hosts: Iterable[Host], test: Callable[[Host], bool]) -> int:
    return sum(1 for host in hosts if test(host))


SERVER_SENSORS: tuple[ServerSensorDescription, ...] = (
    ServerSensorDescription(
        key="hosts",
        translation_key="hosts",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=len,
    ),
    ServerSensorDescription(
        key="hosts_with_updates",
        translation_key="hosts_with_updates",
        state_class=SensorStateClass.MEASUREMENT,
        host_entity=(Platform.SENSOR, "updates"),
        value_fn=lambda hosts: _count(hosts, lambda host: bool(host.updates_count)),
    ),
    ServerSensorDescription(
        key="hosts_with_security_updates",
        translation_key="hosts_with_security_updates",
        state_class=SensorStateClass.MEASUREMENT,
        host_entity=(Platform.SENSOR, "security_updates"),
        value_fn=lambda hosts: _count(
            hosts, lambda host: bool(host.security_updates_count)
        ),
    ),
    ServerSensorDescription(
        key="hosts_requiring_restart",
        translation_key="hosts_requiring_restart",
        state_class=SensorStateClass.MEASUREMENT,
        host_entity=(Platform.BINARY_SENSOR, "restart_required"),
        value_fn=lambda hosts: _count(hosts, lambda host: host.needs_reboot is True),
    ),
    ServerSensorDescription(
        key="hosts_not_reporting",
        translation_key="hosts_not_reporting",
        state_class=SensorStateClass.MEASUREMENT,
        host_entity=(Platform.BINARY_SENSOR, "reporting"),
        value_fn=lambda hosts: _count(
            hosts, lambda host: host.reporting_state in ("overdue", "stale")
        ),
    ),
    ServerSensorDescription(
        key="total_updates",
        translation_key="total_updates",
        state_class=SensorStateClass.MEASUREMENT,
        host_entity=(Platform.SENSOR, "updates"),
        value_fn=lambda hosts: sum(host.updates_count or 0 for host in hosts),
    ),
    ServerSensorDescription(
        key="total_security_updates",
        translation_key="total_security_updates",
        state_class=SensorStateClass.MEASUREMENT,
        host_entity=(Platform.SENSOR, "security_updates"),
        value_fn=lambda hosts: sum(host.security_updates_count or 0 for host in hosts),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PatchMonConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the server totals and the sensors of every (new) host."""
    coordinator = entry.runtime_data.coordinator
    async_add_entities(
        PatchMonServerSensor(coordinator, description) for description in SERVER_SENSORS
    )

    def _host_entities(host_id: str) -> list[SensorEntity]:
        return [
            *(PatchMonHostSensor(coordinator, host_id, d) for d in HOST_SENSORS),
            *(PatchMonDetailSensor(coordinator, host_id, d) for d in DETAIL_SENSORS),
        ]

    async_add_host_entities(entry, async_add_entities, _host_entities)
    async_add_host_entities(
        entry,
        async_add_entities,
        lambda host_id: [ContainersSensor(coordinator, host_id, CONTAINERS_SENSOR)],
        when=_has_docker,
    )


class PatchMonHostSensor(PatchMonHostEntity, SensorEntity):
    """A sensor fed from the host list."""

    entity_description: HostSensorDescription

    def __init__(
        self,
        coordinator: PatchMonCoordinator,
        host_id: str,
        description: HostSensorDescription,
    ) -> None:
        """Bind the description to a host."""
        super().__init__(coordinator, host_id, description.key)
        self.entity_description = description
        self._enable_by_option(Platform.SENSOR, description.key)

    @property
    def native_value(self) -> StateType | datetime:
        """Value from the host list."""
        return self.entity_description.value_fn(self.host)


class PatchMonDetailSensor(PatchMonHostDetailEntity, SensorEntity):
    """A sensor fed from the host details."""

    entity_description: DetailSensorDescription

    def __init__(
        self,
        coordinator: PatchMonCoordinator,
        host_id: str,
        description: DetailSensorDescription,
    ) -> None:
        """Bind the description to a host."""
        super().__init__(coordinator, host_id, description.key)
        self.entity_description = description
        self._enable_by_option(Platform.SENSOR, description.key)

    @property
    def native_value(self) -> StateType | datetime:
        """Value from the host details."""
        return self.entity_description.value_fn(self.host, self.details)


class ContainersSensor(PatchMonDetailSensor):
    """Number of containers; unavailable while Docker monitoring is off."""

    @property
    def available(self) -> bool:
        """Only while PatchMon monitors Docker on the host."""
        return super().available and _has_docker(self.coordinator.data, self.host_id)


@callback
def _disabled_by_changed(data: Mapping[str, Any]) -> bool:
    """Registry update that disables or enables an entity or a device."""
    return data["action"] == "update" and "disabled_by" in data["changes"]


class PatchMonServerSensor(PatchMonServerEntity, SensorEntity):
    """A total over the hosts that count for it (see the description)."""

    entity_description: ServerSensorDescription

    def __init__(
        self, coordinator: PatchMonCoordinator, description: ServerSensorDescription
    ) -> None:
        """Bind the description to the server device."""
        super().__init__(coordinator, description.key)
        self.entity_description = description

    async def async_added_to_hass(self) -> None:
        """Also update when the user disables or enables a device or entity.

        Disabling does not reload the config entry, so without this the
        total would only change with the next update from PatchMon.
        """
        await super().async_added_to_hass()
        registry_events: tuple[EventType[Any], ...] = (
            er.EVENT_ENTITY_REGISTRY_UPDATED,
            dr.EVENT_DEVICE_REGISTRY_UPDATED,
        )
        for event_type in registry_events:
            self.async_on_remove(
                self.hass.bus.async_listen(
                    event_type, self._async_disabled_by_changed, _disabled_by_changed
                )
            )

    @callback
    def _async_disabled_by_changed(self, _: Event[Any]) -> None:
        """Count again with the changed registry."""
        self.async_write_ha_state()

    def _counts(self, host_id: str) -> bool:
        """Whether neither the device nor the entity behind the total is disabled.

        A host whose device or entity is not registered yet counts.
        """
        entry_id = self.coordinator.config_entry.entry_id
        device = dr.async_get(self.hass).async_get_device_by_identifier(
            (DOMAIN, host_id), entry_id
        )
        if device is not None and device.disabled:
            return False
        if (target := self.entity_description.host_entity) is None:
            return True
        platform, key = target
        registry = er.async_get(self.hass)
        entity_id = registry.async_get_entity_id(platform, DOMAIN, f"{host_id}_{key}")
        entity = registry.async_get(entity_id) if entity_id else None
        return entity is None or not entity.disabled

    @property
    def native_value(self) -> int:
        """Total over the hosts of the last update that count."""
        hosts = self.coordinator.data.hosts
        return self.entity_description.value_fn(
            [host for host_id, host in hosts.items() if self._counts(host_id)]
        )
